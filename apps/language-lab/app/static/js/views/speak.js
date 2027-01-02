import {
  createCardActions,
  createQueryEpoch,
  openRememberDialog,
  preserveViewportState,
  showToast,
  showUndoToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson, memoryApiFetch } from "../api.js";
import {
  cancelRecording,
  evaluateAudioBlob,
  playPhraseAudio,
  playRecordingUrl,
  renderFeedbackCard,
  stopActiveAudio,
  toggleRecording,
} from "../audio.js";
import { $, formatDuration } from "../dom.js";
import { INTELLIGIBILITY_META, actions, state } from "../state.js";

// ── TAB 3: SPEAK (Dual-Track Voice Comparison Booth & Connected Trouble Log) ─

const speakEpoch = createQueryEpoch();

function normalizeTag(tag) {
  return String(tag || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_");
}

function formatTagLabel(tag) {
  return String(tag || "")
    .trim()
    .replace(/_/g, " ");
}

function formatCategoryLabel(cat) {
  const clean = String(cat || "").trim().toLowerCase();
  if (clean === "minimal_pairs") return "Minimal Pairs";
  if (clean === "shadowing") return "Shadowing";
  if (clean === "scenario") return "Scenario";
  return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : "Scenario";
}

/**
 * Format the context label for a speaking attempt in Recent Evaluations.
 * @param {Record<string, any>} att
 * @param {{ drillTitleById?: Map<string, string> | null, videoTitleById?: Map<string, string> | null }} [lookups]
 * @returns {string}
 */
export function formatAttemptContextLabel(att, { drillTitleById = null, videoTitleById = null } = {}) {
  if (att?.drill_id) {
    return drillTitleById?.get(att.drill_id) || "Drill";
  }
  if (att?.video_id) {
    const title = String(att.video_title || videoTitleById?.get(att.video_id) || "").trim();
    return title ? `Shadow · ${title}` : "Video shadow";
  }
  if (att?.card_id) {
    return "Card check";
  }
  return "Free speak";
}

function getActiveSpeakProfileId() {
  return String(state.profile?.id || "").trim();
}

function getDrillAttemptsChronological(drillId) {
  if (!drillId) return [];
  return state.attempts
    .filter((a) => a.drill_id === drillId)
    .slice()
    .sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
}

export async function loadSpeakData({ profileId = "" } = {}) {
  const token = speakEpoch.next();
  const pid = profileId || getActiveSpeakProfileId();
  const qs = pid ? `?profile_id=${encodeURIComponent(pid)}` : "";
  try {
    const data = await apiJson(`/api/speak/drills${qs}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    if (pid && getActiveSpeakProfileId() && pid !== getActiveSpeakProfileId()) return;
    state.drills = data.drills || [];
    state.attempts = data.attempts || [];
    state.troubleSpots = data.trouble_spots || [];

    if (state.activeDrill) {
      const updated = state.drills.find((d) => d.id === state.activeDrill.id);
      state.activeDrill = updated || null;
    }
    if (!state.activeDrill && state.drills.length && !state.freeSpeakMode) {
      state.activeDrill = state.drills[0];
    }
    renderSpeakTab();
  } catch (err) {
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err.message || "Could not load speaking drills.", { tone: "danger" });
  }
}

function renderTrajectoryHeader() {
  const wrap = $("speak-trajectory-wrap");
  const badge = $("speak-trajectory-badge");
  const hearFirstBtn = $("speak-hear-first-btn");
  const expiredNote = $("speak-first-expired-note");
  if (!wrap || !badge || !hearFirstBtn || !expiredNote) return;

  if (state.freeSpeakMode || !state.activeDrill) {
    wrap.hidden = true;
    return;
  }

  const history = getDrillAttemptsChronological(state.activeDrill.id);
  if (history.length < 2) {
    wrap.hidden = true;
    return;
  }

  const first = history[0];
  const latest = history[history.length - 1];
  const firstMeta = INTELLIGIBILITY_META[first.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;
  const latestMeta = INTELLIGIBILITY_META[latest.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;

  badge.className = `pill ${latestMeta.cls}`;
  badge.textContent = `Take ${history.length} · ${firstMeta.label} → ${latestMeta.label}`;

  const firstHasAudio = Boolean(first.audio_available && first.audio_url);
  hearFirstBtn.hidden = !firstHasAudio;
  expiredNote.hidden = firstHasAudio;
  wrap.hidden = false;
}

export function scheduleDeleteDrill(drill) {
  const pid = getActiveSpeakProfileId();
  const prevDrills = state.drills.slice();
  state.drills = state.drills.filter((x) => x.id !== drill.id);
  if (state.activeDrill?.id === drill.id) {
    state.activeDrill = state.drills[0] || null;
    $("speak-result-host").hidden = true;
  }
  renderSpeakTab();

  const qs = pid ? `?profile_id=${encodeURIComponent(pid)}` : "";
  showUndoToast(`Deleted drill “${drill.title.slice(0, 36)}”`, {
    durationMs: 5000,
    tone: "accent",
    keepaliveUrl: `/api/speak/drills/${encodeURIComponent(drill.id)}${qs}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.drills = prevDrills;
      if (!state.activeDrill) state.activeDrill = drill;
      renderSpeakTab();
    },
  });
}

function hydrateAttemptDisclosureBody(bodyEl, att, takeNumber) {
  bodyEl.replaceChildren();
  const drill = att.drill_id ? state.drills.find((d) => d.id === att.drill_id) : null;
  const targetPhrase = att.target_text || drill?.target_phrase || att.natural_alt || "";
  const host = document.createElement("div");
  renderFeedbackCard(host, att, {
    targetText: targetPhrase,
    voiceDialect: state.profile?.spoken_dialect || "es-MX",
    takeLabel: takeNumber ? `Take ${takeNumber}` : "Saved Take",
    onAudioExpired: () => {
      att.audio_available = false;
      att.audio_expired = true;
      att.audio_url = "";
      renderTrajectoryHeader();
    },
  });
  bodyEl.append(host);
}

export function renderSpeakTab() {
  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("panel-speak");
  const hasProfile = Boolean(state.profile || (Array.isArray(state.profiles) && state.profiles.length > 0));
  const emptyCard = $("speak-empty-profile-card");
  const stageCard = $("speak-stage-card");
  const colsGrid = $("speak-columns-grid");
  if (emptyCard) emptyCard.hidden = hasProfile;
  if (stageCard) stageCard.hidden = !hasProfile;
  if (colsGrid) colsGrid.hidden = !hasProfile;
  if (!hasProfile) return;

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
          "Speak naturally in your target language for a blind transcript and clarity feedback.";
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

      renderTrajectoryHeader();

      // Active Trouble-Spot Filter Pill on Speaking Drills
      const activeTag = normalizeTag(state.speakSoundFilter);
      const filterBtn = $("speak-drill-filter-btn");
      const filterLbl = $("speak-drill-filter-label");
      if (activeTag) {
        filterLbl.textContent = `Sound: ${formatTagLabel(activeTag)}`;
        filterBtn.hidden = false;
      } else {
        filterBtn.hidden = true;
      }

      const filteredDrills = activeTag
        ? state.drills.filter((d) =>
            (Array.isArray(d.focus_sounds) ? d.focus_sounds : []).some(
              (s) => normalizeTag(s) === activeTag,
            ),
          )
        : state.drills;

      // Speaking Drills List
      const dList = $("drills-list");
      dList.replaceChildren();
      if (!filteredDrills.length) {
        const empty = document.createElement("div");
        empty.className = "list-item-card";
        const p = document.createElement("p");
        p.className = "muted small-copy";
        p.style.margin = "0";
        p.textContent = activeTag
          ? `No drills tagged for “${formatTagLabel(activeTag)}” yet.`
          : "No speaking drills yet. Add a custom drill or ask the AI Tutor.";
        empty.append(p);
        if (activeTag) {
          const row = document.createElement("div");
          row.className = "row-inline wrap";
          const clearBtn = document.createElement("button");
          clearBtn.type = "button";
          clearBtn.className = "btn btn-secondary btn-sm";
          const cSpan = document.createElement("span");
          cSpan.textContent = "Show all drills";
          clearBtn.append(cSpan);
          clearBtn.addEventListener("click", () => {
            state.speakSoundFilter = "";
            renderSpeakTab();
          });
          const askBtn = document.createElement("button");
          askBtn.type = "button";
          askBtn.className = "btn btn-ai btn-sm";
          const aSpan = document.createElement("span");
          aSpan.textContent = "Ask Tutor for a drill";
          askBtn.append(tbIcon("robot", "sm"), aSpan);
          askBtn.addEventListener("click", () => {
            actions.openAdvisorWithPrompt?.(
              `Propose a targeted speaking drill focusing on the “${formatTagLabel(activeTag)}” trouble spot for my active language profile.`,
            );
          });
          row.append(clearBtn, askBtn);
          empty.append(row);
        }
        dList.append(empty);
      } else {
        for (const d of filteredDrills) {
          const isSelected = !state.freeSpeakMode && state.activeDrill?.id === d.id;
          const item = document.createElement("div");
          item.className = `list-item-card interactive${isSelected ? " active" : ""}`;

          const row = document.createElement("div");
          row.className = "drill-card-row";

          const selectBtn = document.createElement("button");
          selectBtn.type = "button";
          selectBtn.className = "drill-select-btn";
          selectBtn.dataset.focusKey = `drill:${d.id}`;
          selectBtn.setAttribute("aria-pressed", String(isSelected));

          const top = document.createElement("div");
          top.className = "row-inline wrap";
          const t = document.createElement("strong");
          t.textContent = d.title;
          const diffBadge = document.createElement("span");
          diffBadge.className = "badge";
          diffBadge.textContent = d.difficulty || "A2";
          top.append(t, diffBadge);

          const sub = document.createElement("div");
          sub.className = "muted small-copy";
          sub.style.margin = "0";
          sub.textContent = d.prompt.slice(0, 120) + (d.prompt.length > 120 ? "..." : "");

          const badgesRow = document.createElement("div");
          badgesRow.className = "row-inline wrap";
          if (d.last_intelligibility) {
            const m = INTELLIGIBILITY_META[d.last_intelligibility];
            if (m) {
              const pill = document.createElement("span");
              pill.className = `pill ${m.cls}`;
              pill.textContent = `${m.label} (${d.completed_count}×)`;
              badgesRow.append(pill);
            }
          }
          const catBadge = document.createElement("span");
          catBadge.className = "badge";
          catBadge.textContent = formatCategoryLabel(d.category);
          badgesRow.append(catBadge);

          const sounds = Array.isArray(d.focus_sounds) ? d.focus_sounds : [];
          for (const sound of sounds) {
            const sBadge = document.createElement("span");
            const matchesFilter = activeTag && normalizeTag(sound) === activeTag;
            sBadge.className = matchesFilter ? "pill pill-warn" : "badge";
            sBadge.textContent = formatTagLabel(sound);
            badgesRow.append(sBadge);
          }

          selectBtn.append(top, sub, badgesRow);
          selectBtn.addEventListener("click", () => {
            cancelRecording();
            stopActiveAudio();
            state.speakEvalSeq += 1;
            state.freeSpeakMode = false;
            state.activeDrill = d;
            $("speak-result-host").hidden = true;
            renderSpeakTab();
          });

          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "btn-icon btn-icon-danger";
          delBtn.dataset.focusKey = `drill-del:${d.id}`;
          delBtn.setAttribute("aria-label", `Delete drill ${d.title}`);
          delBtn.append(tbIcon("trash", "sm"));
          delBtn.addEventListener("click", () => scheduleDeleteDrill(d));

          row.append(selectBtn, delBtn);
          item.append(row);
          dList.append(item);
        }
      }

      // Connected Accent Trouble Log
      const tList = $("trouble-spots-list");
      tList.replaceChildren();
      const troubleHint = $("speak-trouble-hint");
      if (troubleHint) troubleHint.hidden = !state.troubleSpots.length;

      if (!state.troubleSpots.length) {
        const p = document.createElement("p");
        p.className = "muted small-copy";
        p.textContent =
          "No recurring trouble spots yet. Complete speaking checks to track patterns here.";
        tList.append(p);
      } else {
        for (const ts of state.troubleSpots) {
          const tsTag = normalizeTag(ts.tag);
          const isPressed = Boolean(activeTag && activeTag === tsTag);
          const item = document.createElement("article");
          item.className = `trouble-card${isPressed ? " active" : ""}${ts.resolved ? " is-resolved" : ""}`;

          const filterToggle = document.createElement("button");
          filterToggle.type = "button";
          filterToggle.className = "trouble-select-btn";
          filterToggle.dataset.focusKey = `trouble-filter:${ts.id}`;
          filterToggle.setAttribute("aria-pressed", String(isPressed));

          const headRow = document.createElement("div");
          headRow.className = "trouble-card-head";

          const titleRow = document.createElement("div");
          titleRow.className = "row-inline wrap";
          const lbl = document.createElement("strong");
          lbl.textContent = ts.label;
          titleRow.append(lbl);
          if (ts.category) {
            const cBadge = document.createElement("span");
            cBadge.className = "badge";
            cBadge.textContent = ts.category;
            titleRow.append(cBadge);
          }

          const cnt = document.createElement("span");
          cnt.className = "pill pill-warn num trouble-hit-pill";
          cnt.textContent = `${ts.hit_count}×`;

          headRow.append(titleRow, cnt);
          filterToggle.append(headRow);

          if (ts.last_tip) {
            const tip = document.createElement("div");
            tip.className = "muted small-copy";
            tip.style.margin = "0";
            tip.textContent = ts.last_tip;
            filterToggle.append(tip);
          }
          if (ts.recent_example) {
            const ex = document.createElement("div");
            ex.className = "trouble-example";
            ex.textContent = `Recent: “${ts.recent_example}”`;
            filterToggle.append(ex);
          }
          if (ts.last_seen_at) {
            const seen = document.createElement("div");
            seen.className = "muted tiny num";
            seen.textContent = `Last seen ${String(ts.last_seen_at).slice(0, 10)}`;
            filterToggle.append(seen);
          }

          filterToggle.addEventListener("click", () => {
            state.speakSoundFilter = activeTag === tsTag ? "" : tsTag;
            renderSpeakTab();
          });

          /** @type {import("toolbox-ui").CardPrimaryAction[]} */
          const troublePrimary = [
            {
              label: "Remember",
              icon: "memory",
              hidden: !state.memoryEnabled,
              title: "Save trouble spot to Memory",
              ariaLabel: `Remember trouble spot ${ts.label}`,
              onClick: () => {
                const pid = getActiveSpeakProfileId();
                const dialect = state.profile?.spoken_dialect || "es-MX";
                const phrase = String(ts.recent_example || ts.label || "").slice(0, 240);
                const sourceUrl = `${window.location.origin}/#tab=speak&profile=${encodeURIComponent(pid)}&phrase=${encodeURIComponent(phrase)}&dialect=${encodeURIComponent(dialect)}`;
                openRememberDialog({
                  defaultDeck: state.profile?.name || "Language",
                  front: ts.label,
                  back: ts.last_tip || ts.recent_example || ts.label,
                  notes: ts.recent_example ? `Recent example: “${ts.recent_example}”` : "",
                  tags: ["trouble-spot", ts.category || "accent"],
                  ttsDialect: dialect,
                  sourceId: pid,
                  sourceRef: { profile_id: pid, trouble_tag: ts.tag || "", phrase, dialect },
                  sourceLabel: state.profile?.name || "Language Lab",
                  sourceUrl,
                  apiFetch: memoryApiFetch,
                  onSaved: () => actions.loadProfiles?.(),
                });
              },
            },
            {
              label: ts.resolved ? "Reopen" : "Resolved",
              icon: ts.resolved ? "undo" : "check",
              dataset: { focusKey: `trouble:${ts.id}` },
              onClick: async (_ev, btn) => {
                btn.disabled = true;
                try {
                  await apiJson(`/api/trouble-spots/${encodeURIComponent(ts.id)}`, {
                    method: "PATCH",
                    body: JSON.stringify({
                      resolved: !ts.resolved,
                      profile_id: getActiveSpeakProfileId(),
                    }),
                  });
                  await loadSpeakData();
                } catch (err) {
                  btn.disabled = false;
                  showToast(err.message || "Could not update trouble spot.", { tone: "danger" });
                }
              },
            },
          ];

          const actionsBar = createCardActions({
            ariaLabel: `Actions for ${ts.label}`,
            primary: troublePrimary,
          });

          item.append(filterToggle, actionsBar);
          tList.append(item);
        }
      }

      // Expandable Voice History (<details class="tb-disclosure"> with lazy replay mounting)
      const aList = $("recent-attempts-list");
      aList.replaceChildren();
      if (!state.attempts.length) {
        const p = document.createElement("p");
        p.className = "muted small-copy";
        p.textContent = "Your recent voice evaluations will appear here.";
        aList.append(p);
      } else {
        // Compute per-drill take numbers chronologically
        const takeNumByAttemptId = new Map();
        const byDrill = new Map();
        for (const att of state.attempts) {
          if (!att.drill_id) continue;
          if (!byDrill.has(att.drill_id)) byDrill.set(att.drill_id, []);
          byDrill.get(att.drill_id).push(att);
        }
        for (const list of byDrill.values()) {
          list
            .slice()
            .sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")))
            .forEach((att, idx) => takeNumByAttemptId.set(att.id, idx + 1));
        }

        const drillTitleById = new Map(state.drills.map((d) => [d.id, d.title]));
        const videoTitleById = new Map();
        for (const v of state.videos || []) {
          if (v?.id && v?.title) videoTitleById.set(v.id, v.title);
          if (v?.youtube_id && v?.title) videoTitleById.set(v.youtube_id, v.title);
        }

        for (const att of state.attempts.slice(0, 12)) {
          const det = document.createElement("details");
          det.className = "tb-disclosure attempt-disclosure";
          const meta = INTELLIGIBILITY_META[att.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;

          const sum = document.createElement("summary");
          const pill = document.createElement("span");
          pill.className = `pill ${meta.cls}`;
          pill.textContent = meta.label;

          const ctx = document.createElement("span");
          ctx.className = "truncate";
          const takeNum = takeNumByAttemptId.get(att.id);
          const ctxLabel = formatAttemptContextLabel(att, { drillTitleById, videoTitleById });
          ctx.textContent = takeNum ? `${ctxLabel} · Take ${takeNum}` : ctxLabel;

          const dt = document.createElement("span");
          dt.className = "muted tiny num attempt-summary-meta";
          const durStr = Number(att.duration_sec || 0) > 0 ? ` · ${Number(att.duration_sec).toFixed(1)}s` : "";
          const expStr = att.audio_expired ? " · audio expired" : "";
          dt.textContent = `${String(att.created_at || "").slice(0, 10)}${durStr}${expStr}`;

          sum.append(pill, ctx, dt);

          const body = document.createElement("div");
          body.className = "attempt-disclosure-body";
          det.append(sum, body);

          // Lazy-mount replay booth, blurry spans & fixes only when expanded
          det.addEventListener("toggle", () => {
            if (!det.open || det.dataset.hydrated === "true") return;
            det.dataset.hydrated = "true";
            hydrateAttemptDisclosureBody(body, att, takeNum);
          });

          aList.append(det);
        }
      }
    },
    { focusContainer: panel },
  );
}

export function openSpeakWithDeepLink({ phrase = "" } = {}) {
  cancelRecording();
  stopActiveAudio();
  state.speakEvalSeq += 1;
  state.freeSpeakMode = true;
  const freeBtnSpan = $("speak-free-btn")?.querySelector("span");
  if (freeBtnSpan) freeBtnSpan.textContent = "Back to Drills";
  const targetInput = $("free-target-input");
  if (targetInput && phrase) {
    targetInput.value = phrase;
  }
  $("speak-result-host").hidden = true;
  renderSpeakTab();
}

export function wireSpeakEvents() {
  $("speak-create-profile-btn")?.addEventListener("click", () => actions.openProfileDialog?.("new"));

  $("speak-free-btn").addEventListener("click", () => {
    cancelRecording();
    stopActiveAudio();
    state.speakEvalSeq += 1;
    state.freeSpeakMode = !state.freeSpeakMode;
    const span = $("speak-free-btn").querySelector("span");
    if (span) span.textContent = state.freeSpeakMode ? "Back to Drills" : "Free Speak";
    $("speak-result-host").hidden = true;
    renderSpeakTab();
  });

  $("speak-drill-filter-btn").addEventListener("click", () => {
    state.speakSoundFilter = "";
    renderSpeakTab();
  });

  $("speak-hear-first-btn").addEventListener("click", async () => {
    if (!state.activeDrill) return;
    const history = getDrillAttemptsChronological(state.activeDrill.id);
    const first = history[0];
    if (!first || !first.audio_available || !first.audio_url) {
      renderTrajectoryHeader();
      return;
    }
    await playRecordingUrl(first.audio_url, {
      btn: $("speak-hear-first-btn"),
      onExpired: () => {
        first.audio_available = false;
        first.audio_expired = true;
        first.audio_url = "";
        renderTrajectoryHeader();
        showToast("1st take recording expired after 30 days.", { tone: "warm" });
      },
    });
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
    const targetProfileId = getActiveSpeakProfileId();
    const resetTimer = () => {
      if (!timer) return;
      timer.classList.remove("is-recording");
      timer.textContent = "0:00";
      timer.hidden = true;
    };
    toggleRecording({
      key: `speak:${targetDrillId || "free"}`,
      onStart: () => {
        state.speakEvalSeq += 1;
        $("speak-result-host").hidden = true;
        $("speak-result-host").replaceChildren();
        btn.classList.add("recording");
        lbl.textContent = "Stop";
        if (timer) {
          timer.textContent = "0:00";
          timer.classList.add("is-recording");
          timer.hidden = false;
        }
      },
      onTick: (sec) => {
        if (timer) timer.textContent = formatDuration(sec);
      },
      onCancel: () => {
        btn.classList.remove("recording");
        btn.disabled = false;
        lbl.textContent = "Record";
        resetTimer();
      },
      onError: (msg) => {
        btn.classList.remove("recording");
        lbl.textContent = "Record";
        resetTimer();
        showToast(msg, { tone: "danger" });
      },
      onStop: async ({ blob, mimeType, durationSec }) => {
        const mySeq = ++state.speakEvalSeq;
        btn.classList.remove("recording");
        btn.disabled = true;
        if (timer) {
          timer.classList.remove("is-recording");
          timer.textContent = formatDuration(Math.round(durationSec));
        }
        const evalStart = Date.now();
        lbl.textContent = "Evaluating...";
        const evalTimer = window.setInterval(() => {
          const s = Math.max(1, Math.floor((Date.now() - evalStart) / 1000));
          lbl.textContent = `Evaluating (${s}s)`;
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
            profileId: targetProfileId,
          });
          if (mySeq !== state.speakEvalSeq) return;
          const nextTakeNum = targetDrillId
            ? getDrillAttemptsChronological(targetDrillId).length + 1
            : 0;
          renderFeedbackCard($("speak-result-host"), res, {
            targetText,
            voiceDialect: state.profile?.spoken_dialect || "es-MX",
            takeLabel: nextTakeNum ? `Take ${nextTakeNum}` : "My Take",
          });
          await loadSpeakData({ profileId: targetProfileId });
        } catch (err) {
          if (mySeq === state.speakEvalSeq) showToast(err.message, { tone: "danger" });
        } finally {
          window.clearInterval(evalTimer);
          btn.disabled = false;
          lbl.textContent = "Record";
          resetTimer();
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
