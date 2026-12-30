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
      toggle(c, f) { if (f === undefined) { if (this._set.has(c)) this._set.delete(c); else this._set.add(c); } else if (f) this._set.add(c); else this._set.delete(c); },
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
    replaceChildren(...nodes) {
      el.children = [];
      el.append(...nodes);
    },
    remove() {
      if (el.parentNode) {
        el.parentNode.children = el.parentNode.children.filter((c) => c !== el);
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
    dispatchEvent(ev) {
      for (const fn of [...(listeners.get(ev.type) || [])]) fn(ev);
    },
    querySelector(sel) {
      return el.querySelectorAll(sel)[0] ?? null;
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const child of node.children || []) {
          if (typeof child !== "object" || !child) continue;
          if (sel === "button" && child.tagName === "BUTTON") out.push(child);
          else if (sel.startsWith(".") && String(child.className || "").split(/\s+/).includes(sel.slice(1))) out.push(child);
          walk(child);
        }
      };
      walk(el);
      return out;
    },
    scrollTop: 0,
    scrollHeight: 100,
    clientHeight: 100,
    isContentEditable: false,
  };
  return el;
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
  const origDoc = globalThis.document;
  const origWin = globalThis.window;
  globalThis.document = {
    createElement: (tag) => makeFakeElement(tag),
    createElementNS: (_ns, tag) => makeFakeElement(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  globalThis.window = {
    setInterval: () => 1,
    clearInterval: () => {},
    setTimeout: () => 1,
    clearTimeout: () => {},
    requestAnimationFrame: (fn) => { fn(); return 1; },
    cancelAnimationFrame: () => {},
    matchMedia: () => ({ matches: false }),
  };

  try {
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

    const nodeText = (n) => {
      if (typeof n === "string") return n;
      if (!n || typeof n !== "object") return "";
      return [n.textContent || "", ...(n.children || []).map(nodeText)].join("");
    };
    // Click the Apply button on the rendered proposal card
    const buttons = proposalsEl.querySelectorAll("button");
    const applyBtn = buttons.find((b) => nodeText(b).includes("Apply"));
    assert.ok(applyBtn, "Expected Apply button on proposal card");
    applyBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 10));

    assert.ok(calls.some((c) => c.url === "/api/advisor/proposals/apply"));
    assert.deepEqual(refreshed, [["items"]]);
    assert.ok(toasts.some((t) => t.msg === "Added milk"));

    await ctrl.stop();
    assert.ok(calls.some((c) => c.url === "/api/advisor/cancel"));
    ctrl.destroy();
  } finally {
    globalThis.document = origDoc;
    globalThis.window = origWin;
  }
});

test("createAdvisorController coalesces rapid text_delta via rafThrottle and cancels pending frame on done/error", async () => {
  const origDoc = globalThis.document;
  const origWin = globalThis.window;

  let nextFrameId = 1;
  const rafQueue = new Map();
  let cancelledCount = 0;
  const flushFrames = () => {
    const entries = [...rafQueue.entries()];
    rafQueue.clear();
    for (const [, fn] of entries) fn();
  };

  globalThis.document = {
    createElement: (tag) => makeFakeElement(tag),
    createElementNS: (_ns, tag) => makeFakeElement(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  globalThis.window = {
    setInterval: () => 1,
    clearInterval: () => {},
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
    matchMedia: () => ({ matches: false }),
  };

  try {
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
            // Flush once mid-stream: 3 deltas must coalesce into a single renderMarkdownFn call
            flushFrames();
            // Queue another delta, then emit done immediately before the next frame fires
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
    // Flushing any remaining queued frames (e.g. autoScroll's rAF) must NOT trigger a stale markdown rebuild
    flushFrames();

    assert.deepEqual(renderCalls, ["One two three", "Final clean text"]);
    const bodyEl = messagesEl.children[1].children[0];
    assert.equal(bodyEl.textContent, "Final clean text");
    ctrl.destroy();

    // Error event must also cancel any pending text_delta rAF so stale prose never overwrites the error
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
  } finally {
    globalThis.document = origDoc;
    globalThis.window = origWin;
  }
});

test("renderProposalCard pauses/resumes undo timer on focusin/focusout and cleans up listeners via AbortController", () => {
  const origDoc = globalThis.document;
  const origWin = globalThis.window;

  let nextTimerId = 1;
  const timers = new Map();

  globalThis.document = {
    createElement: (tag) => makeFakeElement(tag),
    createElementNS: (_ns, tag) => makeFakeElement(tag),
    querySelector: () => null,
    activeElement: null,
  };
  globalThis.window = {
    setTimeout: (fn, ms) => {
      const id = nextTimerId++;
      timers.set(id, { fn, ms });
      return id;
    },
    clearTimeout: (id) => {
      timers.delete(id);
    },
    matchMedia: () => ({ matches: true }),
  };

  try {
    const card = renderProposalCard(
      { id: "p-focus", action: "save", title: "Save item", status: "applied" },
      { onUndo: async () => {}, undoWindowMs: 10000 },
    );

    // Must register real focusin/focusout/mouseenter/mouseleave listeners (not dead onfocusin properties)
    assert.equal(card.onfocusin, undefined);
    assert.equal(card.onfocusout, undefined);
    assert.equal(card.listenerCount("focusin"), 1);
    assert.equal(card.listenerCount("focusout"), 1);
    assert.equal(card.listenerCount("mouseenter"), 1);
    assert.equal(card.listenerCount("mouseleave"), 1);
    assert.equal(timers.size, 1);

    // Keyboard focus inside card pauses the 10s undo countdown
    card.dispatchEvent({ type: "focusin" });
    assert.equal(card.dataset.paused, "true");
    assert.equal(timers.size, 0);

    // Focus moving between children inside card keeps countdown paused
    const undoBtn = card.querySelectorAll("button")[0];
    assert.ok(undoBtn);
    card.dispatchEvent({ type: "focusout", relatedTarget: undoBtn });
    assert.equal(card.dataset.paused, "true");
    assert.equal(timers.size, 0);

    // Focus leaving the card resumes the countdown
    const outsideEl = makeFakeElement("button");
    card.dispatchEvent({ type: "focusout", relatedTarget: outsideEl });
    assert.equal(card.dataset.paused, undefined);
    assert.equal(timers.size, 1);

    // Re-rendering via setProposalState aborts the per-render AbortController and removes all listeners
    card.setProposalState("undone");
    assert.equal(card.listenerCount("focusin"), 0);
    assert.equal(card.listenerCount("focusout"), 0);
    assert.equal(card.listenerCount("mouseenter"), 0);
    assert.equal(card.listenerCount("mouseleave"), 0);
  } finally {
    globalThis.document = origDoc;
    globalThis.window = origWin;
  }
});
