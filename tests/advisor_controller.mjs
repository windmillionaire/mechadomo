import assert from "node:assert/strict";
import test from "node:test";

import {
  createAdvisorController,
  readSSEStream,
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
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    },
    dispatchEvent(ev) {
      for (const fn of listeners.get(ev.type) || []) fn(ev);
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
