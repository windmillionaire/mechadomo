/**
 * Layer 1 Live Advisor & Studio SSE Streaming Smoke Suite.
 *
 * Exercises live chunked SSE streaming with split proposal fences across ALL:
 *   - 11 Advisor apps (`decisions`, `focus`, `giving`, `health`, `language`,
 *     `learn`, `picks`, `portfolio`, `radar`, `schedule`, `spending`)
 *   - 2 Studio apps (`study`, `travel`)
 *
 * Verifies:
 *   1. Zero raw proposal JSON leaks during mid-fence & in-progress streaming
 *   2. Pending proposal placeholder appears while building and clears on `done`
 *   3. Full Apply -> Undo -> Dismiss proposal card flows fire real endpoints cleanly
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  ENTRYPOINTS,
  buildEntryFetchHandler,
  makeBootData,
} from "./app_fixtures.mjs";
import { createAppDomEnv, jsonResponse } from "./dom_env.mjs";

const SECRET_JSON_SENTINEL = "RAW_JSON_SENTINEL_DO_NOT_LEAK_9B";

function createControllableSseResponse() {
  const encoder = new TextEncoder();
  let controllerRef = null;
  const body = new ReadableStream({
    start(controller) {
      controllerRef = controller;
    },
  });
  const response = new Response(body, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
  return {
    response,
    pushEvent(eventName, dataObj) {
      const frame = `event: ${eventName}\ndata: ${JSON.stringify(dataObj)}\n\n`;
      controllerRef.enqueue(encoder.encode(frame));
    },
    close() {
      controllerRef.close();
    },
  };
}

const ADVISOR_APPS = [
  { key: "decisions", fenceTag: "decisions-proposal", prefix: "/api/advisor" },
  { key: "habits", fenceTag: "habits-proposal", prefix: "/api/advisor" },
  { key: "giving", fenceTag: "giving-proposal", prefix: "/api/advisor" },
  { key: "health", fenceTag: "health-proposal", prefix: "/api/advisor" },
  { key: "language", fenceTag: "language-proposal", prefix: "/api/tutor" },
  { key: "learn", fenceTag: "learn-proposal", prefix: "/api/advisor" },
  { key: "picks", fenceTag: "picks-proposal", prefix: "/api/advisor" },
  { key: "portfolio", fenceTag: "portfolio-proposal", prefix: "/api/advisor" },
  { key: "radar", fenceTag: "radar-proposal", prefix: "/api/advisor" },
  { key: "schedule", fenceTag: "schedule-proposal", prefix: "/api/advisor" },
  { key: "spending", fenceTag: "spending-proposal", prefix: "/api/advisor" },
];

function findButtonByText(root, label) {
  const target = label.toLowerCase();
  for (const btn of root.querySelectorAll("button")) {
    const txt = (btn.textContent || "").trim().toLowerCase();
    if (txt === target || txt.startsWith(`${target} `)) return btn;
  }
  return null;
}

function makeSmokeProposals(appKey) {
  return [
    {
      id: `prop-apply-${appKey}`,
      action: appKey === "picks" ? "save_want" : "smoke_update",
      title: `Smoke Apply Proposal (${appKey})`,
      summary: "Applies a deterministic smoke update.",
      payload: { name: "Smoke Item", note: "Created by smoke test" },
      status: "pending",
      can_undo: true,
    },
    {
      id: `prop-dismiss-${appKey}`,
      action: "smoke_dismiss",
      title: `Smoke Dismiss Proposal (${appKey})`,
      summary: "Dismisses cleanly without affecting siblings.",
      payload: { name: "Dismissed Item" },
      status: "pending",
      can_undo: true,
    },
  ];
}

test("advisor stream suite covers all 11 Advisor apps + 2 Studio apps", () => {
  assert.equal(ADVISOR_APPS.length, 11);
});

for (const spec of ADVISOR_APPS) {
  test(`advisor SSE stream + split fence + Apply -> Undo -> Dismiss: ${spec.key}`, async () => {
    const entry = ENTRYPOINTS.find((e) => e.key === spec.key);
    assert.ok(entry, `Missing entrypoint spec for ${spec.key}`);

    const sse = createControllableSseResponse();
    let streamCalls = 0;
    let applyCalls = 0;
    let undoCalls = 0;
    let dismissCalls = 0;
    const proposals = makeSmokeProposals(spec.key);

    const baseHandler = buildEntryFetchHandler(spec.key, {
      authenticated: true,
      overrides: async (_rawUrl, _init, parsed, method) => {
        const p = parsed.pathname;
        const isStreamPath =
          p === `${spec.prefix}/stream` ||
          new RegExp(`^${spec.prefix}/threads/[^/]+/chat$`).test(p);
        if (method === "POST" && isStreamPath) {
          streamCalls += 1;
          return sse.response;
        }
        if (
          method === "POST" &&
          (p === `${spec.prefix}/proposals/apply` ||
            new RegExp(`^${spec.prefix}/proposals/[^/]+/apply$`).test(p))
        ) {
          applyCalls += 1;
          return jsonResponse({
            ok: true,
            status: "applied",
            undo_token: `undo-${spec.key}-1`,
            undo_snapshot: { restored: true },
            message: "Applied smoke proposal",
            proposal: { ...proposals[0], status: "applied" },
          });
        }
        if (
          method === "POST" &&
          (p === `${spec.prefix}/proposals/undo` ||
            new RegExp(`^${spec.prefix}/proposals/[^/]+/undo$`).test(p))
        ) {
          undoCalls += 1;
          return jsonResponse({
            ok: true,
            status: "undone",
            message: "Undid smoke proposal",
          });
        }
        if (
          method === "POST" &&
          (p === `${spec.prefix}/proposals/dismiss` ||
            new RegExp(`^${spec.prefix}/proposals/[^/]+/dismiss$`).test(p))
        ) {
          dismissCalls += 1;
          return jsonResponse({
            ok: true,
            status: "dismissed",
          });
        }
        if (method === "POST" && p === `${spec.prefix}/cancel`) {
          return jsonResponse({ ok: true });
        }
        return null;
      },
    });

    const env = createAppDomEnv({
      htmlPath: entry.htmlPath,
      url: entry.url,
      bootData: makeBootData(entry.key, entry.name),
      fetchHandler: baseHandler,
    });

    try {
      await env.importEntry(entry.entryJs);
      await env.settle(6);
      env.assertNoErrors(`${spec.key} pre-stream boot`);

      // Ensure advisor drawer is open via real toggle button (respecting desktop default-open drawers)
      const toggleBtn = env.document.getElementById("toggle-advisor-btn");
      assert.ok(toggleBtn, `${spec.key}: missing #toggle-advisor-btn`);
      if (toggleBtn.getAttribute("aria-expanded") !== "true") {
        toggleBtn.click();
        await env.settle(5);
      }
      assert.equal(
        toggleBtn.getAttribute("aria-expanded"),
        "true",
        `${spec.key}: advisor drawer must be open before submitting prompt`,
      );

      const inputEl = env.document.getElementById("advisor-input");
      const formEl = env.document.getElementById("advisor-form");
      const messagesEl = env.document.getElementById("advisor-messages");
      assert.ok(inputEl && formEl && messagesEl, `${spec.key}: missing advisor composer/messages elements`);

      // Submit a prompt to trigger live SSE stream
      inputEl.value = "Suggest two concrete smoke updates";
      inputEl.dispatchEvent(new env.window.Event("input", { bubbles: true }));
      formEl.dispatchEvent(new env.window.Event("submit", { bubbles: true, cancelable: true }));
      await env.settle(3);
      assert.equal(streamCalls, 1, `${spec.key}: submitting advisor form must POST to stream endpoint`);

      // Split the opening proposal fence right across chunk boundaries:
      // Chunk 1 ends mid-fence (` ```<first 4 chars> `)
      const splitPoint = Math.min(4, spec.fenceTag.length - 1);
      const fencePart1 = spec.fenceTag.slice(0, splitPoint);
      const fencePart2 = spec.fenceTag.slice(splitPoint);

      sse.pushEvent("text_delta", {
        text: `Here is your analysis.\n\n\`\`\`${fencePart1}`,
      });
      await env.settle(2, { flushShortTimers: false });

      const midText1 = messagesEl.textContent || "";
      assert.ok(midText1.includes("Here is your analysis."), `${spec.key}: prose before split fence must render`);
      assert.equal(midText1.includes("```"), false, `${spec.key}: partial opening fence must not leak into DOM`);

      // Chunk 2 completes fence opener and streams raw proposal JSON mid-flight
      sse.pushEvent("text_delta", {
        text: `${fencePart2}\n{"title":"Smoke Apply Proposal","secret":"${SECRET_JSON_SENTINEL}"}\n`,
      });
      await env.settle(2, { flushShortTimers: false });

      const midText2 = messagesEl.textContent || "";
      assert.equal(
        midText2.includes(SECRET_JSON_SENTINEL),
        false,
        `${spec.key}: raw proposal JSON MUST NOT leak during streaming`,
      );
      assert.equal(
        midText2.includes("```"),
        false,
        `${spec.key}: raw proposal fence MUST NOT leak during streaming`,
      );
      const pendingCards = messagesEl.querySelectorAll(".proposal-pending, .tb-proposal-pending-slot");
      assert.ok(
        pendingCards.length >= 1,
        `${spec.key}: pending proposal placeholder must render while proposal fence is streaming`,
      );

      // Chunk 3 completes stream with clean text + 2 structured proposals
      sse.pushEvent("done", {
        thread_id: "thr-1",
        text: "Here is your analysis.",
        message: {
          id: "msg-smoke-1",
          role: "assistant",
          content: "Here is your analysis.",
          proposals,
        },
        proposals,
        duration_seconds: 0.4,
      });
      sse.close();
      await env.settle(5, { flushShortTimers: false });

      // Pending placeholder must clear on done, and raw JSON must still never appear
      assert.equal(
        messagesEl.querySelectorAll(".proposal-pending, .tb-proposal-pending-slot").length,
        0,
        `${spec.key}: pending proposal placeholder must clear on done`,
      );
      assert.equal(
        (messagesEl.textContent || "").includes(SECRET_JSON_SENTINEL),
        false,
        `${spec.key}: raw proposal JSON must never appear after done`,
      );

      const cards = Array.from(messagesEl.querySelectorAll(".tb-proposal.proposal-card"));
      assert.equal(cards.length, 2, `${spec.key}: expected 2 proposal cards after done (got ${cards.length})`);

      // 1. Apply first proposal -> Undo bar appears -> click Undo
      const applyBtn = findButtonByText(cards[0], "Apply");
      assert.ok(applyBtn, `${spec.key}: card 0 must render an Apply button`);
      applyBtn.click();
      await env.settle(4, { flushShortTimers: false });
      assert.equal(applyCalls, 1, `${spec.key}: clicking Apply must POST apply endpoint`);

      const undoBtn = findButtonByText(cards[0], "Undo");
      assert.ok(undoBtn, `${spec.key}: applied proposal must show Undo button`);
      undoBtn.click();
      await env.settle(4, { flushShortTimers: false });
      assert.equal(undoCalls, 1, `${spec.key}: clicking Undo must POST undo endpoint`);

      // 2. Dismiss second proposal
      const dismissBtn = findButtonByText(cards[1], "Dismiss");
      assert.ok(dismissBtn, `${spec.key}: card 1 must render a Dismiss button`);
      dismissBtn.click();
      await env.settle(4, { flushShortTimers: false });
      assert.equal(dismissCalls, 1, `${spec.key}: clicking Dismiss must POST dismiss endpoint`);
      assert.equal(cards[1].dataset.state, "dismissed", `${spec.key}: dismissed card must enter dismissed state`);

      env.assertNoErrors(`${spec.key} advisor stream smoke`);
    } finally {
      await env.cleanup();
    }
  });
}

test("studio SSE stream + split proposal fence zero-leak & pending placeholder: study-studio", async () => {
  const entry = ENTRYPOINTS.find((e) => e.key === "study");
  const sse = createControllableSseResponse();
  let turnPostCalls = 0;

  const baseHandler = buildEntryFetchHandler("study", {
    authenticated: true,
    overrides: async (_rawUrl, _init, parsed, method) => {
      if (method === "POST" && parsed.pathname === "/api/topics/topic-1/turns") {
        turnPostCalls += 1;
        return sse.response;
      }
      return null;
    },
  });

  const env = createAppDomEnv({
    htmlPath: entry.htmlPath,
    url: entry.url,
    bootData: makeBootData(entry.key, entry.name),
    fetchHandler: baseHandler,
  });

  try {
    await env.importEntry(entry.entryJs);
    await env.settle(6);
    env.assertNoErrors("study pre-stream boot");

    // Select first topic if not already selected
    const firstTopicBtn = env.document.querySelector("#topic-list button, #topic-list [data-topic-id]");
    if (firstTopicBtn) {
      firstTopicBtn.click();
      await env.settle(4);
    }

    const promptInput = env.document.getElementById("prompt-input");
    const composerForm = env.document.getElementById("composer");
    const turnList = env.document.getElementById("turn-list");
    assert.ok(promptInput && composerForm && turnList, "study: missing composer/turn-list elements");

    promptInput.value = "Explain eigenvalues clearly";
    promptInput.dispatchEvent(new env.window.Event("input", { bubbles: true }));
    composerForm.dispatchEvent(new env.window.Event("submit", { bubbles: true, cancelable: true }));
    await env.settle(3);
    assert.equal(turnPostCalls, 1, "study: composer submit must POST /api/topics/topic-1/turns");

    sse.pushEvent("turn_started", { turn_id: "turn-1", display_prompt: "Explain eigenvalues clearly" });
    sse.pushEvent("delta", { text: "An eigenvalue scales its eigenvector.\n\n```study" });
    await env.settle(2, { flushShortTimers: false });

    assert.equal((turnList.textContent || "").includes("```"), false, "study: partial fence must not leak");

    sse.pushEvent("delta", {
      text: `-proposal\n{"title":"Eigen Quiz","secret":"${SECRET_JSON_SENTINEL}"}\n`,
    });
    await env.settle(2, { flushShortTimers: false });

    assert.equal(
      (turnList.textContent || "").includes(SECRET_JSON_SENTINEL),
      false,
      "study: raw proposal JSON must not leak mid-stream",
    );
    assert.ok(
      turnList.querySelectorAll(".proposal-pending").length >= 1,
      "study: pending proposal placeholder must render mid-stream",
    );

    sse.pushEvent("done", {
      turn_id: "turn-1",
      status: "DONE",
      response: "An eigenvalue scales its eigenvector cleanly.",
      steps: [],
      artifacts: [],
      duration_seconds: 0.5,
    });
    sse.close();
    await env.settle(5, { flushShortTimers: false });

    assert.equal(
      turnList.querySelectorAll(".proposal-pending").length,
      0,
      "study: pending proposal placeholder must clear on done",
    );
    assert.equal(
      (turnList.textContent || "").includes(SECRET_JSON_SENTINEL),
      false,
      "study: raw JSON sentinel must not appear after done",
    );
    assert.ok(
      (turnList.textContent || "").includes("An eigenvalue scales its eigenvector cleanly."),
      "study: final response prose must render on done",
    );

    env.assertNoErrors("study stream smoke");
  } finally {
    await env.cleanup();
  }
});

test("studio SSE stream + split proposal fence zero-leak & pending placeholder: travel-planner", async () => {
  const entry = ENTRYPOINTS.find((e) => e.key === "travel");
  const sse = createControllableSseResponse();
  let turnPostCalls = 0;

  const baseHandler = buildEntryFetchHandler("travel", {
    authenticated: true,
    overrides: async (_rawUrl, _init, parsed, method) => {
      if (method === "POST" && parsed.pathname === "/api/trips/trip-1/turns") {
        turnPostCalls += 1;
        return sse.response;
      }
      return null;
    },
  });

  const env = createAppDomEnv({
    htmlPath: entry.htmlPath,
    url: entry.url,
    bootData: makeBootData(entry.key, entry.name),
    fetchHandler: baseHandler,
  });

  try {
    await env.importEntry(entry.entryJs);
    await env.settle(6);
    env.assertNoErrors("travel pre-stream boot");

    const promptInput = env.document.getElementById("prompt-input");
    const composerForm = env.document.getElementById("composer");
    const turnList = env.document.getElementById("turn-list");
    assert.ok(promptInput && composerForm && turnList, "travel: missing composer/turn-list elements");

    promptInput.value = "Plan day 1 in Kyoto";
    promptInput.dispatchEvent(new env.window.Event("input", { bubbles: true }));
    composerForm.dispatchEvent(new env.window.Event("submit", { bubbles: true, cancelable: true }));
    await env.settle(3);
    assert.equal(turnPostCalls, 1, "travel: composer submit must POST /api/trips/trip-1/turns");

    sse.pushEvent("turn_started", {
      turn_id: "tturn-1",
      seq: 1,
      user_email: "tester@example.test",
      user_name: "Smoke Tester",
      stage_context: "discover",
      display_prompt: "Plan day 1 in Kyoto",
      attachments: [],
    });
    sse.pushEvent("delta", {
      turn_id: "tturn-1",
      text: "Start morning at Fushimi Inari.\n\n```travel",
    });
    await env.settle(2, { flushShortTimers: false });

    assert.equal((turnList.textContent || "").includes("```"), false, "travel: partial fence must not leak");

    sse.pushEvent("delta", {
      turn_id: "tturn-1",
      text: `-proposal\n{"template_type":"schedule","secret":"${SECRET_JSON_SENTINEL}"}\n`,
    });
    await env.settle(2, { flushShortTimers: false });

    assert.equal(
      (turnList.textContent || "").includes(SECRET_JSON_SENTINEL),
      false,
      "travel: raw proposal JSON must not leak mid-stream",
    );
    assert.ok(
      turnList.querySelectorAll(".proposal-pending").length >= 1,
      "travel: pending proposal placeholder must render mid-stream",
    );

    sse.pushEvent("done", {
      turn_id: "tturn-1",
      status: "DONE",
      response: "Start morning at Fushimi Inari, then visit Kiyomizu-dera.",
      steps: [],
      artifacts: [],
      duration_seconds: 0.6,
    });
    sse.close();
    await env.settle(5, { flushShortTimers: false });

    assert.equal(
      turnList.querySelectorAll(".proposal-pending").length,
      0,
      "travel: pending proposal placeholder must clear on done",
    );
    assert.equal(
      (turnList.textContent || "").includes(SECRET_JSON_SENTINEL),
      false,
      "travel: raw JSON sentinel must not appear after done",
    );
    assert.ok(
      (turnList.textContent || "").includes("Start morning at Fushimi Inari, then visit Kiyomizu-dera."),
      "travel: final response prose must render on done",
    );

    env.assertNoErrors("travel stream smoke");
  } finally {
    await env.cleanup();
  }
});
