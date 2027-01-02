import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

import { readSSEStream } from "../packages/toolbox-core/toolbox_core/ui/static/advisor.js";
import { rafThrottle } from "../packages/toolbox-core/toolbox_core/ui/static/motion.js";

function readJsSources(dir) {
  const sources = [];
  for (const entry of readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
    if (entry.name.startsWith(".") || entry.name === "node_modules") continue;
    const fullPath = join(dir, entry.name);
    if (entry.isDirectory()) {
      sources.push(...readJsSources(fullPath));
    } else if (entry.isFile() && entry.name.endsWith(".js")) {
      sources.push(readFileSync(fullPath, "utf8"));
    }
  }
  return sources;
}

// Load top-level handlers without running each app's DOM/bootstrap code.
function handlers(app, names, globals) {
  const staticDir = fileURLToPath(new URL(`../apps/${app}/app/static`, import.meta.url));
  const sources = readJsSources(staticDir);
  const functions = names.map((name) => {
    const pattern = new RegExp(`^(?:export\\s+(?:default\\s+)?)?((?:async\\s+)?function\\s+${name}\\()`, "m");
    for (const source of sources) {
      const match = pattern.exec(source);
      if (!match) continue;
      const start = match.index + match[0].length - match[1].length;
      const end = source.slice(start).search(/^}$/m);
      assert.notEqual(end, -1, name);
      return source.slice(start, start + end + 1);
    }
    assert.fail(`Handler function not found: ${name}`);
  });
  return vm.runInNewContext(functions.join("\n") + `\n({${names.join(",")}})`, globals);
}

test("Study retains drafts on pre-save failures and clears only after turn_started", async () => {
  for (const status of [409, 429, "offline", "truncated", "accepted"]) {
    const state = { activeTopicId: "topic", activeTestDraft: { hasUnsavedDraft: true } };
    const storage = new Map();
    const messages = [];
    const noop = () => {};
    let savedBeforeRequest;
    const getBoundingClientRect = () => ({ top: 0 });
    const { submitPracticeTestFromIframe } = handlers("study-studio", [
      "submitPracticeTestFromIframe", "streamTurnRequest", "saveTestDraft", "clearSavedTestDraft", "testDraftKey",
    ], {
      state, getActivePracticeTestSlug: () => "test", readSSEStream, rafThrottle, tzHeaders: noop,
      fetch: async () => {
        savedBeforeRequest = storage.size;
        if (status === "offline") throw new TypeError("Failed to fetch");
        if (status === "truncated") return new Response("event: turn_started\n");
        if (status === "accepted") return new Response("event: turn_started\ndata: {}\n\n");
        return Response.json({ detail: "busy" }, { status });
      },
      api: async () => ({ topics: [] }), document: { createElement: () => ({}) },
      renderTurnElement: () => ({
        wrap: { getBoundingClientRect }, setLiveStatus: noop, collapseSteps: noop,
        prose: { replaceChildren: noop, append: noop }, updateFooter: noop,
      }),
      stopRunningTopicPoll: noop, syncComposerBusyControls: noop, syncRetryButtonsState: noop,
      describeLiveActivity: noop, formatElapsed: noop, clearInterval: noop, setInterval: noop, renderTopicList: noop,
      localStorage: { setItem: storage.set.bind(storage), removeItem: storage.delete.bind(storage) },
      els: {
        modelSelect: {}, effortSelect: {}, stopBtn: {}, starterCards: {}, turnList: { append: noop },
        chatScroll: { addEventListener: noop, removeEventListener: noop, getBoundingClientRect },
      },
      setArtifactExpanded: noop, setMobileView: noop,
      showToast: noop, postToArtifactFrame: (message) => messages.push(message.type),
    });
    await submitPracticeTestFromIframe({ slug: "test", answers: { q1: { text: "answer" } } });
    assert.equal(savedBeforeRequest, 1);
    if (status === "accepted") {
      assert.equal(storage.size, 0);
      assert.equal(state.activeTestDraft, null);
      assert.deepEqual(messages, []);
    } else {
      assert.equal(JSON.parse([...storage.values()][0]).q1.text, "answer");
      assert.equal(state.activeTestDraft.hasUnsavedDraft, true);
      assert.deepEqual(messages, ["study-studio:submit-rejected"]);
    }
  }
});

test("Schedule queues rejected fetches and retains changes until acknowledged", async () => {
  const queue = [];
  const owner = "user1";
  let status = 0;
  const state = { offlineMode: false, pendingOfflineCount: 0 };
  const noop = () => {};
  const { toggleTaskDone, flushOfflineQueue } = handlers("schedule", [
    "apiFetch", "toggleTaskDone", "queueHttpOp", "flushOfflineQueue", "refreshOfflineQueueCount", "setOfflineStatus",
  ], {
    state, Headers, FormData, getTimezoneHeaders: () => ({ "X-Timezone": "America/New_York" }),
    renderAllViews: noop, loadBoard: noop,
    updateOfflineBanner: noop, showToast: noop, checkServerAwake: async () => true,
    offlineQueue: {
      enqueue: async (_, payload) => queue.push({ client_id: "change", user_scope: owner, payload }),
      list: async () => [...queue],
      remove: async ([id]) => { assert.equal(id, "change"); queue.pop(); },
    },
    fetch: async (url, options) => {
      if (!status) throw new TypeError("Failed to fetch");
      assert.equal(options.headers.get("X-Toolbox-Queue-Owner"), owner);
      assert.equal(options.headers.get("X-Timezone"), "America/New_York");
      assert.equal(url, "/api/tasks/a");
      assert.equal(JSON.parse(options.body).status, "done");
      return Response.json({ task: { id: "a" } }, { status });
    },
  });
  const task = { id: "a", status: "todo" };
  await toggleTaskDone(task);
  assert.equal(task.status, "done");
  assert.equal(queue.length, 1);
  for (status of [0, 401, 403, 429, 503]) {
    assert.equal(await flushOfflineQueue(), false);
    assert.equal(queue.length, 1);
  }
  status = 200;
  assert.equal(await flushOfflineQueue(), true);
  assert.equal(queue.length, 0);
});

test("Memory ignores duplicate grading inputs during a request and retries the same ID", async () => {
  const state = {
    user: { id: "u1" },
    reviewQueue: [{ id: "A", deck_id: "d1" }, { id: "B", deck_id: "d1" }],
    decks: [{ id: "d1", due_total: 2 }],
    reviewIndex: 0,
    dueTotal: 2,
    reviewedToday: 0,
    cardShownAt: Date.now(),
    reviewRevealed: true,
    grading: false,
    pendingSyncCount: 0,
  };
  const requests = [];
  const stored = [];
  let saving = false;
  const { gradeCurrentCard } = handlers("memory", ["gradeCurrentCard"], {
    state,
    stopActiveAudio: () => {},
    apiJson: async (_, { body }) => { requests.push(body); throw new Error("offline"); },
    enqueuePendingReview: async (payload) => {
      if (!saving) throw new Error("storage unavailable");
      stored.push(payload);
    },
    showToast: () => {},
    renderDeckChips: () => {},
    renderReviewStage: () => { state.reviewRevealed = false; },
  });
  await Promise.all([gradeCurrentCard(3), gradeCurrentCard(4)]);
  assert.equal(requests.length, 1);
  assert.equal(state.reviewIndex, 0);
  saving = true;
  await Promise.all([gradeCurrentCard(3), gradeCurrentCard(3)]);
  assert.equal(requests.length, 2);
  assert.equal(stored.length, 1);
  assert.equal(stored[0].client_review_id, requests[0].client_review_id);
  assert.equal(state.reviewIndex, 1);
  assert.equal(state.reviewQueue[state.reviewIndex].id, "B");
  assert.equal(state.reviewedToday, 1);
});

test("Memory batches, retains rejected IDs and resumes after an interrupted sync", async () => {
  for (const size of [199, 200, 201]) {
    let pending = Array.from({ length: size }, (_, index) => ({
      user_scope: "owner", client_id: String(index), payload: { client_review_id: String(index) },
    }));
    const batches = [];
    const state = { user: { id: "owner" }, pendingSyncCount: 0, offlineMode: false };
    const { syncPendingReviews } = handlers("memory", ["syncPendingReviews"], {
      state,
      listPendingReviews: async () => [...pending],
      reviewOfflineQueue: {
        remove: async (ids) => { pending = pending.filter((item) => !ids.includes(item.client_id)); },
      },
      checkServerAwake: async () => true, updateOfflinePill: () => {}, showToast: () => {},
      apiJson: async (_, { headers, body }) => {
        const ids = body.reviews.map((item) => item.client_review_id);
        batches.push(ids.length);
        assert.equal(headers["X-Toolbox-Queue-Owner"], "owner");
        if (batches.length === 2) throw new Error("disconnected");
        return { accepted_ids: ids.filter((id) => !["0", "1"].includes(id)),
          duplicate_ids: ["1"], rejected_ids: ["0"], synced: ids.length - 1 };
      },
    });
    await syncPendingReviews();
    assert.deepEqual(batches, size > 200 ? [200, 1] : [size]);
    if (size > 200) {
      assert.deepEqual(pending.map((item) => item.client_id), ["0", "200"]);
      await syncPendingReviews();
    }
    assert.deepEqual(pending.map((item) => item.client_id), ["0"]);
  }
});

test("Study streamTurnRequest coalesces deltas via rafThrottle and cancels pending rAF on done/error", async () => {
  const prevWindow = globalThis.window;
  let nextFrameId = 1;
  /** @type {Map<number, () => void>} */
  const pendingFrames = new Map();
  let cancelledCount = 0;
  globalThis.window = /** @type {any} */ ({
    requestAnimationFrame: (cb) => {
      const id = nextFrameId++;
      pendingFrames.set(id, cb);
      return id;
    },
    cancelAnimationFrame: (id) => {
      if (pendingFrames.delete(id)) cancelledCount += 1;
    },
  });

  try {
    const noop = () => {};
    const getBoundingClientRect = () => ({ top: 0 });
    const renders = [];
    const appendedErrors = [];
    const state = {
      activeTopicId: "topic-1",
      streaming: false,
      bgRunning: false,
      turns: [],
      artifacts: [],
      topics: [],
    };
    const sseChunk = (ev, data) => `event: ${ev}\ndata: ${JSON.stringify(data)}\n\n`;
    const enc = new TextEncoder();

    // Case 1: multiple deltas coalesce into 1 rAF; trailing delta before done is cancelled
    let controller;
    const body1 = new ReadableStream({
      start(c) { controller = c; },
    });
    const { streamTurnRequest } = handlers("study-studio", ["streamTurnRequest"], {
      state, readSSEStream, rafThrottle, tzHeaders: noop,
      fetch: async () => new Response(body1, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
      api: async () => ({ topics: [] }),
      document: {
        createElement: () => ({ className: "", textContent: "" }),
      },
      renderTurnElement: () => ({
        wrap: { dataset: {}, getBoundingClientRect },
        promptText: { textContent: "" },
        prose: {
          replaceChildren: noop,
          append: (node) => appendedErrors.push(node.textContent),
        },
        renderSteps: noop,
        renderProposals: noop,
        proposalsHost: {},
        updateFooter: noop,
        setLiveStatus: noop,
        collapseSteps: noop,
      }),
      syncPendingProposalPlaceholder: noop,
      renderProseSafe: (_el, md, opts) => renders.push({ md, isFinal: Boolean(opts?.isFinal) }),
      renderArtifacts: noop, renderPinnedTrigger: noop, updateComposerPlaceholder: noop,
      refreshMemberQuota: noop, renderTopicList: noop, openPreview: async () => {},
      previewUrl: () => "", stopRunningTopicPoll: noop, syncComposerBusyControls: noop,
      syncRetryButtonsState: noop, describeLiveActivity: noop, formatElapsed: noop,
      clearInterval: noop, setInterval: noop, showToast: noop,
      els: {
        modelSelect: { value: "auto" }, effortSelect: { value: "medium" },
        stopBtn: {}, starterCards: {}, turnList: { append: noop },
        artifactFrame: { src: "" },
        chatScroll: { addEventListener: noop, removeEventListener: noop, getBoundingClientRect, scrollTop: 0, scrollHeight: 100, clientHeight: 100 },
      },
    });

    const reqPromise = streamTurnRequest({ url: "/api/topics/topic-1/turns", body: {}, initialPrompt: "Hi" });
    await new Promise((r) => setTimeout(r, 0));
    controller.enqueue(enc.encode(
      sseChunk("delta", { text: "He" })
      + sseChunk("delta", { text: "llo " })
      + sseChunk("delta", { text: "world" }),
    ));
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(pendingFrames.size, 1, "rapid deltas must coalesce into a single rAF frame");
    assert.equal(renders.length, 0, "no synchronous markdown rebuild before rAF fires");

    // Flush the single coalesced frame
    for (const [id, cb] of Array.from(pendingFrames.entries())) {
      pendingFrames.delete(id);
      cb();
    }
    assert.deepEqual(renders, [{ md: "Hello world", isFinal: false }]);

    // Enqueue another delta immediately followed by done — pending rAF must be cancelled before final render
    controller.enqueue(enc.encode(
      sseChunk("delta", { text: " stale" })
      + sseChunk("done", { turn_id: "t1", status: "COMPLETED", response: "Final answer", steps: [], artifacts: [] }),
    ));
    controller.close();
    assert.equal(await reqPromise, true);
    assert.equal(pendingFrames.size, 0, "done must cancel pending rAF frame");
    assert.ok(cancelledCount >= 1, "cancelAnimationFrame must be called on done");
    assert.deepEqual(renders[renders.length - 1], { md: "Final answer", isFinal: true });

    // Case 2: error SSE event cancels pending rAF so stale delta cannot overwrite error banner
    renders.length = 0;
    appendedErrors.length = 0;
    cancelledCount = 0;
    let errCtrl;
    const body2 = new ReadableStream({
      start(c) { errCtrl = c; },
    });
    const { streamTurnRequest: streamTurnErr } = handlers("study-studio", ["streamTurnRequest"], {
      state: { activeTopicId: "topic-1", streaming: false, bgRunning: false, turns: [], artifacts: [], topics: [] },
      readSSEStream, rafThrottle, tzHeaders: noop,
      fetch: async () => new Response(body2, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
      api: async () => ({ topics: [] }),
      document: { createElement: () => ({ className: "", textContent: "" }) },
      renderTurnElement: () => ({
        wrap: { dataset: {}, getBoundingClientRect },
        promptText: { textContent: "" },
        prose: { replaceChildren: noop, append: (node) => appendedErrors.push(node.textContent) },
        renderSteps: noop, renderProposals: noop, proposalsHost: {}, updateFooter: noop, setLiveStatus: noop, collapseSteps: noop,
      }),
      syncPendingProposalPlaceholder: noop,
      renderProseSafe: (_el, md, opts) => renders.push({ md, isFinal: Boolean(opts?.isFinal) }),
      renderArtifacts: noop, renderPinnedTrigger: noop, updateComposerPlaceholder: noop,
      refreshMemberQuota: noop, renderTopicList: noop, openPreview: async () => {},
      previewUrl: () => "", stopRunningTopicPoll: noop, syncComposerBusyControls: noop,
      syncRetryButtonsState: noop, describeLiveActivity: noop, formatElapsed: noop,
      clearInterval: noop, setInterval: noop, showToast: noop,
      els: {
        modelSelect: { value: "auto" }, effortSelect: { value: "medium" },
        stopBtn: {}, starterCards: {}, turnList: { append: noop },
        artifactFrame: { src: "" },
        chatScroll: { addEventListener: noop, removeEventListener: noop, getBoundingClientRect, scrollTop: 0, scrollHeight: 100, clientHeight: 100 },
      },
    });
    const errPromise = streamTurnErr({ url: "/api/topics/topic-1/turns", body: {}, initialPrompt: "Hi" });
    await new Promise((r) => setTimeout(r, 0));
    errCtrl.enqueue(enc.encode(
      sseChunk("delta", { text: "partial" })
      + sseChunk("error", { error: "Stream failed" }),
    ));
    errCtrl.close();
    await errPromise;
    assert.equal(pendingFrames.size, 0, "error must cancel pending rAF frame");
    assert.equal(renders.length, 0, "stale rAF render must not fire after error");
    assert.deepEqual(appendedErrors, ["Stream failed"]);
  } finally {
    if (prevWindow === undefined) delete globalThis.window;
    else globalThis.window = prevWindow;
  }
});

test("Travel createLiveTurnController & consumeSsePost coalesce deltas via rafThrottle and cancel on done/error", async () => {
  const prevWindow = globalThis.window;
  let nextFrameId = 1;
  /** @type {Map<number, () => void>} */
  const pendingFrames = new Map();
  let cancelledCount = 0;
  let clearedIntervals = 0;
  globalThis.window = /** @type {any} */ ({
    requestAnimationFrame: (cb) => {
      const id = nextFrameId++;
      pendingFrames.set(id, cb);
      return id;
    },
    cancelAnimationFrame: (id) => {
      if (pendingFrames.delete(id)) cancelledCount += 1;
    },
    setInterval: () => 42,
    clearInterval: () => { clearedIntervals += 1; },
  });

  try {
    const renders = [];
    const toasts = [];
    const noop = () => {};
    const state = {
      streamingTurns: new Map(),
      completedTurnIds: new Set(),
      scrollController: null,
      liveTurnId: "",
      tripDetail: null,
    };
    const sseChunk = (ev, data) => `event: ${ev}\ndata: ${JSON.stringify(data)}\n\n`;
    const enc = new TextEncoder();

    const { createLiveTurnController, consumeSsePost } = handlers(
      "travel-planner",
      ["createLiveTurnController", "consumeSsePost"],
      {
        window: globalThis.window,
        state,
        rafThrottle,
        readSSEStream,
        apiFetch: async (_url, opts) => {
          const parsed = JSON.parse(opts.body);
          const stream = new ReadableStream({
            start(c) {
              if (parsed.mode === "error") {
                c.enqueue(enc.encode(sseChunk("delta", { turn_id: "t-err", text: "partial" })));
                c.enqueue(enc.encode(sseChunk("error", { turn_id: "t-err", error: "Travel err" })));
              } else {
                c.enqueue(enc.encode(sseChunk("delta", { turn_id: "t-ok", text: "part1" })));
                c.enqueue(enc.encode(sseChunk("delta", { turn_id: "t-ok", text: "part2" })));
                c.enqueue(enc.encode(sseChunk("done", { turn_id: "t-ok" })));
              }
              c.close();
            },
          });
          return new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } });
        },
        handleTurnStarted: noop,
        handleTurnDelta: (p) => state.streamingTurns.get(p.turn_id)?.controller?.scheduleRender(),
        handleTurnStep: noop,
        handleTurnDone: (p) => {
          const rec = state.streamingTurns.get(p.turn_id);
          rec?.controller?.finish();
          state.streamingTurns.delete(p.turn_id);
        },
        updateRunningState: noop,
        showToast: (msg) => toasts.push(msg),
      },
    );

    // Direct controller test: rapid scheduleRender coalesces to 1 rAF; finish cancels pending rAF + interval
    const ctrl = createLiveTurnController((info) => renders.push(info));
    ctrl.startElapsed(noop);
    ctrl.scheduleRender();
    ctrl.scheduleRender();
    ctrl.scheduleRender();
    assert.equal(pendingFrames.size, 1);
    assert.equal(renders.length, 0);
    for (const [id, cb] of Array.from(pendingFrames.entries())) {
      pendingFrames.delete(id);
      cb();
    }
    assert.equal(renders.length, 1);
    ctrl.scheduleRender();
    assert.equal(pendingFrames.size, 1);
    ctrl.finish();
    assert.equal(pendingFrames.size, 0);
    assert.equal(cancelledCount, 1);
    assert.equal(clearedIntervals, 1);

    // consumeSsePost error path cancels pending rAF immediately and finally cleans up leftover turn
    cancelledCount = 0;
    const errCtrl = createLiveTurnController((info) => renders.push(info));
    state.liveTurnId = "t-err";
    state.streamingTurns.set("t-err", { controller: errCtrl, liveActivityEl: { remove: noop } });
    await consumeSsePost("/api/trips/1/turns", { mode: "error" });
    assert.equal(pendingFrames.size, 0);
    assert.ok(cancelledCount >= 1);
    assert.deepEqual(toasts, ["Travel err"]);
    assert.equal(state.streamingTurns.size, 0);
    assert.equal(state.liveTurnId, "");
  } finally {
    if (prevWindow === undefined) delete globalThis.window;
    else globalThis.window = prevWindow;
  }
});
