import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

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
      state, getActivePracticeTestSlug: () => "test", TextDecoder, tzHeaders: noop,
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
    state, Headers, FormData, browserTimezone: () => "", renderAllViews: noop, loadBoard: noop,
    updateOfflineBanner: noop, showToast: noop, checkServerAwake: async () => true,
    offlineQueue: {
      enqueue: async (_, payload) => queue.push({ client_id: "change", user_scope: owner, payload }),
      list: async () => [...queue],
      remove: async ([id]) => { assert.equal(id, "change"); queue.pop(); },
    },
    fetch: async (url, options) => {
      if (!status) throw new TypeError("Failed to fetch");
      assert.equal(options.headers.get("X-Toolbox-Queue-Owner"), owner);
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

test("Learn ignores duplicate grading inputs during a request and retries the same ID", async () => {
  const state = { reviewQueue: [{ id: "A" }, { id: "B" }], reviewIndex: 0, dueCount: 2,
    reviewReviewedToday: 0, reviewShownAt: Date.now(), reviewFlipped: true, pendingSyncCount: 0 };
  const requests = [];
  const stored = [];
  let saving = false;
  const { gradeCurrentCard } = handlers("learn", ["gradeCurrentCard"], {
    state, apiJson: async (_, { body }) => { requests.push(body); throw new Error("offline"); },
    enqueuePendingReview: async (payload) => {
      if (!saving) throw new Error("storage unavailable");
      stored.push(payload);
    },
    showToast: () => {}, setOfflineBanner: () => {}, updateDueBadges: () => {},
    renderReviewSession: () => { state.reviewFlipped = false; },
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
  assert.equal(state.reviewReviewedToday, 1);
});

test("Language batches, retains rejected IDs and resumes after an interrupted sync", async () => {
  for (const size of [199, 200, 201]) {
    let pending = Array.from({ length: size }, (_, index) => ({
      user_scope: "owner", client_id: String(index), payload: { client_review_id: String(index) },
    }));
    const batches = [];
    const { syncPendingReviews } = handlers("language-lab", ["syncPendingReviews"], {
      reviewQueue: {
        list: async () => [...pending],
        remove: async (ids) => { pending = pending.filter((item) => !ids.includes(item.client_id)); },
      },
      checkServerAwake: async () => true, refreshOfflineBadge: () => {}, showToast: () => {},
      apiJson: async (_, { headers, body }) => {
        const ids = JSON.parse(body).reviews.map((item) => item.client_review_id);
        batches.push(ids.length);
        assert.equal(headers["X-Toolbox-Queue-Owner"], "owner");
        if (batches.length === 2) throw new Error("disconnected");
        return { accepted_ids: ids.filter((id) => !["0", "1"].includes(id)),
          duplicate_ids: ["1"], rejected_ids: ["0"] };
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
