import { preserveViewportState, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  cancelRecording,
  evaluateAudioBlob,
  playPhraseAudio,
  renderFeedbackCard,
  toggleRecording,
} from "../audio.js";
import { $, formatDuration } from "../dom.js";
import { INTELLIGIBILITY_META, actions, state } from "../state.js";

// ── TAB 3: SPEAK (Accent & Pronunciation Lab) ────────────────────────────────

export async function loadSpeakData() {
  try {
    const data = await apiJson("/api/speak/drills");
    state.drills = data.drills || [];
    state.attempts = data.attempts || [];
    state.troubleSpots = data.trouble_spots || [];
    if (!state.activeDrill && state.drills.length && !state.freeSpeakMode) {
      state.activeDrill = state.drills[0];
    }
    renderSpeakTab();
  } catch (err) {
    showToast(err.message || "Could not load speaking drills.", { tone: "danger" });
  }
}

export function renderSpeakTab() {
  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("panel-speak");
  preserveViewportState(
    scroller,
    () => {
      const promptBox = $("speak-prompt-box");
      promptBox.replaceChildren();

      const freeWrap = $("speak-free-inputs");
      const modelNormal = $("speak-model-normal-btn");
      const modelSlow = $("speak-model-slow-btn");

      if (state.freeSpeakMode || !state.activeDrill) {
        $("speak-stage-title").textContent = "Free Speak Check";
        freeWrap.hidden = false;
        const p = document.createElement("p");
        p.className = "small-copy";
        p.style.margin = "0";
        p.textContent =
          "Say anything naturally in your target language (e.g., describe your day or practice a café order). Neon will tell you what a local heard and how to sharpen clarity.";
        promptBox.append(p);
        modelNormal.hidden = true;
        modelSlow.hidden = true;
      } else {
        const d = state.activeDrill;
        $("speak-stage-title").textContent = d.title;
        freeWrap.hidden = true;
        const p = document.createElement("div");
        p.textContent = d.prompt;
        promptBox.append(p);
        if (d.target_phrase) {
          const ref = document.createElement("div");
          ref.className = "muted small-copy";
          ref.textContent = `Reference: “${d.target_phrase}”`;
          promptBox.append(ref);
          modelNormal.hidden = false;
          modelSlow.hidden = false;
        } else {
          modelNormal.hidden = true;
          modelSlow.hidden = true;
        }
      }

      const dList = $("drills-list");
      dList.replaceChildren();
      for (const d of state.drills) {
        const item = document.createElement("div");
        item.className = `list-item-card interactive${!state.freeSpeakMode && state.activeDrill?.id === d.id ? " active" : ""}`;
        item.dataset.focusKey = `drill:${d.id}`;
        const top = document.createElement("div");
        top.className = "row-between";
        const t = document.createElement("strong");
        t.textContent = d.title;
        const b = document.createElement("span");
        b.className = "badge";
        b.textContent = d.difficulty || "A2";
        top.append(t, b);
        const sub = document.createElement("div");
        sub.className = "muted small-copy";
        sub.textContent = d.prompt.slice(0, 120) + (d.prompt.length > 120 ? "..." : "");
        item.append(top, sub);
        if (d.last_intelligibility) {
          const m = INTELLIGIBILITY_META[d.last_intelligibility];
          if (m) {
            const pill = document.createElement("span");
            pill.className = `pill ${m.cls}`;
            pill.style.alignSelf = "flex-start";
            pill.textContent = `Last: ${m.label} (${d.completed_count}×)`;
            item.append(pill);
          }
        }
        item.addEventListener("click", () => {
          cancelRecording();
          state.speakEvalSeq += 1;
          state.freeSpeakMode = false;
          state.activeDrill = d;
          $("speak-result-host").hidden = true;
          renderSpeakTab();
        });
        dList.append(item);
      }

      const tList = $("trouble-spots-list");
      tList.replaceChildren();
      if (!state.troubleSpots.length) {
        const p = document.createElement("p");
        p.className = "muted small-copy";
        p.textContent =
          "No recurring trouble spots logged yet — record a few speaking checks and Neon will track your exact sound patterns here.";
        tList.append(p);
      } else {
        for (const ts of state.troubleSpots) {
          const item = document.createElement("div");
          item.className = "list-item-card";
          if (ts.resolved) item.style.opacity = "0.6";
          const top = document.createElement("div");
          top.className = "row-between";
          const lbl = document.createElement("strong");
          lbl.textContent = ts.label;
          const right = document.createElement("div");
          right.className = "row-inline";
          const cnt = document.createElement("span");
          cnt.className = "pill pill-warn";
          cnt.textContent = `${ts.hit_count}×`;
          const tog = document.createElement("button");
          tog.type = "button";
          tog.className = "btn btn-sm btn-ghost";
          tog.dataset.focusKey = `trouble:${ts.id}`;
          const tSpan = document.createElement("span");
          tSpan.textContent = ts.resolved ? "Reopen" : "Resolved";
          tog.append(tSpan);
          tog.addEventListener("click", async () => {
            await apiJson(`/api/trouble-spots/${encodeURIComponent(ts.id)}`, {
              method: "PATCH",
              body: JSON.stringify({ resolved: !ts.resolved }),
            });
            await loadSpeakData();
          });
          right.append(cnt, tog);
          top.append(lbl, right);
          item.append(top);
          if (ts.last_tip) {
            const tip = document.createElement("div");
            tip.className = "muted small-copy";
            tip.textContent = ts.last_tip;
            item.append(tip);
          }
          tList.append(item);
        }
      }

      const aList = $("recent-attempts-list");
      aList.replaceChildren();
      if (!state.attempts.length) {
        const p = document.createElement("p");
        p.className = "muted small-copy";
        p.textContent = "Your recent voice evaluations will appear here.";
        aList.append(p);
      } else {
        for (const att of state.attempts.slice(0, 6)) {
          const item = document.createElement("div");
          item.className = "list-item-card";
          const meta = INTELLIGIBILITY_META[att.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;
          const top = document.createElement("div");
          top.className = "row-between";
          const pill = document.createElement("span");
          pill.className = `pill ${meta.cls}`;
          pill.textContent = meta.label;
          const dt = document.createElement("span");
          dt.className = "muted tiny";
          dt.textContent = String(att.created_at || "").slice(0, 10);
          top.append(pill, dt);
          const heard = document.createElement("div");
          heard.className = "small-copy";
          heard.textContent = att.blind_heard ? `Heard: “${att.blind_heard}”` : att.headline;
          item.append(top, heard);
          aList.append(item);
        }
      }
    },
    { focusContainer: panel },
  );
}

export function wireSpeakEvents() {
  $("speak-free-btn").addEventListener("click", () => {
    cancelRecording();
    state.speakEvalSeq += 1;
    state.freeSpeakMode = !state.freeSpeakMode;
    const span = $("speak-free-btn").querySelector("span");
    if (span) span.textContent = state.freeSpeakMode ? "Back to Drills" : "Free Speak";
    $("speak-result-host").hidden = true;
    renderSpeakTab();
  });

  $("speak-model-normal-btn").addEventListener("click", () => {
    if (!state.activeDrill?.target_phrase) return;
    playPhraseAudio(
      state.activeDrill.target_phrase,
      state.profile?.spoken_dialect || "es-MX",
      "normal",
      $("speak-model-normal-btn"),
    );
  });

  $("speak-model-slow-btn").addEventListener("click", () => {
    if (!state.activeDrill?.target_phrase) return;
    playPhraseAudio(
      state.activeDrill.target_phrase,
      state.profile?.spoken_dialect || "es-MX",
      "slow",
      $("speak-model-slow-btn"),
    );
  });

  $("speak-record-btn").addEventListener("click", () => {
    const btn = $("speak-record-btn");
    const lbl = $("speak-record-label");
    const timer = $("speak-timer");
    const isFree = state.freeSpeakMode || !state.activeDrill;
    const targetDrillId = isFree ? "" : state.activeDrill.id;
    toggleRecording({
      key: `speak:${targetDrillId || "free"}`,
      onStart: () => {
        state.speakEvalSeq += 1;
        $("speak-result-host").hidden = true;
        $("speak-result-host").replaceChildren();
        btn.classList.add("recording");
        lbl.textContent = "Stop & Evaluate";
        timer.textContent = "0:00";
      },
      onTick: (sec) => {
        timer.textContent = formatDuration(sec);
      },
      onCancel: () => {
        btn.classList.remove("recording");
        btn.disabled = false;
        lbl.textContent = "Tap to Record";
      },
      onError: (msg) => {
        btn.classList.remove("recording");
        lbl.textContent = "Tap to Record";
        showToast(msg, { tone: "danger" });
      },
      onStop: async ({ blob, mimeType, durationSec }) => {
        const mySeq = ++state.speakEvalSeq;
        btn.classList.remove("recording");
        btn.disabled = true;
        const evalStart = Date.now();
        lbl.textContent = state.user?.accent_mode === "fast" ? "Evaluating (Fast)..." : "Evaluating with Neon...";
        const evalTimer = window.setInterval(() => {
          const s = Math.max(1, Math.floor((Date.now() - evalStart) / 1000));
          lbl.textContent = `Evaluating (${s}s)...`;
        }, 500);
        try {
          const promptText = isFree ? "Free speaking practice" : state.activeDrill.prompt;
          const targetText = isFree ? $("free-target-input").value.trim() : state.activeDrill.target_phrase || "";
          const res = await evaluateAudioBlob({
            blob,
            mimeType,
            durationSec,
            promptText,
            targetText,
            drillId: targetDrillId,
          });
          if (mySeq !== state.speakEvalSeq) return;
          renderFeedbackCard($("speak-result-host"), res, {
            targetText,
            voiceDialect: state.profile?.spoken_dialect || "es-MX",
          });
          await loadSpeakData();
        } catch (err) {
          if (mySeq === state.speakEvalSeq) showToast(err.message, { tone: "danger" });
        } finally {
          window.clearInterval(evalTimer);
          btn.disabled = false;
          lbl.textContent = "Tap to Record";
        }
      },
    });
  });

  $("add-drill-btn").addEventListener("click", () => actions.openDrillDialog?.());

  $("drill-troubles-tutor-btn").addEventListener("click", () => {
    actions.openAdvisorWithPrompt?.(
      "Review my Accent Trouble Log and recent speaking evaluations, then propose a targeted minimal-pair speaking drill and 5 flashcards for my top recurring sound issues.",
    );
  });
}
