import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

// Minimal transaction/cursor fixture for CI environments with only Node installed.
function memoryDB() {
  const rows = new Map();
  const db = {
    close() {},
    transaction() {
      const tx = { objectStore: () => store };
      const finish = () => queueMicrotask(() => tx.oncomplete?.());
      const store = {
        put(row) { rows.set(row.client_id, structuredClone(row)); finish(); },
        add(row) { assert(!rows.has(row.client_id)); rows.set(row.client_id, structuredClone(row)); },
        getAll() {
          const request = { result: structuredClone([...rows.values()]) };
          queueMicrotask(() => request.onsuccess());
          return request;
        },
        openCursor() {
          const requests = [...rows.values()];
          const cursor = {};
          function advance() {
            const value = requests.shift();
            cursor.result = value && {
              value, continue: advance, delete: () => rows.delete(value.client_id),
            };
            queueMicrotask(() => cursor.onsuccess());
            if (!value) finish();
          }
          advance();
          return cursor;
        },
      };
      return tx;
    },
  };
  return {
    open() {
      const request = { result: db };
      queueMicrotask(() => request.onsuccess());
      return request;
    },
  };
}

const ui = readFileSync(new URL("../packages/toolbox-core/toolbox_core/ui/static/offline_queue.js", import.meta.url), "utf8");
const health = new URL("../apps/health-tracker/app/static/", import.meta.url);
const queueSource = readFileSync(new URL("offline_queue.js", health), "utf8");

function loadQueue(indexedDB) {
  let accept = false;
  const context = vm.createContext({ indexedDB, window: { indexedDB }, confirmDialog: async () => accept });
  const js = [ui, queueSource].join("\n").replace(/^(?:import |export \{).*$/gm, "").replace(/^export /gm, "");
  const api = vm.runInContext(js + "\n({logQueue, enqueuePendingLog, listPendingLogs, syncPendingLogs})", context);
  api.acceptClaim = () => { accept = true; };
  return api;
}

test("offline records stay with their account across expiry, same IDs, login and logout", async () => {
  const { logQueue, acceptClaim } = loadQueue(memoryDB());
  await logQueue.enqueue("capture", { text: "unowned" }, "cold");
  logQueue.setUserScope("A");
  await logQueue.enqueue("capture", { text: "first" }, "same-id");
  logQueue.setUserScope(null);
  assert.equal(await logQueue.count(), 0);
  logQueue.setUserScope("B");
  await logQueue.claimUnowned("other@example.com");
  assert.equal(await logQueue.count(), 0);
  await logQueue.enqueue("capture", { text: "second" }, "same-id");
  await logQueue.remove(["same-id"], "A");
  assert.equal((await logQueue.list())[0].payload.text, "second");
  await logQueue.clear();
  logQueue.setUserScope("A");
  assert.equal(await logQueue.count(), 1);
  assert.equal((await logQueue.list())[0].payload.text, "first");
  acceptClaim();
  await logQueue.claimUnowned("first@example.com");
  assert.equal(await logQueue.count(), 2);
  logQueue.setUserScope("B");
  assert.equal(await logQueue.count(), 0);
});

test("Health batches 26 texts, retains failed rows, and persists consent across retries", async () => {
  const { logQueue, enqueuePendingLog, listPendingLogs, syncPendingLogs } = loadQueue(memoryDB());
  logQueue.setUserScope("owner");
  await enqueuePendingLog({ client_id: "hold", image_data_url: "private", allow_raw_image: false });
  for (let i = 0; i < 26; i++) await enqueuePendingLog({ client_id: String(i), text: "text" });
  const sizes = [];
  const synced = await syncPendingLogs(await listPendingLogs(), null, async (items, owner) => {
    assert.equal(owner, "owner");
    sizes.push(items.length);
    assert(items.every((i) => !i.image_data_url));
    return { results: items.map(({ client_id }) => ({ client_id, ok: client_id !== "0" })) };
  });
  assert.deepEqual(sizes, [25, 1]);
  assert.equal(synced, 25);
  assert.equal(await logQueue.count(), 2);
  await assert.rejects(syncPendingLogs(await listPendingLogs(), async () => true, async () => {
    throw Error("lost response");
  }));
  assert.equal((await listPendingLogs()).find((i) => i.client_id === "hold").allow_raw_image, true);
  await syncPendingLogs(await listPendingLogs(), null, async (items) => ({
    results: items.map(({ client_id }) => ({ client_id, ok: true })),
  }));
  assert.equal(await logQueue.count(), 0);
});

test("Health push test distinguishes zero, partial, and full delivery", async () => {
  const js = readFileSync(new URL("app.js", health), "utf8");
  const start = js.indexOf("async function sendTestPushNotification()");
  for (const [sent, tone] of [[0, "danger"], [1, "warm"], [2, "ok"]]) {
    let status, toast;
    await vm.runInNewContext(js.slice(start, js.indexOf("\n}", start) + 2) + "\nsendTestPushNotification()", {
      $: () => ({}), setText: (_, text) => { status = text; }, showToast: (_, options) => { toast = options; },
      loadPushConfig: async () => {},
      apiJson: async () => ({ ok: sent > 0, sent, total: 2, results: [{ expired: sent === 0 }] }),
    });
    assert.equal(toast.tone, tone);
    assert(status.includes(`${sent} of 2`));
    if (!sent) assert.match(status, /Re-enable reminders/);
  }
});
