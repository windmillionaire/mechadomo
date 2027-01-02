import assert from "node:assert/strict";
import test from "node:test";

import {
  createAdvisorController,
  readSSEStream,
  renderProposalCard,
} from "../packages/toolbox-core/toolbox_core/ui/static/advisor.js";

function makeStreamResponse(chunks, status = 200) {
  const enc = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(enc.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, { status, headers: { "Content-Type": "text/event-stream" } });
}

function makeFakeElement(tag = "div") {
  const listeners = new Map();
  const attrs = new Map();
  const el = {
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    value: "",
    type: "",
    open: false,
    hidden: false,
    disabled: false,
    dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    children: [],
    classList: {
      _set: new Set(),
      add(c) { this._set.add(c); },
      remove(c) { this._set.delete(c); },
      contains(c) { return this._set.has(c); },
      toggle(c, f) {
        if (f === undefined) {
          if (this._set.has(c)) this._set.delete(c);
          else this._set.add(c);
        } else if (f) {
          this._set.add(c);
        } else {
          this._set.delete(c);
        }
      },
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    setAttributeNS(_ns, k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    removeAttribute(k) { attrs.delete(k); },
    append(...nodes) {
      for (const n of nodes) {
        if (n && typeof n === "object") n.parentNode = el;
        el.children.push(n);
      }
    },
    insertBefore(node, ref) {
      if (node && typeof node === "object") node.parentNode = el;
      const idx = ref ? el.children.indexOf(ref) : -1;
      if (idx >= 0) el.children.splice(idx, 0, node);
      else el.children.push(node);
      return node;
    },
    replaceChildren(...nodes) {
      el.children = [];
      el.append(...nodes);
    },
    remove() {
      if (el.parentNode) {
        el.parentNode.children = el.parentNode.children.filter((c) => c !== el);
        el.parentNode = null;
      }
    },
    addEventListener(type, fn, opts) {
      if (opts?.signal?.aborted) return;
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
      if (opts?.signal) {
        opts.signal.addEventListener("abort", () => el.removeEventListener(type, fn), { once: true });
      }
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    listenerCount(type) {
      return (listeners.get(type) || []).length;
    },
    contains(node) {
      if (!node) return false;
      if (node === el) return true;
      return el.children.some((c) => typeof c === "object" && c && c.contains?.(node));
    },
    matches(sel) {
      if (sel.startsWith(".")) {
        return String(el.className || "").split(/\s+/).includes(sel.slice(1));
      }
      if (sel.startsWith("[") && sel.endsWith("]")) {
        const attr = sel.slice(1, -1);
        return attrs.has(attr) || (attr === "data-quick-prompt" && el.dataset.quickPrompt !== undefined);
      }
      return el.tagName === sel.toUpperCase();
    },
    closest(sel) {
      let cur = el;
      while (cur) {
        if (cur.matches?.(sel)) return cur;
        cur = cur.parentNode || null;
      }
      return null;
    },
    dispatchEvent(ev) {
      const event = { target: el, bubbles: ev.type === "click", ...ev };
      let cur = el;
      while (cur) {
        const list = (cur._listeners?.get(event.type) || []).slice();
        for (const fn of list) fn(event);
        if (!event.bubbles) break;
        cur = cur.parentNode || null;
      }
    },
    _listeners: listeners,
    querySelector(sel) {
      return el.querySelectorAll(sel)[0] ?? null;
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const child of node.children || []) {
          if (typeof child !== "object" || !child) continue;
          if (child.matches?.(sel)) out.push(child);
          walk(child);
        }
      };
      walk(el);
      return out;
    },
    focus() {
      el._focused = true;
    },
    setSelectionRange(start, end) {
      el.selectionStart = start;
      el.selectionEnd = end;
    },
    scrollTop: 0,
    scrollHeight: 100,
    clientHeight: 100,
    isContentEditable: false,
  };
  return el;
}

function nodeText(n) {
  if (typeof n === "string") return n;
  if (!n || typeof n !== "object") return "";
  return [n.textContent || "", ...(n.children || []).map(nodeText)].join("");
}

function withFakeDom(fn, { winOverrides = {}, docOverrides = {} } = {}) {
  const origDoc = globalThis.document;
  const origWin = globalThis.window;
  globalThis.document = {
    createElement: (tag) => makeFakeElement(tag),
    createElementNS: (_ns, tag) => makeFakeElement(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
    activeElement: null,
    ...docOverrides,
  };
  globalThis.window = {
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: (cb, ms) => {
      const id = setTimeout(cb, ms);
      id.unref?.();
      return id;
    },
    clearTimeout: (id) => clearTimeout(id),
    requestAnimationFrame: (cb) => {
      cb();
      return 1;
    },
    cancelAnimationFrame: () => {},
    matchMedia: () => ({ matches: false }),
    ...winOverrides,
  };
  const cleanup = () => {
    globalThis.document = origDoc;
    globalThis.window = origWin;
  };
  try {
    const res = fn();
    if (res && typeof res.then === "function") {
      return res.finally(cleanup);
    }
    cleanup();
    return res;
  } catch (err) {
    cleanup();
    throw err;
  }
}

test("readSSEStream handles CRLF, split chunks, comments, multiline data, and EOF flush", async () => {
  const resp = makeStreamResponse([
    ": keepalive\r\n",
    'event: text_delta\r\ndata: {"type":"text_delta",',
    '"text":"Hi"}\r\n\r\n',
    'event: done\ndata: {"clean_text":"Hi there"}',
  ]);
  const events = [];
  await readSSEStream(resp, (type, payload) => events.push({ type, payload }));
  assert.deepEqual(events, [
    { type: "text_delta", payload: { type: "text_delta", text: "Hi" } },
    { type: "done", payload: { clean_text: "Hi there" } },
  ]);
});

test("createAdvisorController streams turns, sanitizes fences, and applies proposals", async () => {
  await withFakeDom(async () => {
    const messagesEl = makeFakeElement("div");
    const sendBtn = makeFakeElement("button");
    const stopBtn = makeFakeElement("button");
    stopBtn.hidden = true;
    const toasts = [];
    const refreshed = [];
    const calls = [];

    const ctrl = createAdvisorController({
      messagesEl,
      sendBtn,
      stopBtn,
      fenceTag: "demo-proposal",
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      notify: (msg, opts) => toasts.push({ msg, opts }),
      onDataChanged: (hints) => refreshed.push(hints),
      fetchImpl: async (url, opts) => {
        calls.push({ url, method: opts?.method || "GET", body: opts?.body ? JSON.parse(opts.body) : null });
        if (url === "/api/advisor/stream") {
          return makeStreamResponse([
            'event: text_delta\ndata: {"type":"text_delta","text":"Working on it\\n```demo-proposal\\n{\\"title\\":\\"Add milk\\"}"}\n\n',
            'event: proposals\ndata: {"type":"proposals","items":[{"id":"p1","action":"add_item","title":"Add milk","summary":"Adds milk","status":"pending","payload":{"text":"Milk"}}]}\n\n',
            'event: done\ndata: {"type":"done","clean_text":"Working on it","model":"gemini-helium-medium"}\n\n',
          ]);
        }
        if (url === "/api/advisor/proposals/apply") {
          return Response.json({
            ok: true,
            summary: "Added milk",
            refresh_hints: ["items"],
            proposal: { id: "p1", status: "applied" },
          });
        }
        if (url === "/api/advisor/cancel") {
          return Response.json({ ok: true, cancelled: true });
        }
        return Response.json({ detail: "unexpected" }, { status: 404 });
      },
    });

    await ctrl.send("Add milk please");
    assert.equal(ctrl.isStreaming(), false);
    assert.equal(sendBtn.disabled, false);
    assert.equal(stopBtn.hidden, true);
    assert.equal(messagesEl.children.length, 2);

    const assistantBubble = messagesEl.children[1];
    const bodyEl = assistantBubble.children[0];
    const proposalsEl = assistantBubble.children[1];
    assert.equal(bodyEl.textContent, "Working on it");
    assert.equal(proposalsEl.children.length, 1);

    const buttons = proposalsEl.querySelectorAll("button");
    const applyBtn = buttons.find((b) => nodeText(b).includes("Apply"));
    assert.ok(applyBtn, "Expected Apply button on proposal card");
    applyBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 10));

    assert.ok(calls.some((c) => c.url === "/api/advisor/proposals/apply"));
    assert.deepEqual(refreshed, [["items"]]);
    assert.equal(proposalsEl.children[0].dataset.state, "applied");
    assert.equal(toasts.length, 0);

    await ctrl.stop();
    assert.ok(calls.some((c) => c.url === "/api/advisor/cancel"));
    ctrl.destroy();
  });
});

test("createAdvisorController coalesces rapid text_delta via rafThrottle and cancels pending frame on done/error", async () => {
  let nextFrameId = 1;
  const rafQueue = new Map();
  let cancelledCount = 0;
  const flushFrames = () => {
    const entries = [...rafQueue.entries()];
    rafQueue.clear();
    for (const [, fn] of entries) fn();
  };

  await withFakeDom(
    async () => {
      const messagesEl = makeFakeElement("div");
      const renderCalls = [];
      const enc = new TextEncoder();

      const ctrl = createAdvisorController({
        messagesEl,
        fenceTag: "demo-proposal",
        renderMarkdownFn: (el, text) => {
          renderCalls.push(text);
          el.textContent = text;
        },
        fetchImpl: async () => {
          const body = new ReadableStream({
            async start(controller) {
              controller.enqueue(
                enc.encode(
                  'event: text_delta\ndata: {"type":"text_delta","text":"One "}\n\n' +
                    'event: text_delta\ndata: {"type":"text_delta","text":"two "}\n\n' +
                    'event: text_delta\ndata: {"type":"text_delta","text":"three"}\n\n',
                ),
              );
              await new Promise((r) => setTimeout(r, 15));
              flushFrames();
              controller.enqueue(
                enc.encode(
                  'event: text_delta\ndata: {"type":"text_delta","text":" STALE"}\n\n' +
                    'event: done\ndata: {"type":"done","clean_text":"Final clean text"}\n\n',
                ),
              );
              controller.close();
            },
          });
          return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
        },
      });

      await ctrl.send("Test rAF coalescing");
      assert.ok(cancelledCount >= 1, "Expected pending text_delta rAF frame to be cancelled on done");
      flushFrames();

      assert.deepEqual(renderCalls, ["One two three", "Final clean text"]);
      const bodyEl = messagesEl.children[1].children[0];
      assert.equal(bodyEl.textContent, "Final clean text");
      ctrl.destroy();

      const errMessagesEl = makeFakeElement("div");
      const errRenderCalls = [];
      const errToasts = [];
      const errCancelledBefore = cancelledCount;
      const errCtrl = createAdvisorController({
        messagesEl: errMessagesEl,
        fenceTag: "demo-proposal",
        notify: (msg, opts) => errToasts.push({ msg, opts }),
        renderMarkdownFn: (el, text) => {
          errRenderCalls.push(text);
          el.textContent = text;
        },
        fetchImpl: async () =>
          makeStreamResponse([
            'event: text_delta\ndata: {"type":"text_delta","text":"Partial stale text"}\n\n',
            'event: error\ndata: {"type":"error","message":"Stream failed"}\n\n',
          ]),
      });
      await errCtrl.send("Trigger error");
      assert.ok(cancelledCount > errCancelledBefore, "Expected pending text_delta rAF to be cancelled on error");
      flushFrames();
      assert.deepEqual(errRenderCalls, []);
      assert.equal(errMessagesEl.children[1].children[0].textContent, "Stream failed");
      assert.ok(errToasts.some((t) => t.msg === "Stream failed"));
      errCtrl.destroy();
    },
    {
      winOverrides: {
        setTimeout: () => 1,
        clearTimeout: () => {},
        requestAnimationFrame: (fn) => {
          const id = nextFrameId++;
          rafQueue.set(id, fn);
          return id;
        },
        cancelAnimationFrame: (id) => {
          if (rafQueue.delete(id)) cancelledCount += 1;
        },
      },
    },
  );
});

test("renderProposalCard pauses/resumes undo timer on focusin/focusout and cleans up listeners via AbortController", () => {
  let nextTimerId = 1;
  const timers = new Map();

  withFakeDom(
    () => {
      const card = renderProposalCard(
        { id: "p-focus", action: "save", title: "Save item", status: "applied" },
        { onUndo: async () => {}, undoWindowMs: 10000 },
      );

      assert.equal(card.onfocusin, undefined);
      assert.equal(card.onfocusout, undefined);
      assert.equal(card.listenerCount("focusin"), 1);
      assert.equal(card.listenerCount("focusout"), 1);
      assert.equal(card.listenerCount("mouseenter"), 1);
      assert.equal(card.listenerCount("mouseleave"), 1);
      assert.equal(timers.size, 1);

      card.dispatchEvent({ type: "focusin" });
      assert.equal(card.dataset.paused, "true");
      assert.equal(timers.size, 0);

      const undoBtn = card.querySelectorAll("button")[0];
      assert.ok(undoBtn);
      card.dispatchEvent({ type: "focusout", relatedTarget: undoBtn });
      assert.equal(card.dataset.paused, "true");
      assert.equal(timers.size, 0);

      const outsideEl = makeFakeElement("button");
      card.dispatchEvent({ type: "focusout", relatedTarget: outsideEl });
      assert.equal(card.dataset.paused, undefined);
      assert.equal(timers.size, 1);

      card.setProposalState("undone");
      assert.equal(card.listenerCount("focusin"), 0);
      assert.equal(card.listenerCount("focusout"), 0);
      assert.equal(card.listenerCount("mouseenter"), 0);
      assert.equal(card.listenerCount("mouseleave"), 0);
    },
    {
      winOverrides: {
        setTimeout: (fn, ms) => {
          const id = nextTimerId++;
          timers.set(id, { fn, ms });
          return id;
        },
        clearTimeout: (id) => {
          timers.delete(id);
        },
        matchMedia: () => ({ matches: true }),
      },
    },
  );
});

test("Bug fix 1: unified streaming proposal placeholder never duplicates buildingCard when text_delta and proposal_building both fire", async () => {
  await withFakeDom(async () => {
    const messagesEl = makeFakeElement("div");
    const statusEl = makeFakeElement("span");
    const enc = new TextEncoder();
    let midStreamPlaceholders = 0;

    const ctrl = createAdvisorController({
      messagesEl,
      statusEl,
      fenceTag: "demo-proposal",
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      fetchImpl: async () => {
        const body = new ReadableStream({
          async start(controller) {
            controller.enqueue(
              enc.encode(
                'event: text_delta\ndata: {"type":"text_delta","text":"Drafting:\\n```demo-proposal\\n{\\"title\\":\\"Add run\\"}"}\n\n' +
                  'event: proposal_building\ndata: {"type":"proposal_building","building":true,"count":1,"titles":["Add run"]}\n\n',
              ),
            );
            await new Promise((r) => setTimeout(r, 10));
            const proposalsEl = messagesEl.children[1].querySelector(".chat-proposals");
            midStreamPlaceholders = proposalsEl.querySelectorAll(".tb-proposal").length;
            assert.equal(proposalsEl.querySelectorAll(".tb-proposal-pending-slot").length, 1);
            assert.match(statusEl.textContent, /Preparing proposal/);
            controller.enqueue(
              enc.encode('event: done\ndata: {"type":"done","clean_text":"All set."}\n\n'),
            );
            controller.close();
          },
        });
        return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
      },
    });

    await ctrl.send("Draft a run");
    assert.equal(midStreamPlaceholders, 1, "Must render exactly one unified placeholder card");
    const proposalsEl = messagesEl.children[1].querySelector(".chat-proposals");
    const slot = proposalsEl.querySelector(".tb-proposal-pending-slot");
    assert.equal(slot.hidden, true, "Pending placeholder must hide on done");
    assert.equal(statusEl.textContent, "Ready");
    ctrl.destroy();
  });
});

test("Bug fix 2: in-place single dismiss and batch apply/dismiss preserve sibling 10s undo timers", async () => {
  let nextTimerId = 1;
  const activeTimers = new Map();
  const clearedTimerIds = [];

  await withFakeDom(
    async () => {
      const messagesEl = makeFakeElement("div");
      const batchBodies = [];

      const ctrl = createAdvisorController({
        messagesEl,
        renderMarkdownFn: (el, text) => { el.textContent = text; },
        notify: () => {},
        fetchImpl: async (url, opts) => {
          const body = opts?.body ? JSON.parse(opts.body) : null;
          if (url === "/api/advisor/stream") {
            return makeStreamResponse([
              'event: proposals\ndata: {"type":"proposals","items":[' +
                '{"id":"p1","action":"add","title":"First","status":"pending"},' +
                '{"id":"p2","action":"add","title":"Second","status":"pending"},' +
                '{"id":"p3","action":"add","title":"Third","status":"pending"}' +
                ']}\n\n',
              'event: done\ndata: {"type":"done","clean_text":"Three changes ready."}\n\n',
            ]);
          }
          if (url === "/api/advisor/proposals/apply") {
            return Response.json({ ok: true, proposal: { id: body.proposal_id, status: "applied" } });
          }
          if (url === "/api/advisor/proposals/dismiss") {
            batchBodies.push({ kind: "dismiss", body });
            return Response.json({ ok: true });
          }
          if (url === "/api/advisor/proposals/batch-apply") {
            batchBodies.push({ kind: "batch-apply", body });
            return Response.json({
              ok: true,
              applied: (body.proposal_ids || []).map((id) => ({ id, status: "applied" })),
            });
          }
          return Response.json({}, { status: 404 });
        },
      });

      await ctrl.send("Propose 3 items");
      const proposalsEl = messagesEl.children[1].querySelector(".chat-proposals");
      const batchBar = proposalsEl.querySelector(".tb-proposal-batch");
      const cards = proposalsEl.querySelectorAll(".tb-proposal");
      assert.ok(batchBar);
      assert.equal(cards.length, 3);
      assert.match(nodeText(batchBar), /3 proposed changes ready/);

      // Apply p1 -> starts 10s undo timer on cards[0]
      const applyP1 = cards[0].querySelectorAll("button").find((b) => nodeText(b).includes("Apply"));
      applyP1.dispatchEvent({ type: "click" });
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(cards[0].dataset.state, "applied");
      assert.equal(activeTimers.size, 1);
      const p1UndoTimerId = [...activeTimers.keys()][0];
      assert.equal(batchBar.hidden, false);
      assert.match(nodeText(batchBar), /2 proposed changes ready/);

      // Batch apply remaining [p2, p3] -> must NOT recreate cards[0] or cancel p1's undo timer!
      const applyAllBtn = batchBar.querySelectorAll("button").find((b) => nodeText(b).includes("Apply All"));
      applyAllBtn.dispatchEvent({ type: "click" });
      await new Promise((r) => setTimeout(r, 15));

      assert.equal(batchBodies.length, 1);
      assert.deepEqual(batchBodies[0].body.proposal_ids, ["p2", "p3"], "Batch apply must only target still-pending proposals");
      assert.equal(proposalsEl.querySelectorAll(".tb-proposal")[0], cards[0], "Sibling card DOM node must be preserved");
      assert.equal(activeTimers.has(p1UndoTimerId), true, "Sibling 10s undo timer must remain active");
      assert.equal(clearedTimerIds.includes(p1UndoTimerId), false);
      assert.equal(cards[1].dataset.state, "applied");
      assert.equal(cards[2].dataset.state, "applied");
      assert.equal(batchBar.hidden, true);

      // Also test single dismiss preserving sibling undo timer on a fresh turn
      await ctrl.send("Propose 3 more");
      const proposalsEl2 = messagesEl.children[3].querySelector(".chat-proposals");
      const batchBar2 = proposalsEl2.querySelector(".tb-proposal-batch");
      const cards2 = proposalsEl2.querySelectorAll(".tb-proposal");
      const applyFirst2 = cards2[0].querySelectorAll("button").find((b) => nodeText(b).includes("Apply"));
      applyFirst2.dispatchEvent({ type: "click" });
      await new Promise((r) => setTimeout(r, 15));
      const undoTimersBeforeDismiss = [...activeTimers.keys()];
      const newestUndoTimer = undoTimersBeforeDismiss[undoTimersBeforeDismiss.length - 1];

      const dismissSecond = cards2[1].querySelectorAll("button").find((b) => nodeText(b).includes("Dismiss"));
      dismissSecond.dispatchEvent({ type: "click" });
      await new Promise((r) => setTimeout(r, 15));
      assert.equal(cards2[1].dataset.state, "dismissed");
      assert.equal(proposalsEl2.querySelectorAll(".tb-proposal")[0], cards2[0]);
      assert.equal(activeTimers.has(newestUndoTimer), true, "Single dismiss must preserve sibling undo timer");
      assert.equal(batchBar2.hidden, true, "Batch bar must hide when only 1 pending proposal remains");

      ctrl.destroy();
    },
    {
      winOverrides: {
        setTimeout: (fn, ms) => {
          const id = nextTimerId++;
          activeTimers.set(id, { fn, ms });
          return id;
        },
        clearTimeout: (id) => {
          if (activeTimers.delete(id)) clearedTimerIds.push(id);
        },
      },
    },
  );
});

test("Bug fix 3: stop() posts cancelUrl BEFORE cancelGraceMs fallback abort (both clean cancel & timeout)", async () => {
  await withFakeDom(async () => {
    const messagesEl = makeFakeElement("div");
    const stopBtn = makeFakeElement("button");
    const statusEl = makeFakeElement("span");
    const enc = new TextEncoder();

    // Case A: Server finishes cleanly after cancelUrl -> AbortController must NOT abort early
    let streamController;
    let streamSignal;
    let abortStateAtCancelPost = null;

    const ctrl = createAdvisorController({
      messagesEl,
      stopBtn,
      statusEl,
      cancelGraceMs: 120,
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      fetchImpl: async (url, opts) => {
        if (url === "/api/advisor/stream") {
          streamSignal = opts.signal;
          const body = new ReadableStream({
            start(controller) {
              streamController = controller;
              controller.enqueue(
                enc.encode('event: text_delta\ndata: {"type":"text_delta","text":"Partial answer"}\n\n'),
              );
            },
          });
          return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
        }
        if (url === "/api/advisor/cancel") {
          abortStateAtCancelPost = streamSignal.aborted;
          streamController.enqueue(
            enc.encode('event: status\ndata: {"type":"status","status":"cancelled","clean_text":"Partial answer"}\n\n'),
          );
          streamController.close();
          return Response.json({ ok: true });
        }
        return Response.json({}, { status: 404 });
      },
    });

    const sendPromise = ctrl.send("Long query");
    await new Promise((r) => setTimeout(r, 15));
    await ctrl.stop();
    await sendPromise;

    assert.equal(abortStateAtCancelPost, false, "cancelUrl must be posted BEFORE AbortController aborts");
    assert.equal(streamSignal.aborted, false, "Clean server cancel within grace must not fire fallback abort");
    assert.equal(statusEl.textContent, "Stopped");
    assert.equal(messagesEl.children[1].children[0].textContent, "Partial answer");
    ctrl.destroy();

    // Case B: Hung server -> fallback abort fires after cancelGraceMs
    let hungSignal;
    let abortOrder = [];
    const ctrlHung = createAdvisorController({
      messagesEl: makeFakeElement("div"),
      stopBtn: makeFakeElement("button"),
      cancelGraceMs: 25,
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      fetchImpl: async (url, opts) => {
        if (url === "/api/advisor/stream") {
          hungSignal = opts.signal;
          hungSignal.addEventListener("abort", () => abortOrder.push("abort"));
          const body = new ReadableStream({ start() {} });
          return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
        }
        if (url === "/api/advisor/cancel") {
          abortOrder.push("cancel_post");
          return Response.json({ ok: true });
        }
        return Response.json({}, { status: 404 });
      },
    });

    const hungSend = ctrlHung.send("Hung query");
    await new Promise((r) => setTimeout(r, 10));
    await ctrlHung.stop();
    await hungSend;
    assert.equal(hungSignal.aborted, true, "Fallback abort must fire after cancelGraceMs");
    assert.deepEqual(abortOrder, ["cancel_post", "abort"]);
    ctrlHung.destroy();
  });
});

test("Hooks 1, 2, 3, 4, 5, 6: renderPreview, canUndo, tool traces, legacy SSE aliases, inline activity, extraCtx/getHeaders/streamUrl(ctx), formatProposal & lifecycle callbacks", async () => {
  await withFakeDom(async () => {
    const messagesEl = makeFakeElement("div");
    const statusEl = makeFakeElement("span");
    const seenRequests = [];
    const appliedCallbacks = [];
    const undoneCallbacks = [];
    const toasts = [];
    const refreshed = [];
    const events = [];

    // Hook 1 direct check on renderProposalCard
    const previewCard = renderProposalCard(
      { id: "direct-1", action: "run_discover", title: "Scout area", status: "ready" },
      {
        renderPreview: (p, st) => {
          const d = globalThis.document.createElement("div");
          d.className = "custom-preview";
          d.textContent = `Preview:${p.title}:${st}`;
          return d;
        },
        canUndo: (p) => p.action !== "run_discover",
        onApply: async () => {},
        onUndo: async () => {},
      },
    );
    assert.equal(previewCard.querySelector(".custom-preview").textContent, "Preview:Scout area:ready");
    previewCard.setProposalState("applied");
    assert.equal(previewCard.querySelector(".custom-preview").textContent, "Preview:Scout area:applied");
    const undoBtns = previewCard.querySelectorAll("button").filter((b) => nodeText(b).includes("Undo"));
    assert.equal(undoBtns.length, 0, "canUndo returning false must omit Undo button");

    const ctrl = createAdvisorController({
      messagesEl,
      statusEl,
      fenceTag: "health-proposal",
      streamUrl: ({ extraCtx }) => (extraCtx.dailyCheckin ? "/api/advisor/daily-checkin" : "/api/advisor/stream"),
      getHeaders: ({ kind, extraCtx }) => ({
        "X-Timezone": "America/Los_Angeles",
        "X-Req-Kind": kind,
        ...(extraCtx?.dailyCheckin ? { "X-Checkin": "1" } : {}),
      }),
      getRequestBody: ({ message, threadId, extraCtx }) => ({
        message,
        thread_id: threadId,
        force_new: Boolean(extraCtx.forceNew),
      }),
      formatToolStep: (st) => `Friendly:${st.tool}:${st.state || ""}`,
      formatToolSummary: (steps, live) => (live ? `Live(${steps.length})` : `Done(${steps.length})`),
      formatProposal: (p) => ({
        ...p,
        actionLabel: p.action === "save_habit" ? "Save Habit" : p.action,
        canUndo: p.action !== "run_discover",
      }),
      renderProposalPreview: (p) => {
        const el = globalThis.document.createElement("div");
        el.className = "hook-preview";
        el.textContent = `P:${p.id}`;
        return el;
      },
      onProposalApplied: async (prop, data) => {
        appliedCallbacks.push({ id: prop.id, data });
        return prop.id === "p-suppress"; // suppress default toast/refresh for p-suppress
      },
      onProposalUndone: async (prop, data) => {
        undoneCallbacks.push({ id: prop.id, data });
        return true; // suppress default toast/refresh on undo
      },
      onDataChanged: (hints) => refreshed.push(hints),
      notify: (msg) => toasts.push(msg),
      onEvent: (t, ev) => events.push({ t, ev }),
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      fetchImpl: async (url, opts) => {
        seenRequests.push({
          url,
          headers: opts?.headers || {},
          body: opts?.body ? JSON.parse(opts.body) : null,
        });
        if (url === "/api/advisor/daily-checkin") {
          return makeStreamResponse([
            'event: init\ndata: {"type":"init","thread":{"id":"th-99","title":"Check-in"}}\n\n',
            'event: tool_start\ndata: {"type":"tool_start","index":0,"tool":"python_stats"}\n\n',
            'event: tool_end\ndata: {"type":"tool_end","index":0,"tool":"python_stats","duration":0.5}\n\n',
            'event: step\ndata: {"type":"step","step":{"index":1,"tool":"read_logs","state":"DONE"}}\n\n',
            'event: delta\ndata: {"type":"delta","content":"Cumulative prose"}\n\n',
            'event: text\ndata: {"type":"text","text":" + more"}\n\n',
            'event: proposals\ndata: {"type":"proposals","items":[{"id":"p-suppress","action":"save_habit","title":"Walk 10m","status":"pending"}]}\n\n',
            'event: done\ndata: {"type":"done","model":"helium"}\n\n',
          ]);
        }
        if (url === "/api/advisor/proposals/apply") {
          return Response.json({ ok: true, summary: "Saved", proposal: { id: "p-suppress", status: "applied" } });
        }
        if (url === "/api/advisor/proposals/undo") {
          return Response.json({ ok: true, summary: "Reverted", proposal: { id: "p-suppress", status: "undone" } });
        }
        return Response.json({}, { status: 404 });
      },
    });

    await ctrl.send("Evening Check-In", { dailyCheckin: true, forceNew: true });

    // Hook 5: dynamic streamUrl, getHeaders, extraCtx
    assert.equal(seenRequests[0].url, "/api/advisor/daily-checkin");
    assert.equal(seenRequests[0].headers["X-Timezone"], "America/Los_Angeles");
    assert.equal(seenRequests[0].headers["X-Checkin"], "1");
    assert.deepEqual(seenRequests[0].body, {
      message: "Evening Check-In",
      thread_id: "",
      force_new: true,
    });
    assert.equal(ctrl.getThreadId(), "th-99");

    // Hook 2 & 3: deduplicated tool trace (2 steps: index 0 merged tool_start+tool_end, index 1 step)
    const assistantBubble = messagesEl.children[1];
    const traceEl = assistantBubble.querySelector(".tb-tool-trace");
    assert.ok(traceEl, "Expected collapsible <details class='tb-tool-trace'>");
    assert.equal(traceEl.open, false, "Tool trace should collapse once prose arrives / on done");
    assert.equal(traceEl.children[0].textContent, "Done(2)");
    assert.equal(traceEl.children[1].children.length, 2);
    assert.equal(traceEl.children[1].children[0].textContent, "Friendly:python_stats:DONE");
    assert.equal(traceEl.children[1].children[1].textContent, "Friendly:read_logs:DONE");

    // Hook 3: cumulative delta + incremental text combined cleanly
    const bodyEl = assistantBubble.querySelector(".chat-body");
    assert.equal(bodyEl.textContent, "Cumulative prose + more");

    // Hook 4: inline live activity cleaned up after finish; statusEl mirrored
    assert.equal(assistantBubble.querySelector(".chat-live-activity"), null);
    assert.equal(statusEl.textContent, "Ready");

    // Hook 6: formatProposal + renderProposalPreview + onProposalApplied/Undone suppression
    const card = assistantBubble.querySelector(".tb-proposal");
    assert.ok(card.querySelector(".hook-preview"));
    assert.match(nodeText(card), /Save Habit/);
    const applyBtn = card.querySelectorAll("button").find((b) => nodeText(b).includes("Apply"));
    applyBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(appliedCallbacks.length, 1);
    assert.equal(toasts.length, 0, "onProposalApplied returning true must suppress default toast");
    assert.equal(refreshed.length, 0, "onProposalApplied returning true must suppress default onDataChanged");

    const undoBtn = card.querySelectorAll("button").find((b) => nodeText(b).includes("Undo"));
    assert.ok(undoBtn);
    undoBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(undoneCallbacks.length, 1);
    assert.equal(toasts.length, 0, "onProposalUndone returning true must suppress default toast");

    // Also check legacy standalone cancelled SSE event
    const cancelCtrl = createAdvisorController({
      messagesEl: makeFakeElement("div"),
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      fetchImpl: async () =>
        makeStreamResponse([
          'event: delta\ndata: {"type":"delta","text":"Halfway"}\n\n',
          'event: cancelled\ndata: {"type":"cancelled"}\n\n',
        ]),
    });
    await cancelCtrl.send("Stop mid-way");
    assert.equal(cancelCtrl.getState().streaming, false);
    cancelCtrl.destroy();

    ctrl.destroy();
  });
});

test("Hooks 7, 8, 9, 10, 11: deduplicated ensureLoaded, thread hooks, starter chips, empty state, quickPromptSelector, Retry gating, decorateTurnFooter, renderUserBubble, onUnauthorized, onTablePaste & convenience methods", async () => {
  await withFakeDom(async () => {
    const messagesEl = makeFakeElement("div");
    const inputEl = makeFakeElement("textarea");
    const threadSelectEl = makeFakeElement("select");
    const threadBarEl = makeFakeElement("div");
    const starterPromptsEl = makeFakeElement("div");
    const contextSubtitleEl = makeFakeElement("span");
    const quickRoot = makeFakeElement("div");
    const quickBtn = makeFakeElement("button");
    quickBtn.dataset.quickPrompt = "Quick prompt text";
    quickRoot.append(quickBtn);

    let drawerOpen = false;
    const drawerCtrl = { setOpen: (v) => { drawerOpen = Boolean(v); } };
    const fetchLog = [];
    let confirmResult = false;
    let unauthorizedCount = 0;
    let return401 = false;
    let tablePasted = "";
    const decoratedFooters = [];

    const ctrl = createAdvisorController({
      messagesEl,
      inputEl,
      threadSelectEl,
      threadBarEl,
      starterPromptsEl,
      contextSubtitleEl,
      drawerCtrl,
      useThreads: true,
      getThreadsUrl: () => "/api/advisor/threads?lesson_id=L1",
      getCreateThreadBody: () => ({ title: "Lesson Chat", lesson_id: "L1" }),
      formatThreadOption: (t) => `${t.title} (${t.message_count ?? 0})`,
      confirmDeleteThread: async () => confirmResult,
      starterPrompts: () => [
        "Plain chip",
        { label: "Break the tie", prompt: "Compare my top 2 options directly", extraCtx: { mode: "tie" } },
      ],
      renderEmptyState: () => {
        const div = globalThis.document.createElement("div");
        div.className = "custom-empty";
        div.textContent = "Welcome empty state";
        return div;
      },
      quickPromptSelector: "[data-quick-prompt]",
      quickPromptRoot: quickRoot,
      decorateTurnFooter: (footerEl, msg) => {
        decoratedFooters.push(msg.content);
        const extra = globalThis.document.createElement("button");
        extra.type = "button";
        extra.className = "custom-footer-btn";
        extra.textContent = "Protocol";
        footerEl.append(extra);
      },
      renderUserBubble: (msg) => {
        const el = globalThis.document.createElement("div");
        el.className = "chat-msg chat-msg-user custom-user-bubble";
        el.textContent = `USER:${msg.content}`;
        return el;
      },
      onUnauthorized: () => { unauthorizedCount += 1; },
      onTablePaste: (md) => { tablePasted = md; },
      renderMarkdownFn: (el, text) => { el.textContent = text; },
      fetchImpl: async (url, opts) => {
        fetchLog.push({ url, method: opts?.method || "GET", body: opts?.body ? JSON.parse(opts.body) : null });
        if (return401) return Response.json({ detail: "Auth required" }, { status: 401 });
        if (url === "/api/advisor/threads?lesson_id=L1") {
          await new Promise((r) => setTimeout(r, 10));
          return Response.json({
            threads: [
              { id: "t1", title: "Alpha", message_count: 4 },
              { id: "t2", title: "Beta", message_count: 0 },
            ],
          });
        }
        if (url === "/api/advisor/threads/t1/messages") {
          return Response.json({
            messages: [
              { id: "m1", role: "user", content: "First Q" },
              { id: "m2", role: "assistant", content: "First A", model: "m-1", tool_trace: [{ tool: "search", duration: 0.2 }] },
              { id: "m3", role: "user", content: "Second Q" },
              { id: "m4", role: "assistant", content: "Second A", model: "m-2" },
            ],
          });
        }
        if (url === "/api/advisor/threads/t2/messages") {
          return Response.json({ messages: [] });
        }
        if (url === "/api/advisor/threads" && opts?.method === "POST") {
          return Response.json({ thread: { id: "t3", title: "Lesson Chat", message_count: 0 } });
        }
        if (url === "/api/advisor/threads/t1" && opts?.method === "DELETE") {
          return Response.json({ ok: true });
        }
        if (url === "/api/advisor/stream") {
          return makeStreamResponse([
            'event: done\ndata: {"type":"done","clean_text":"Streamed reply","model":"m-3"}\n\n',
          ]);
        }
        return Response.json({}, { status: 404 });
      },
    });

    // Hook 7: concurrent ensureLoaded() deduplicates to ONE GET
    await Promise.all([ctrl.ensureLoaded(), ctrl.ensureLoaded()]);
    const threadGets = fetchLog.filter((r) => r.url === "/api/advisor/threads?lesson_id=L1");
    assert.equal(threadGets.length, 1, "Concurrent ensureLoaded() must deduplicate in-flight requests");
    // Second call after loaded is a no-op
    await ctrl.ensureLoaded();
    assert.equal(fetchLog.filter((r) => r.url === "/api/advisor/threads?lesson_id=L1").length, 1);

    // formatThreadOption
    assert.equal(threadSelectEl.children[0].textContent, "Alpha (4)");
    assert.equal(threadSelectEl.children[1].textContent, "Beta (0)");

    // Hook 2 historical hydration + Hook 9 latest-turn Retry gating + decorateTurnFooter + renderUserBubble
    assert.equal(messagesEl.children.length, 4);
    assert.equal(messagesEl.children[0].textContent, "USER:First Q");
    assert.ok(messagesEl.children[1].querySelector(".tb-tool-trace"), "Historical tool_trace must hydrate");
    assert.equal(messagesEl.children[1].querySelector(".tb-turn-retry-btn"), null, "Earlier assistant turn must NOT have Retry");
    assert.ok(messagesEl.children[3].querySelector(".tb-turn-retry-btn"), "Latest assistant turn MUST have Retry");
    assert.ok(messagesEl.children[3].querySelector(".custom-footer-btn"), "decorateTurnFooter must run");
    assert.deepEqual(decoratedFooters, ["First A", "Second A"]);

    // Hook 7: confirmDeleteThread returning false aborts DELETE; true proceeds
    confirmResult = false;
    await ctrl.deleteThread("t1");
    assert.equal(fetchLog.some((r) => r.method === "DELETE"), false);
    confirmResult = true;
    await ctrl.deleteThread("t1");
    assert.equal(fetchLog.some((r) => r.method === "DELETE" && r.url === "/api/advisor/threads/t1"), true);

    // Hook 8: Empty state renders on t2 (0 messages)
    assert.ok(messagesEl.querySelector(".custom-empty"), "Empty thread must render custom empty state");

    // Hook 8: { label, prompt } starter chips
    const chips = starterPromptsEl.querySelectorAll("button");
    assert.equal(chips.length, 2);
    assert.equal(nodeText(chips[0]), "Plain chip");
    assert.equal(nodeText(chips[1]), "Break the tie");
    chips[1].dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 15));
    const streamReq = fetchLog.find((r) => r.url === "/api/advisor/stream");
    assert.equal(streamReq.body.message, "Compare my top 2 options directly");
    assert.equal(messagesEl.querySelector(".custom-empty"), null, "Empty state must clear on first send");

    // Hook 8: quickPromptSelector delegated click
    quickBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(fetchLog.filter((r) => r.url === "/api/advisor/stream").length, 2);
    assert.equal(fetchLog[fetchLog.length - 1].body.message, "Quick prompt text");

    // Hook 7: getCreateThreadBody
    const created = await ctrl.createThread();
    assert.equal(created.id, "t3");
    const postCreate = fetchLog.find((r) => r.url === "/api/advisor/threads" && r.method === "POST");
    assert.deepEqual(postCreate.body, { title: "Lesson Chat", lesson_id: "L1" });

    // Hook 11: prefill, openWithPrompt, refreshPrompts, setContextSubtitle, getState
    ctrl.setContextSubtitle("Helping with: House move");
    assert.equal(contextSubtitleEl.textContent, "Helping with: House move");
    ctrl.prefill("Draft check");
    assert.equal(inputEl.value, "Draft check");
    await ctrl.openWithPrompt("Audit org", { autoSend: true, orgId: "o1" });
    assert.equal(drawerOpen, true);
    assert.equal(fetchLog.filter((r) => r.url === "/api/advisor/stream").length, 3);
    ctrl.refreshPrompts();
    const snap = ctrl.getState();
    assert.equal(snap.streaming, false);
    assert.equal(snap.activeThreadId, "t3");
    assert.equal(snap.loaded, true);
    assert.ok(Array.isArray(snap.threads) && snap.threads.length >= 2);
    assert.ok(Array.isArray(snap.messages) && snap.messages.length >= 2);

    // Hook 10: onUnauthorized on 401
    return401 = true;
    await ctrl.send("Will 401");
    assert.equal(unauthorizedCount, 1);

    // Hook 10: onTablePaste forwarded to initChatComposer
    const origDOMParser = globalThis.DOMParser;
    globalThis.DOMParser = class {
      parseFromString() {
        const th1 = { textContent: "A" };
        const th2 = { textContent: "B" };
        const td1 = { textContent: "1" };
        const td2 = { textContent: "2" };
        const tr1 = { querySelectorAll: () => [th1, th2] };
        const tr2 = { querySelectorAll: () => [td1, td2] };
        return { querySelector: () => ({ querySelectorAll: () => [tr1, tr2] }) };
      }
    };
    try {
      inputEl.dispatchEvent({
        type: "paste",
        preventDefault() {},
        clipboardData: { getData: (t) => (t === "text/html" ? "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>" : "") },
      });
      assert.equal(tablePasted, "| A | B |\n| --- | --- |\n| 1 | 2 |");
    } finally {
      globalThis.DOMParser = origDOMParser;
    }

    ctrl.destroy();
  });
});
