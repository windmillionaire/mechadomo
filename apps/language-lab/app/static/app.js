import {
  attachAutofillPane,
  checkServerAwake,
  closeDialog,
  confirmDialog,
  createOfflineQueue,
  disableAutofill,
  fetchBootstrap,
  flushPendingUndoCommits,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  openDialog,
  preserveViewportState,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  scrollIntoViewSafe,
  showToast,
  showUndoToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";

const $ = (id) => document.getElementById(id);
const PROPOSAL_FENCE = "language-proposal";

const reviewQueue = createOfflineQueue("language-lab-offline-v2", "pending_reviews");

const INTELLIGIBILITY_META = {
  clear_natural: { label: "Clear & Natural", cls: "pill-ok" },
  understood_with_accent: { label: "Understood (Accent)", cls: "pill-accent" },
  needs_effort: { label: "Needs Effort", cls: "pill-warn" },
  likely_misheard: { label: "Likely Misheard", cls: "pill-danger" },
};

const state = {
  config: { google_oauth_client_id: "", dev_bypass_enabled: false },
  user: null,
  profile: null,
  profiles: [],
  presets: [],
  suite: null,
  capabilities: {},
  activeTab: "review",
  // Review state
  reviewDeckFilter: "",
  reviewQueue: null,
  reviewIndex: 0,
  cardRevealed: false,
  cardShownAt: Date.now(),
  cardSpeakResult: null,
  cardEvalSeq: 0,
  // Watch state
  videos: [],
  suggestedQueries: [],
  videoStatusFilter: "all",
  activeVideo: null,
  ytApiPromise: null,
  ytPlayer: null,
  loopTimer: null,
  activeLoopPhraseId: "",
  shadowEvalSeq: 0,
  // Speak state
  drills: [],
  attempts: [],
  troubleSpots: [],
  activeDrill: null,
  freeSpeakMode: false,
  speakEvalSeq: 0,
  // Decks state
  allCards: [],
  // Tutor state
  threads: [],
  activeThreadId: "",
  messages: [],
  tutorStreaming: false,
  tutorThreadsInFlight: null,
  // Audio playback & recording
  activeAudio: null,
  recorder: null,
  recorderKey: "",
  recorderCancel: null,
};

let _gsiCtrl = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;
let _chatComposer = null;
let _cardAutofillCtrl = null;
let _drillAutofillCtrl = null;
let _shortcutsCtrl = null;
let _extractedBatchCards = [];

// ── UI Helpers ───────────────────────────────────────────────────────────────

function setCountBadge(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = String(Boolean(loading));
  btn.setAttribute("aria-busy", String(Boolean(loading)));
  if (loading) btn.setAttribute("aria-disabled", "true");
  else btn.removeAttribute("aria-disabled");
}

function setSelectValueWithFallback(selectEl, value) {
  const val = String(value || "").trim();
  if (!val) return;
  const hasOpt = Array.from(selectEl.options).some((o) => o.value === val);
  if (!hasOpt) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    selectEl.append(opt);
  }
  selectEl.value = val;
}

// ── Timezone & Plain-Date Helpers ────────────────────────────────────────────

function detectClientTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

function syncTimezoneCookie() {
  const tz = detectClientTimezone();
  if (!tz) return "";
  try {
    const sec = window.location?.protocol === "https:" ? "; Secure" : "";
    document.cookie = `toolbox_tz=${encodeURIComponent(tz)}; Path=/; Max-Age=31536000; SameSite=Lax${sec}`;
  } catch {
    // ignore cookie restrictions
  }
  return tz;
}

function localPlainDateIso() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.Now?.plainDateISO) {
    try {
      return globalThis.Temporal.Now.plainDateISO().toString();
    } catch {
      // fall through
    }
  }
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

// ── API Helpers ──────────────────────────────────────────────────────────────

async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const tz = detectClientTimezone();
  if (tz && !headers.has("X-Timezone")) {
    headers.set("X-Timezone", tz);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(url, { credentials: "same-origin", ...options, headers });
  if (resp.status === 401 && !url.startsWith("/api/auth/")) {
    showAuthGate();
    throw new Error("Session expired. Please sign in again.");
  }
  return resp;
}

async function apiJson(url, options = {}) {
  const resp = await apiFetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.error || `Request failed (${resp.status})`);
  }
  return data;
}

// ── Auth Gate & Live-Reactive Dark-Mode Google Sign-In ───────────────────────

function ensureGoogleSignIn() {
  const clientId = state.config?.google_oauth_client_id;
  if (!clientId) return;
  if (!_gsiCtrl) {
    _gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId,
      onCredential: async (credential) => {
        $("auth-error").hidden = true;
        try {
          await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootAuthenticated();
        } catch (err) {
          $("auth-error").textContent = err.message || "Sign-in failed.";
          $("auth-error").hidden = false;
        }
      },
    });
  }
  let attempts = 0;
  const tryRender = () => {
    if ($("auth-view").hidden) return;
    if (_gsiCtrl.render() || attempts >= 30) return;
    attempts += 1;
    window.setTimeout(tryRender, 180);
  };
  tryRender();
}

function showAuthGate() {
  flushPendingUndoCommits({ keepalive: true });
  state.user = null;
  reviewQueue.setUserScope(state.user?.id);
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("auth-error").hidden = true;
  $("dev-login-wrap").hidden = !state.config?.dev_bypass_enabled;
  ensureGoogleSignIn();
}

async function signOut() {
  $("suite-menu")?.close?.();
  cancelRecording();
  flushPendingUndoCommits({ keepalive: true });
  stopActiveAudio();
  stopVideoLoop();
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore logout transport error
  }
  await purgeOnSignOut({ queue: reviewQueue, dataCachePrefix: "language-data-" });
  showAuthGate();
}

// ── Profile & Countdown Helpers ──────────────────────────────────────────────

function computeDaysUntil(isoDate) {
  const s = String(isoDate || "").trim().slice(0, 10);
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const todayIso = localPlainDateIso();
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal.PlainDate) {
    try {
      return globalThis.Temporal.PlainDate.from(todayIso).until(
        globalThis.Temporal.PlainDate.from(s),
        { largestUnit: "day" },
      ).days;
    } catch {
      // fall through
    }
  }
  const tm = todayIso.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!tm) return null;
  const startMs = Date.UTC(Number(tm[1]), Number(tm[2]) - 1, Number(tm[3]));
  const endMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Math.round((endMs - startMs) / 86400000);
}

function syncProfileChrome() {
  const p = state.profile;
  if (!p) return;
  $("profile-chip").textContent = `${(p.target_lang || "es").toUpperCase()} · ${p.cefr_level || "A2"}`;

  const days = computeDaysUntil(p.goal_date);
  const cdChip = $("countdown-chip");
  if (days !== null && days >= 0) {
    cdChip.textContent = `${p.goal_title || "Trip"} · ${days}d`;
    cdChip.hidden = false;
    $("kpi-goal-label").textContent = p.goal_title || "Goal";
    $("kpi-goal-value").textContent = `${days}d`;
  } else {
    cdChip.hidden = true;
    $("kpi-goal-label").textContent = "Level";
    $("kpi-goal-value").textContent = p.cefr_level || "A2";
  }

  const mode = state.user?.accent_mode === "fast" ? "fast" : "neon";
  document.querySelectorAll("#speak-mode-toggle button[data-accent-mode]").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.accentMode === mode));
  });

  $("profile-detail-name").textContent = p.name;
  const parts = [`Speak: ${p.spoken_dialect}`, `Listen: ${p.listening_dialect}`, `Level: ${p.cefr_level}`];
  if (p.secondary_lang) parts.push(`Survival: ${p.secondary_lang.toUpperCase()}`);
  $("profile-detail-dialects").textContent = parts.join(" · ");
  $("profile-detail-notes").textContent = p.notes || "No background notes yet.";

  const sel = $("profile-switcher");
  sel.replaceChildren();
  for (const prof of state.profiles) {
    const opt = document.createElement("option");
    opt.value = prof.id;
    opt.textContent = prof.name;
    opt.selected = prof.id === p.id;
    sel.append(opt);
  }

  $("open-usage-btn").hidden = state.user?.role !== "admin";
}

async function setAccentMode(targetMode) {
  const next = targetMode === "fast" ? "fast" : "neon";
  if ((state.user?.accent_mode === "fast" ? "fast" : "neon") === next) return;
  try {
    const res = await apiJson("/api/preferences", {
      method: "PATCH",
      body: JSON.stringify({ accent_mode: next }),
    });
    if (state.user) state.user.accent_mode = res.accent_mode;
    syncProfileChrome();
    if (state.activeTab === "review" && !state.recorder) {
      renderReviewTab();
    }
    showToast(
      res.accent_mode === "fast"
        ? "Switched to Fast Helium (~1s flashcard checks)."
        : "Switched to Two-Pass Gemini Neon (deep accent coaching).",
      { tone: "accent" },
    );
  } catch (err) {
    showToast(err.message || "Could not update accent mode.", { tone: "danger" });
  }
}

function toggleAccentMode() {
  const next = state.user?.accent_mode === "fast" ? "neon" : "fast";
  return setAccentMode(next);
}

// ── Audio Playback (Cached Native TTS) ───────────────────────────────────────

function stopActiveAudio() {
  if (state.activeAudio) {
    state.activeAudio.pause();
    state.activeAudio.src = "";
    state.activeAudio = null;
  }
}

async function playCardAudio(cardId, speed = "normal", btn = null) {
  stopActiveAudio();
  const labelSpan = btn?.querySelector("span") || btn;
  const orig = labelSpan ? labelSpan.textContent : "";
  if (btn) btn.disabled = true;
  if (labelSpan) labelSpan.textContent = "Loading...";
  try {
    const audio = new Audio(`/api/tts/card/${encodeURIComponent(cardId)}?speed=${encodeURIComponent(speed)}`);
    state.activeAudio = audio;
    await audio.play();
    audio.addEventListener("ended", () => {
      if (state.activeAudio === audio) state.activeAudio = null;
    });
  } catch (err) {
    showToast(`Could not play native audio: ${err.message || "check GEMINI_API_KEY"}`, { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
  }
}

async function playPhraseAudio(text, voiceDialect, speed = "normal", btn = null) {
  stopActiveAudio();
  const labelSpan = btn?.querySelector("span") || btn;
  const orig = labelSpan ? labelSpan.textContent : "";
  if (btn) btn.disabled = true;
  if (labelSpan) labelSpan.textContent = "Loading...";
  try {
    const resp = await apiFetch("/api/tts/phrase", {
      method: "POST",
      body: JSON.stringify({ text, voice_dialect: voiceDialect, speed }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `TTS error (${resp.status})`);
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    state.activeAudio = audio;
    audio.addEventListener("ended", () => {
      URL.revokeObjectURL(url);
      if (state.activeAudio === audio) state.activeAudio = null;
    });
    await audio.play();
  } catch (err) {
    showToast(err.message || "Could not synthesize audio.", { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
  }
}

// ── Cross-Platform Mobile Audio Recorder ─────────────────────────────────────

function pickRecorderMime() {
  if (typeof MediaRecorder === "undefined") return "";
  const candidates = [
    "audio/mp4",
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
  ];
  for (const m of candidates) {
    if (MediaRecorder.isTypeSupported?.(m)) return m;
  }
  return "";
}

function cancelRecording() {
  if (typeof state.recorderCancel === "function") {
    const fn = state.recorderCancel;
    state.recorderCancel = null;
    fn();
  }
}

async function toggleRecording({ key = "default", onStart, onTick, onStop, onCancel, onError }) {
  if (state.recorder) {
    if (state.recorderKey === key) {
      state.recorder.stop();
      return;
    }
    cancelRecording();
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    onError("Microphone recording requires HTTPS and a modern mobile/desktop browser.");
    return;
  }
  stopActiveAudio();
  stopVideoLoop();

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    onError(`Microphone access denied or unavailable (${err.name || err.message}).`);
    return;
  }

  const mimeType = pickRecorderMime();
  const chunks = [];
  const startedAt = Date.now();
  let discarded = false;
  let mr;
  try {
    mr = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
  } catch (err) {
    stream.getTracks().forEach((t) => t.stop());
    onError(`Could not start recorder: ${err.message}`);
    return;
  }

  const tickTimer = window.setInterval(() => {
    const sec = Math.floor((Date.now() - startedAt) / 1000);
    onTick?.(sec);
    if (sec >= 55) mr.stop();
  }, 250);

  mr.ondataavailable = (ev) => {
    if (ev.data && ev.data.size > 0) chunks.push(ev.data);
  };

  mr.onstop = () => {
    window.clearInterval(tickTimer);
    // CRITICAL for iOS Safari: release all tracks immediately so TTS playback isn't ducked
    stream.getTracks().forEach((t) => t.stop());
    if (state.recorder === mr) {
      state.recorder = null;
      state.recorderKey = "";
      state.recorderCancel = null;
    }
    if (discarded) {
      onCancel?.();
      return;
    }
    const durationSec = Math.max(0.4, (Date.now() - startedAt) / 1000);
    const actualMime = mr.mimeType || mimeType || "audio/webm";
    const blob = new Blob(chunks, { type: actualMime });
    onStop({ blob, mimeType: actualMime, durationSec });
  };

  state.recorder = mr;
  state.recorderKey = key;
  state.recorderCancel = () => {
    discarded = true;
    window.clearInterval(tickTimer);
    try {
      if (mr.state !== "inactive") mr.stop();
    } catch {
      stream.getTracks().forEach((t) => t.stop());
      onCancel?.();
    }
  };
  mr.start();
  onStart?.();
}

async function evaluateAudioBlob({
  blob,
  mimeType,
  durationSec,
  promptText = "",
  targetText = "",
  cardId = "",
  videoId = "",
  drillId = "",
}) {
  const fd = new FormData();
  const ext = mimeType.includes("mp4") ? "m4a" : "webm";
  fd.append("audio", blob, `speech.${ext}`);
  fd.append("prompt_text", promptText);
  fd.append("target_text", targetText);
  fd.append("card_id", cardId);
  fd.append("video_id", videoId);
  fd.append("drill_id", drillId);
  fd.append("duration_sec", String(durationSec.toFixed(2)));
  fd.append("mode", state.user?.accent_mode || "neon");
  return apiJson("/api/speak/evaluate", { method: "POST", body: fd });
}

function renderFeedbackCard(container, result, { targetText = "", voiceDialect = "" } = {}) {
  container.replaceChildren();
  container.hidden = false;
  const attempt = result.attempt || result;
  const meta = INTELLIGIBILITY_META[attempt.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;

  const card = document.createElement("div");
  card.className = "feedback-card";

  const head = document.createElement("div");
  head.className = "row-between";
  const badge = document.createElement("span");
  badge.className = `pill ${meta.cls}`;
  badge.textContent = meta.label;
  const modelMeta = document.createElement("span");
  modelMeta.className = "muted tiny";
  modelMeta.textContent = `${attempt.eval_mode === "fast" ? "Fast Helium" : "Neon 2-Pass"} · ${attempt.model_used || ""}`;
  head.append(badge, modelMeta);
  card.append(head);

  if (attempt.headline) {
    const hl = document.createElement("strong");
    hl.textContent = attempt.headline;
    card.append(hl);
  }

  if (attempt.blind_heard) {
    const box = document.createElement("div");
    box.className = "blind-heard-box";
    const lbl = document.createElement("div");
    lbl.className = "muted tiny";
    lbl.textContent = "Blind native-ear hearing (before seeing your script):";
    const txt = document.createElement("div");
    txt.textContent = `“${attempt.blind_heard}”`;
    box.append(lbl, txt);
    card.append(box);
  }

  const fixes = Array.isArray(attempt.fixes) ? attempt.fixes : [];
  if (fixes.length) {
    const list = document.createElement("div");
    list.className = "fixes-list";
    for (const f of fixes) {
      const item = document.createElement("div");
      item.className = "fix-item";
      const s = document.createElement("strong");
      s.textContent = f.sound || "Pronunciation tip";
      const d = document.createElement("div");
      d.textContent = [f.what_happened, f.how_to_fix].filter(Boolean).join(" — ");
      item.append(s, d);
      list.append(item);
    }
    card.append(list);
  }

  if (attempt.natural_alt) {
    const nat = document.createElement("div");
    nat.className = "natural-alt-box";
    const lbl = document.createElement("strong");
    lbl.textContent = "Local phrasing: ";
    nat.append(lbl, document.createTextNode(attempt.natural_alt));
    card.append(nat);
  }

  const audioRow = document.createElement("div");
  audioRow.className = "feedback-audio-row";
  if (result.audio_url || attempt.audio_filename) {
    const audioEl = document.createElement("audio");
    audioEl.controls = true;
    audioEl.preload = "none";
    audioEl.src = result.audio_url || `/api/speak/recording/${encodeURIComponent(attempt.audio_filename)}`;
    audioRow.append(audioEl);
  }
  const refPhrase = targetText || attempt.target_text || attempt.natural_alt;
  if (refPhrase) {
    const dialect = voiceDialect || state.profile?.spoken_dialect || "es-MX";
    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "btn btn-secondary btn-sm";
    const pSpan = document.createElement("span");
    pSpan.textContent = "Native Model";
    playBtn.append(pSpan);
    playBtn.addEventListener("click", () => playPhraseAudio(refPhrase, dialect, "normal", playBtn));

    const slowBtn = document.createElement("button");
    slowBtn.type = "button";
    slowBtn.className = "btn btn-secondary btn-sm";
    const sSpan = document.createElement("span");
    sSpan.textContent = "Slow Audio";
    slowBtn.append(sSpan);
    slowBtn.addEventListener("click", () => playPhraseAudio(refPhrase, dialect, "slow", slowBtn));

    audioRow.append(playBtn, slowBtn);
  }
  if (audioRow.childElementCount) card.append(audioRow);

  container.append(card);
}

// ── TAB 1: REVIEW (FSRS Daily Queue) ─────────────────────────────────────────

async function loadReviewQueue() {
  cancelRecording();
  state.cardEvalSeq += 1;
  const qs = state.reviewDeckFilter ? `?deck=${encodeURIComponent(state.reviewDeckFilter)}` : "";
  try {
    const data = await apiJson(`/api/review/queue${qs}`);
    state.reviewQueue = data;
    state.reviewIndex = 0;
    state.cardRevealed = false;
    state.cardSpeakResult = null;
    state.cardShownAt = Date.now();
    renderReviewTab();
  } catch (err) {
    showToast(err.message || "Could not load review queue.", { tone: "danger" });
  }
}

function renderReviewTab() {
  const q = state.reviewQueue;
  if (!q) return;

  $("kpi-due").textContent = String(q.due_total || 0);
  $("kpi-reviewed").textContent = String(q.reviewed_today || 0);
  $("kpi-streak").textContent = `${q.streak_days || 0}d`;

  const dueBadge = $("tab-due-badge");
  const rem = Math.max(0, (q.cards?.length || 0) - state.reviewIndex);
  setCountBadge(dueBadge, rem);
  dueBadge.hidden = rem === 0;

  // Deck filter chips (D5-A 6px .tb-chip)
  const chips = $("review-deck-chips");
  chips.replaceChildren();
  const makeChip = (label, val, count) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tb-chip";
    b.setAttribute("aria-pressed", String(state.reviewDeckFilter === val));
    const span = document.createElement("span");
    span.textContent = label;
    b.append(span);
    if (count !== undefined) {
      const cnt = document.createElement("span");
      cnt.className = "tb-count";
      const inner = document.createElement("span");
      inner.textContent = String(count);
      cnt.append(inner);
      b.append(cnt);
    }
    b.addEventListener("click", () => {
      state.reviewDeckFilter = val;
      loadReviewQueue();
    });
    chips.append(b);
  };
  makeChip("All Decks", "", q.due_total);
  for (const d of q.decks || []) {
    makeChip(d.deck, d.deck, (d.due_review || 0) + (d.new_count || 0));
  }

  const host = $("review-card-host");
  const empty = $("review-empty");
  const cards = q.cards || [];
  if (state.reviewIndex >= cards.length) {
    host.replaceChildren();
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  const card = cards[state.reviewIndex];
  host.replaceChildren();

  const wrap = document.createElement("article");
  wrap.className = `flashcard-card${card.card_type === "sign" ? " is-sign" : ""}`;

  const top = document.createElement("div");
  top.className = "row-between";
  const leftBadges = document.createElement("div");
  leftBadges.className = "row-inline wrap";
  const typeBadge = document.createElement("span");
  typeBadge.className = card.card_type === "speak" ? "pill pill-accent" : "badge";
  typeBadge.textContent = card.card_type.charAt(0).toUpperCase() + card.card_type.slice(1);
  const deckBadge = document.createElement("span");
  deckBadge.className = "badge";
  deckBadge.textContent = card.deck;
  const voiceBadge = document.createElement("span");
  voiceBadge.className = "muted tiny";
  voiceBadge.textContent = `${card.voice_dialect || ""} · Card ${state.reviewIndex + 1} of ${cards.length}`;
  leftBadges.append(typeBadge, deckBadge, voiceBadge);
  top.append(leftBadges);
  wrap.append(top);

  const front = document.createElement("div");
  front.className = "flashcard-front";
  if (card.card_type === "sign") {
    const signBox = document.createElement("span");
    signBox.className = "sign-banner";
    signBox.textContent = card.front;
    front.append(signBox);
  } else {
    front.textContent = card.front;
  }
  wrap.append(front);

  const audioBar = document.createElement("div");
  audioBar.className = "flashcard-audio-bar";

  const playNormal = document.createElement("button");
  playNormal.type = "button";
  playNormal.className = "btn btn-secondary btn-sm";
  const pnSpan = document.createElement("span");
  pnSpan.textContent = "Listen";
  playNormal.append(pnSpan);
  playNormal.addEventListener("click", () => playCardAudio(card.id, "normal", playNormal));

  const playSlow = document.createElement("button");
  playSlow.type = "button";
  playSlow.className = "btn btn-secondary btn-sm";
  const psSpan = document.createElement("span");
  psSpan.textContent = "Slow";
  playSlow.append(psSpan);
  playSlow.addEventListener("click", () => playCardAudio(card.id, "slow", playSlow));

  const speakBtn = document.createElement("button");
  speakBtn.type = "button";
  speakBtn.className = "btn btn-secondary btn-sm record-btn";
  const dot = document.createElement("span");
  dot.className = "rec-dot";
  const spLabel = document.createElement("span");
  spLabel.textContent = "Check My Accent";
  speakBtn.append(dot, spLabel);

  const inlineFb = document.createElement("div");
  inlineFb.hidden = true;

  speakBtn.addEventListener("click", () => {
    const targetCardId = card.id;
    toggleRecording({
      key: `review:${targetCardId}`,
      onStart: () => {
        state.cardEvalSeq += 1;
        state.cardSpeakResult = null;
        inlineFb.hidden = true;
        inlineFb.replaceChildren();
        speakBtn.classList.add("recording");
        spLabel.textContent = "Stop & Grade (0s)";
      },
      onTick: (sec) => {
        spLabel.textContent = `Stop & Grade (${sec}s)`;
      },
      onCancel: () => {
        speakBtn.classList.remove("recording");
        speakBtn.disabled = false;
        spLabel.textContent = "Check My Accent";
      },
      onError: (msg) => {
        speakBtn.classList.remove("recording");
        spLabel.textContent = "Check My Accent";
        showToast(msg, { tone: "danger" });
      },
      onStop: async ({ blob, mimeType, durationSec }) => {
        const mySeq = ++state.cardEvalSeq;
        speakBtn.classList.remove("recording");
        speakBtn.disabled = true;
        const evalStart = Date.now();
        const modeLabel = state.user?.accent_mode === "fast" ? "Fast Helium" : "Neon";
        spLabel.textContent = `Grading (${modeLabel})...`;
        const gradeTimer = window.setInterval(() => {
          const s = Math.max(1, Math.floor((Date.now() - evalStart) / 1000));
          spLabel.textContent = `Grading (${s}s)...`;
        }, 500);
        try {
          const targetPhrase =
            card.card_type === "listen" || card.card_type === "sign" ? card.example || card.front : card.back;
          const res = await evaluateAudioBlob({
            blob,
            mimeType,
            durationSec,
            promptText: card.front,
            targetText: targetPhrase,
            cardId: targetCardId,
          });
          const activeCard = state.reviewQueue?.cards?.[state.reviewIndex];
          if (mySeq !== state.cardEvalSeq || activeCard?.id !== targetCardId) {
            return;
          }
          state.cardSpeakResult = res;
          renderFeedbackCard(inlineFb, res, {
            targetText: card.back,
            voiceDialect: card.voice_dialect,
          });
          revealCurrentCardAnswer({ suggestedGrade: res?.suggested_fsrs_grade || 0 });
        } catch (err) {
          if (mySeq === state.cardEvalSeq) showToast(err.message, { tone: "danger" });
        } finally {
          window.clearInterval(gradeTimer);
          speakBtn.disabled = false;
          spLabel.textContent = "Check My Accent";
        }
      },
    });
  });

  const modeChip = document.createElement("button");
  modeChip.type = "button";
  modeChip.className = "tb-chip";
  modeChip.setAttribute("aria-pressed", String(state.user?.accent_mode !== "fast"));
  modeChip.title = "Tap to toggle between Neon 2-Pass and Fast Helium (~1s)";
  const mcSpan = document.createElement("span");
  mcSpan.textContent = state.user?.accent_mode === "fast" ? "Fast Helium" : "Neon 2-Pass";
  modeChip.append(mcSpan);
  modeChip.addEventListener("click", toggleAccentMode);

  audioBar.append(playNormal, playSlow, speakBtn, modeChip);
  wrap.append(audioBar);

  if (state.cardSpeakResult && state.cardSpeakResult.attempt?.card_id === card.id) {
    renderFeedbackCard(inlineFb, state.cardSpeakResult, {
      targetText: card.back,
      voiceDialect: card.voice_dialect,
    });
  }
  wrap.append(inlineFb);

  const revBtn = document.createElement("button");
  revBtn.type = "button";
  revBtn.id = "reveal-card-btn";
  revBtn.className = "btn btn-primary full-width";
  revBtn.hidden = state.cardRevealed;
  const rSpan = document.createElement("span");
  rSpan.textContent = "Show Answer (Space)";
  revBtn.append(rSpan);
  revBtn.addEventListener("click", () => {
    revealCurrentCardAnswer();
  });
  wrap.append(revBtn);

  const ans = document.createElement("div");
  ans.className = "flashcard-answer tb-panel-swap";
  ans.hidden = !state.cardRevealed;

  const back = document.createElement("div");
  back.className = "flashcard-back-text";
  back.textContent = card.back;
  ans.append(back);

  if (card.example) {
    const ex = document.createElement("div");
    ex.className = "flashcard-example";
    ex.textContent = card.example;
    ans.append(ex);
  }
  if (card.notes) {
    const nt = document.createElement("div");
    nt.className = "flashcard-notes";
    nt.textContent = card.notes;
    ans.append(nt);
  }

  const previews = card.interval_previews || { 1: "10m", 2: "12h", 3: "1d", 4: "4d" };
  const suggested = state.cardSpeakResult?.suggested_fsrs_grade || 0;
  const grid = document.createElement("div");
  grid.className = "fsrs-grade-grid";
  const labels = [
    [1, "Again"],
    [2, "Hard"],
    [3, "Good"],
    [4, "Easy"],
  ];
  for (const [g, text] of labels) {
    const gb = document.createElement("button");
    gb.type = "button";
    gb.className = `grade-btn${suggested === g ? " suggested" : ""}`;
    gb.dataset.grade = String(g);
    const st = document.createElement("strong");
    st.textContent = text;
    const iv = document.createElement("span");
    iv.textContent = previews[String(g)] || "";
    gb.append(st, iv);
    gb.addEventListener("click", () => submitReviewGrade(card, g));
    grid.append(gb);
  }
  ans.append(grid);
  wrap.append(ans);

  host.append(wrap);
}

function revealCurrentCardAnswer({ suggestedGrade = null } = {}) {
  const host = $("review-card-host");
  const wrap = host?.querySelector(".flashcard-card");
  const revBtn = wrap?.querySelector("#reveal-card-btn");
  const ans = wrap?.querySelector(".flashcard-answer");
  if (!wrap || !ans) {
    state.cardRevealed = true;
    renderReviewTab();
    return;
  }

  const hadFocusOnReveal = revBtn && document.activeElement === revBtn;
  state.cardRevealed = true;

  if (suggestedGrade !== null) {
    const gradeVal = Number(suggestedGrade) || 0;
    for (const btn of ans.querySelectorAll(".grade-btn")) {
      btn.classList.toggle("suggested", Number(btn.dataset.grade) === gradeVal);
    }
  }

  if (ans.hidden) {
    swapPanel(
      wrap,
      () => {
        if (revBtn) revBtn.hidden = true;
        ans.hidden = false;
      },
      { revealSelector: ".flashcard-answer" },
    );
  } else if (revBtn) {
    revBtn.hidden = true;
  }

  if (hadFocusOnReveal) {
    const nextBtn = ans.querySelector(".grade-btn.suggested") || ans.querySelector('.grade-btn[data-grade="3"]');
    nextBtn?.focus?.({ preventScroll: true });
  }
}

async function submitReviewGrade(card, grade) {
  cancelRecording();
  state.cardEvalSeq += 1;
  const elapsedMs = Math.max(0, Date.now() - state.cardShownAt);
  const owner = state.user?.id || "";
  const clientReviewId = `rev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const payload = {
    card_id: card.id,
    grade,
    elapsed_ms: elapsedMs,
    speaking_attempt_id:
      state.cardSpeakResult?.attempt?.card_id === card.id ? state.cardSpeakResult?.attempt?.id || "" : "",
    client_review_id: clientReviewId,
    reviewed_at: new Date().toISOString(),
  };

  state.reviewIndex += 1;
  state.cardRevealed = false;
  state.cardSpeakResult = null;
  state.cardShownAt = Date.now();
  if (state.reviewQueue) {
    state.reviewQueue.reviewed_today = (state.reviewQueue.reviewed_today || 0) + 1;
  }
  renderReviewTab();

  try {
    await apiJson("/api/review/grade", {
      method: "POST",
      headers: { "X-Toolbox-Queue-Owner": owner },
      body: JSON.stringify(payload),
    });
  } catch {
    await reviewQueue.enqueue("review_grade", payload, clientReviewId, owner);
    await refreshOfflineBadge();
    showToast("Saved review offline — will sync automatically.", { tone: "warm" });
  }
}

async function refreshOfflineBadge() {
  const count = await reviewQueue.count();
  const pill = $("offline-pill");
  if (count > 0) {
    pill.textContent = `Offline Queue (${count})`;
    pill.hidden = false;
  } else {
    pill.hidden = true;
  }
}

async function syncPendingReviews() {
  const pending = await reviewQueue.list();
  if (!pending.length) return;
  const awake = await checkServerAwake();
  if (!awake) return;
  let acknowledged = 0;
  for (let start = 0; start < pending.length; start += 200) {
    const batch = pending.slice(start, start + 200);
    try {
      const result = await apiJson("/api/review/sync", {
        method: "POST",
        headers: { "X-Toolbox-Queue-Owner": batch[0].user_scope },
        body: JSON.stringify({ reviews: batch.map((item) => item.payload) }),
      });
      const saved = new Set([...(result.accepted_ids || []), ...(result.duplicate_ids || [])]);
      const ids = batch.filter((item) => saved.has(item.payload.client_review_id)).map((item) => item.client_id);
      await reviewQueue.remove(ids, batch[0].user_scope);
      acknowledged += ids.length;
    } catch {
      break;
    }
  }
  await refreshOfflineBadge();
  if (acknowledged < pending.length) {
    showToast(`${pending.length - acknowledged} offline review(s) are still queued.`, { tone: "warm" });
  } else {
    showToast(`Synced ${acknowledged} offline review(s).`, { tone: "ok" });
  }
}

// ── TAB 2: WATCH (Curated YouTube Immersion & A-B Loop Shadowing) ────────────

function formatDuration(sec) {
  const s = Math.max(0, Number(sec || 0));
  if (!s) return "";
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function loadYouTubeIframeApi() {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (state.ytApiPromise) return state.ytApiPromise;
  state.ytApiPromise = new Promise((resolve) => {
    const prev = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      prev?.();
      resolve(window.YT);
    };
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.async = true;
    document.head.append(tag);
  });
  return state.ytApiPromise;
}

function stopVideoLoop() {
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  state.activeLoopPhraseId = "";
  const bar = $("loop-status-bar");
  if (bar) bar.hidden = true;
  document.querySelectorAll(".phrase-item.looping").forEach((el) => el.classList.remove("looping"));
}

function startVideoLoop(phrase) {
  stopVideoLoop();
  if (!state.ytPlayer?.seekTo) {
    showToast("Video player is still loading — tap again in a second.", { tone: "warm" });
    return;
  }
  state.activeLoopPhraseId = phrase.id || phrase.phrase;
  const start = Math.max(0, Number(phrase.start_sec || 0));
  const end = Math.max(start + 2, Number(phrase.end_sec || start + 5));
  state.ytPlayer.seekTo(start, true);
  state.ytPlayer.playVideo();
  $("loop-status-text").textContent = `Looping ${phrase.timestamp || formatDuration(start)}–${formatDuration(end)}: “${phrase.phrase}”`;
  $("loop-status-bar").hidden = false;
  document.querySelectorAll(".phrase-item").forEach((el) => {
    el.classList.toggle("looping", el.dataset.phraseId === state.activeLoopPhraseId);
  });
  state.loopTimer = window.setInterval(() => {
    if (!state.ytPlayer?.getCurrentTime) return;
    const t = state.ytPlayer.getCurrentTime();
    if (t >= end || t < start - 1) {
      state.ytPlayer.seekTo(start, true);
    }
  }, 250);
}

async function mountVideoPlayer(youtubeId) {
  stopVideoLoop();
  const mount = $("yt-player-mount");
  mount.replaceChildren();
  const inner = document.createElement("div");
  inner.id = "yt-player-inner";
  mount.append(inner);
  try {
    const YT = await loadYouTubeIframeApi();
    state.ytPlayer = new YT.Player("yt-player-inner", {
      host: "https://www.youtube-nocookie.com",
      videoId: youtubeId,
      playerVars: { rel: 0, modestbranding: 1, playsinline: 1 },
    });
  } catch {
    const iframe = document.createElement("iframe");
    iframe.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(youtubeId)}?rel=0&playsinline=1`;
    iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
    iframe.allowFullscreen = true;
    mount.replaceChildren(iframe);
  }
}

async function loadVideos() {
  try {
    const data = await apiJson(`/api/videos?status=${encodeURIComponent(state.videoStatusFilter)}`);
    state.videos = data.videos || [];
    state.suggestedQueries = data.suggested_queries || [];
    const pill = $("yt-status-pill");
    if (data.youtube_search_configured) {
      pill.textContent = "YouTube Search Active";
      pill.title = "YOUTUBE_API_KEY configured — curated search & paste-URL ready";
      pill.className = "pill pill-ok";
    } else {
      pill.textContent = "Paste-URL Mode";
      pill.title = "Add optional YOUTUBE_API_KEY in .env to enable curated topic search";
      pill.className = "badge";
    }
    renderWatchTab();
  } catch (err) {
    showToast(err.message || "Could not load videos.", { tone: "danger" });
  }
}

function renderWatchTab() {
  const chips = $("video-curate-chips");
  chips.replaceChildren();
  for (const q of state.suggestedQueries) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = `Curate: ${q.topic}`;
    btn.append(span);
    btn.addEventListener("click", () => runCurateVideos(q.query, q.topic, btn));
    chips.append(btn);
  }

  $("video-count-meta").textContent = `${state.videos.length} video(s)`;
  const grid = $("video-grid");
  grid.replaceChildren();

  if (!state.videos.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.style.gridColumn = "1 / -1";
    const h = document.createElement("h3");
    h.textContent = "No videos in your immersion queue yet";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent =
      "Tap a curation chip above (with YOUTUBE_API_KEY) or paste any public YouTube URL to build your first study sheet.";
    empty.append(h, p);
    grid.append(empty);
    return;
  }

  for (const v of state.videos) {
    const card = document.createElement("article");
    card.className = "video-card";

    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "video-thumb-btn";
    thumbBtn.setAttribute("aria-label", `Open ${v.title}`);
    const img = document.createElement("img");
    img.src = v.thumbnail_url || `https://i.ytimg.com/vi/${v.youtube_id}/hqdefault.jpg`;
    img.alt = "";
    img.loading = "lazy";
    thumbBtn.append(img);
    if (v.duration_sec) {
      const dur = document.createElement("span");
      dur.className = "video-dur-tag";
      dur.textContent = formatDuration(v.duration_sec);
      thumbBtn.append(dur);
    }
    thumbBtn.addEventListener("click", () => openVideoTheater(v));

    const body = document.createElement("div");
    body.className = "video-card-body";
    const title = document.createElement("div");
    title.className = "video-card-title";
    title.textContent = v.title;

    const meta = document.createElement("div");
    meta.className = "muted tiny";
    meta.textContent = [v.channel, v.topic_tag].filter(Boolean).join(" · ");

    const badges = document.createElement("div");
    badges.className = "row-inline wrap";
    if (v.dialect_tag) {
      const b = document.createElement("span");
      b.className = "badge";
      b.textContent = v.dialect_tag;
      badges.append(b);
    }
    if (v.cefr_estimate) {
      const b = document.createElement("span");
      b.className = "pill pill-accent";
      b.textContent = v.cefr_estimate;
      badges.append(b);
    }
    if (v.breakdown?.key_phrases?.length) {
      const b = document.createElement("span");
      b.className = "pill pill-ok";
      b.textContent = `${v.breakdown.key_phrases.length} Phrases`;
      badges.append(b);
    }

    const actions = document.createElement("div");
    actions.className = "row-between";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-sm btn-primary";
    const oSpan = document.createElement("span");
    oSpan.textContent = v.breakdown?.key_phrases?.length ? "Study & Shadow" : "Open";
    openBtn.append(oSpan);
    openBtn.addEventListener("click", () => openVideoTheater(v));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-sm btn-danger-ghost";
    const dSpan = document.createElement("span");
    dSpan.textContent = "Remove";
    delBtn.append(dSpan);
    delBtn.addEventListener("click", () => scheduleDeleteVideo(v));
    actions.append(openBtn, delBtn);

    body.append(title, meta, badges, actions);
    card.append(thumbBtn, body);
    grid.append(card);
  }
}

function openVideoTheater(video) {
  cancelRecording();
  state.shadowEvalSeq += 1;
  state.activeVideo = video;
  const theater = $("video-theater");
  swapPanel(
    $("panel-watch"),
    () => {
      theater.hidden = false;
    },
    { revealSelector: "#video-theater" },
  );
  $("shadow-feedback-host").hidden = true;
  $("shadow-feedback-host").replaceChildren();
  renderTheaterHeaderAndSheet();
  mountVideoPlayer(video.youtube_id);
  scrollIntoViewSafe(theater, { block: "nearest" });
}

function renderTheaterHeaderAndSheet() {
  const v = state.activeVideo;
  if (!v) return;
  $("theater-title").textContent = v.title;
  $("theater-meta").textContent = [v.channel, v.duration_sec ? formatDuration(v.duration_sec) : "", v.topic_tag]
    .filter(Boolean)
    .join(" · ");
  const bd = v.breakdown || {};
  $("theater-dialect-badge").textContent = bd.dialect_tag || v.dialect_tag || "";
  $("theater-dialect-badge").hidden = !(bd.dialect_tag || v.dialect_tag);
  $("theater-cefr-badge").textContent = bd.cefr_estimate || v.cefr_estimate || "";
  $("theater-cefr-badge").hidden = !(bd.cefr_estimate || v.cefr_estimate);
  $("theater-pace-badge").textContent = bd.speech_pace ? `Pace: ${bd.speech_pace}` : "";
  $("theater-pace-badge").hidden = !bd.speech_pace;

  const watchedBtn = $("theater-watched-btn");
  if (v.status === "watched") {
    const span = document.createElement("span");
    span.textContent = "Watched";
    watchedBtn.replaceChildren(tbIcon("check", "sm"), span);
  } else {
    const span = document.createElement("span");
    span.textContent = "Mark Watched";
    watchedBtn.replaceChildren(span);
  }

  const sheet = $("theater-study-sheet");
  sheet.replaceChildren();

  if (!bd.key_phrases?.length) {
    const box = document.createElement("div");
    box.className = "list-item-card";
    const p = document.createElement("p");
    p.className = "muted small-copy";
    p.textContent =
      "Tap 'Break Down with Gemini' to listen natively to this video and extract timestamped key phrases, dialect notes, and shadowing loops.";
    box.append(p);
    sheet.append(box);
    return;
  }

  if (bd.summary) {
    const sum = document.createElement("p");
    sum.className = "small-copy";
    sum.style.marginTop = "0";
    sum.textContent = bd.summary;
    sheet.append(sum);
  }

  if (bd.dialect_notes?.length) {
    const ul = document.createElement("ul");
    ul.className = "small-copy muted";
    ul.style.paddingLeft = "1.1rem";
    for (const note of bd.dialect_notes) {
      const li = document.createElement("li");
      li.textContent = note;
      ul.append(li);
    }
    sheet.append(ul);
  }

  const list = document.createElement("div");
  list.className = "phrase-list";
  for (const kp of bd.key_phrases) {
    const row = document.createElement("div");
    row.className = "phrase-item";
    row.dataset.phraseId = kp.id || kp.phrase;

    const top = document.createElement("div");
    top.className = "row-between";
    const ph = document.createElement("strong");
    ph.textContent = kp.phrase;
    const ts = document.createElement("span");
    ts.className = "badge num";
    ts.textContent = kp.timestamp || formatDuration(kp.start_sec);
    top.append(ph, ts);

    const mean = document.createElement("div");
    mean.className = "small-copy";
    mean.textContent = kp.meaning;

    row.append(top, mean);
    if (kp.note) {
      const nt = document.createElement("div");
      nt.className = "muted tiny";
      nt.textContent = kp.note;
      row.append(nt);
    }

    const btns = document.createElement("div");
    btns.className = "row-inline wrap";

    const loopBtn = document.createElement("button");
    loopBtn.type = "button";
    loopBtn.className = "btn btn-secondary btn-sm";
    const lSpan = document.createElement("span");
    lSpan.textContent = "Loop Clip";
    loopBtn.append(tbIcon("retry", "sm"), lSpan);
    loopBtn.addEventListener("click", () => startVideoLoop(kp));

    const shadowBtn = document.createElement("button");
    shadowBtn.type = "button";
    shadowBtn.className = "btn btn-secondary btn-sm record-btn";
    const sDot = document.createElement("span");
    sDot.className = "rec-dot";
    const sLbl = document.createElement("span");
    sLbl.textContent = "Shadow";
    shadowBtn.append(sDot, sLbl);
    shadowBtn.addEventListener("click", () => {
      const targetVideoId = v.id;
      const phraseKey = `shadow:${targetVideoId}:${kp.id || kp.phrase}`;
      toggleRecording({
        key: phraseKey,
        onStart: () => {
          state.shadowEvalSeq += 1;
          $("shadow-feedback-host").hidden = true;
          $("shadow-feedback-host").replaceChildren();
          shadowBtn.classList.add("recording");
          sLbl.textContent = "Stop (0s)";
        },
        onTick: (sec) => {
          sLbl.textContent = `Stop (${sec}s)`;
        },
        onCancel: () => {
          shadowBtn.classList.remove("recording");
          shadowBtn.disabled = false;
          sLbl.textContent = "Shadow";
        },
        onError: (msg) => {
          shadowBtn.classList.remove("recording");
          sLbl.textContent = "Shadow";
          showToast(msg, { tone: "danger" });
        },
        onStop: async ({ blob, mimeType, durationSec }) => {
          const mySeq = ++state.shadowEvalSeq;
          shadowBtn.classList.remove("recording");
          shadowBtn.disabled = true;
          sLbl.textContent = "Grading...";
          try {
            const res = await evaluateAudioBlob({
              blob,
              mimeType,
              durationSec,
              promptText: `Shadow phrase from YouTube video (${v.title}): ${kp.meaning}`,
              targetText: kp.phrase,
              videoId: targetVideoId,
            });
            if (mySeq !== state.shadowEvalSeq || state.activeVideo?.id !== targetVideoId) return;
            renderFeedbackCard($("shadow-feedback-host"), res, {
              targetText: kp.phrase,
              voiceDialect: state.profile?.spoken_dialect || "es-MX",
            });
          } catch (err) {
            if (mySeq === state.shadowEvalSeq) showToast(err.message, { tone: "danger" });
          } finally {
            shadowBtn.disabled = false;
            sLbl.textContent = "Shadow";
          }
        },
      });
    });

    const mineBtn = document.createElement("button");
    mineBtn.type = "button";
    mineBtn.className = "btn btn-sm btn-primary";
    const mSpan = document.createElement("span");
    mSpan.textContent = "Mine Card";
    mineBtn.append(tbIcon("plus", "sm"), mSpan);
    mineBtn.addEventListener("click", async () => {
      mineBtn.disabled = true;
      try {
        await apiJson(`/api/videos/${encodeURIComponent(v.id)}/mine`, {
          method: "POST",
          body: JSON.stringify({
            phrase: kp.phrase,
            meaning: kp.meaning,
            note: kp.note || "",
            card_type: kp.card_type || "speak",
            deck: "YouTube Immersion",
            start_sec: kp.start_sec || 0,
            end_sec: kp.end_sec || 0,
          }),
        });
        const doneSpan = document.createElement("span");
        doneSpan.textContent = "Mined";
        mineBtn.replaceChildren(tbIcon("check", "sm"), doneSpan);
        showToast("Added phrase to YouTube Immersion deck.", { tone: "ok" });
        loadReviewQueue();
      } catch (err) {
        mineBtn.disabled = false;
        showToast(err.message, { tone: "danger" });
      }
    });

    btns.append(loopBtn, shadowBtn, mineBtn);
    row.append(btns);
    list.append(row);
  }
  sheet.append(list);

  if (bd.comprehension_checks?.length) {
    const det = document.createElement("details");
    det.style.marginTop = "0.75rem";
    const sum = document.createElement("summary");
    sum.style.cursor = "pointer";
    sum.style.fontWeight = "600";
    sum.textContent = `Quick Comprehension Check (${bd.comprehension_checks.length})`;
    det.append(sum);
    for (const chk of bd.comprehension_checks) {
      const box = document.createElement("div");
      box.className = "list-item-card";
      box.style.marginTop = "0.4rem";
      const q = document.createElement("strong");
      q.textContent = chk.question;
      const a = document.createElement("div");
      a.className = "muted small-copy";
      a.textContent = chk.answer;
      box.append(q, a);
      det.append(box);
    }
    sheet.append(det);
  }
}

async function runCurateVideos(query, topicTag, btn = null) {
  const isLoadable = btn?.classList?.contains("btn-loadable");
  const labelEl = !isLoadable ? btn?.querySelector("span") || btn : null;
  const orig = labelEl ? labelEl.textContent : "";
  if (isLoadable) setBtnLoading(btn, true);
  else if (btn) btn.disabled = true;
  if (labelEl) labelEl.textContent = "Curating...";
  try {
    const res = await apiJson("/api/videos/curate", {
      method: "POST",
      body: JSON.stringify({ query, topic_tag: topicTag, max_results: 8 }),
    });
    showToast(`Added ${res.added_count} curated video(s) to Watch.`, { tone: "ok" });
    await loadVideos();
  } catch (err) {
    showToast(err.message || "Could not curate videos.", { tone: "danger" });
  } finally {
    if (isLoadable) setBtnLoading(btn, false);
    else if (btn) btn.disabled = false;
    if (labelEl) labelEl.textContent = orig;
  }
}

function scheduleDeleteVideo(video) {
  state.videos = state.videos.filter((x) => x.id !== video.id);
  if (state.activeVideo?.id === video.id) {
    state.activeVideo = null;
    stopVideoLoop();
    $("video-theater").hidden = true;
  }
  renderWatchTab();
  showUndoToast(`Removed “${video.title}”`, {
    durationMs: 5000,
    tone: "danger",
    keepaliveUrl: `/api/videos/${encodeURIComponent(video.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.videos.unshift(video);
      renderWatchTab();
    },
  });
}

// ── TAB 3: SPEAK (Accent & Pronunciation Lab) ────────────────────────────────

async function loadSpeakData() {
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

function renderSpeakTab() {
  const scroller = document.querySelector(".workspace-main");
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

// ── TAB 4: DECKS & PROFILE ───────────────────────────────────────────────────

async function loadAllCards() {
  const params = new URLSearchParams();
  const s = $("cards-search-input").value.trim();
  const d = $("cards-deck-filter").value;
  const t = $("cards-type-filter").value;
  if (s) params.set("search", s);
  if (d) params.set("deck", d);
  if (t) params.set("card_type", t);
  try {
    const data = await apiJson(`/api/cards?${params.toString()}`);
    state.allCards = data.cards || [];
    renderCardsTable();
  } catch (err) {
    showToast(err.message || "Could not load flashcards.", { tone: "danger" });
  }
}

function renderCardsTable() {
  const scroller = document.querySelector(".workspace-main");
  const panel = $("panel-decks");
  const tableWrap = panel?.querySelector(".table-wrapper");
  const renderBody = () => {
    $("cards-total-count").textContent = String(state.allCards.length);

    const deckSel = $("cards-deck-filter");
    const curDeck = deckSel.value;
    const knownDecks = new Set((state.reviewQueue?.decks || []).map((x) => x.deck));
    for (const c of state.allCards) knownDecks.add(c.deck);
    deckSel.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All decks";
    deckSel.append(allOpt);
    for (const name of [...knownDecks].sort()) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      opt.selected = name === curDeck;
      deckSel.append(opt);
    }

    const tbody = $("cards-table-body");
    tbody.replaceChildren();
    if (!state.allCards.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "muted";
      td.textContent = "No flashcards match the current filter.";
      tr.append(td);
      tbody.append(tr);
      return;
    }

    for (const c of state.allCards) {
      const tr = document.createElement("tr");
      if (c.suspended) tr.style.opacity = "0.55";

      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = c.front;

      const tdBack = document.createElement("td");
      tdBack.dataset.label = "Target";
      tdBack.textContent = c.back;

      const tdDeck = document.createElement("td");
      tdDeck.dataset.label = "Deck";
      const dbadge = document.createElement("span");
      dbadge.className = "badge";
      dbadge.textContent = c.deck;
      tdDeck.append(dbadge);

      const tdType = document.createElement("td");
      tdType.dataset.label = "Type";
      tdType.textContent = c.card_type;

      const tdFsrs = document.createElement("td");
      tdFsrs.dataset.label = "FSRS";
      tdFsrs.className = "num muted";
      tdFsrs.textContent = c.suspended ? "Suspended" : `${c.state} · ${c.reps} reps`;

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "actions-col";
      const actions = document.createElement("div");
      actions.className = "row-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.dataset.focusKey = `card-edit:${c.id}`;
      const eSpan = document.createElement("span");
      eSpan.textContent = "Edit";
      editBtn.append(eSpan);
      editBtn.addEventListener("click", () => openCardDialog(c));

      const suspBtn = document.createElement("button");
      suspBtn.type = "button";
      suspBtn.className = "btn btn-ghost btn-sm";
      suspBtn.dataset.focusKey = `card-susp:${c.id}`;
      const sSpan = document.createElement("span");
      sSpan.textContent = c.suspended ? "Resume" : "Pause";
      suspBtn.append(sSpan);
      suspBtn.addEventListener("click", async () => {
        await apiJson(`/api/cards/${encodeURIComponent(c.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ suspended: !c.suspended }),
        });
        await Promise.all([loadAllCards(), loadReviewQueue()]);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.dataset.focusKey = `card-del:${c.id}`;
      delBtn.setAttribute("aria-label", `Delete flashcard ${c.front}`);
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => scheduleDeleteCard(c));

      actions.append(editBtn, suspBtn, delBtn);
      tdAct.append(actions);
      tr.append(th, tdBack, tdDeck, tdType, tdFsrs, tdAct);
      tbody.append(tr);
    }
  };

  preserveViewportState(
    scroller,
    () => {
      if (tableWrap) {
        preserveViewportState(tableWrap, renderBody, { focusContainer: panel });
      } else {
        renderBody();
      }
    },
    { focusContainer: panel },
  );
}

function scheduleDeleteCard(card) {
  state.allCards = state.allCards.filter((x) => x.id !== card.id);
  renderCardsTable();
  showUndoToast(`Deleted card “${card.front.slice(0, 36)}”`, {
    durationMs: 5000,
    tone: "danger",
    keepaliveUrl: `/api/cards/${encodeURIComponent(card.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.allCards.unshift(card);
      renderCardsTable();
    },
    onCommit: ({ keepalive } = {}) => {
      if (!keepalive) loadReviewQueue();
    },
  });
}

// ── Shared attachAutofillPane Modals (Cards + Drills) ────────────────────────

function populateCardFormFields(item) {
  const defaultVoice = state.profile?.spoken_dialect || "es-MX";
  const filled = [];
  const setVal = (id, val) => {
    const el = $(id);
    const clean = val === null || val === undefined ? "" : String(val).trim();
    el.value = clean;
    if (clean) filled.push(el);
  };
  setVal("card-deck-input", item.deck || "Ordering & Tapas");
  const validTypes = new Set(["speak", "recall", "listen", "cloze", "sign"]);
  $("card-type-input").value = validTypes.has(item.card_type) ? item.card_type : "speak";
  setVal("card-front-input", item.front || "");
  setVal("card-back-input", item.back || "");
  setVal("card-example-input", item.example || "");
  setSelectValueWithFallback($("card-voice-input"), item.tts_dialect || item.voice_dialect || defaultVoice);
  setVal("card-notes-input", item.notes || "");
  return filled;
}

function renderCardBatchPreview() {
  const host = $("card-batch-host");
  host.replaceChildren();
  if (_extractedBatchCards.length <= 1) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const head = document.createElement("div");
  head.className = "row-between";
  const title = document.createElement("strong");
  title.textContent = `Extracted ${_extractedBatchCards.length} flashcards`;
  const hint = document.createElement("span");
  hint.className = "muted tiny";
  hint.textContent = "Import all at once or edit the 1st below";
  head.append(title, hint);

  const list = document.createElement("div");
  list.className = "autofill-batch-list";
  _extractedBatchCards.forEach((c, idx) => {
    const row = document.createElement("div");
    row.className = "autofill-batch-row";

    const txt = document.createElement("div");
    txt.className = "autofill-batch-text";
    const front = document.createElement("strong");
    front.textContent = c.front;
    const back = document.createElement("span");
    back.className = "muted";
    back.textContent = `${c.back} · ${c.deck} (${c.card_type})`;
    txt.append(front, back);

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-chip-close btn-icon-danger";
    rmBtn.setAttribute("aria-label", `Remove extracted card ${c.front}`);
    rmBtn.append(tbIcon("close", "sm"));
    rmBtn.addEventListener("click", () => {
      _extractedBatchCards.splice(idx, 1);
      if (_extractedBatchCards.length === 1) {
        populateCardFormFields(_extractedBatchCards[0]);
        _extractedBatchCards = [];
        renderCardBatchPreview();
        _cardAutofillCtrl?.setMode("manual");
        focusIfFinePointer($("card-front-input"));
      } else {
        renderCardBatchPreview();
      }
    });

    row.append(txt, rmBtn);
    list.append(row);
  });

  const actions = document.createElement("div");
  actions.className = "autofill-batch-actions";

  const editOneBtn = document.createElement("button");
  editOneBtn.type = "button";
  editOneBtn.className = "btn btn-secondary btn-sm";
  const eoSpan = document.createElement("span");
  eoSpan.textContent = "Edit 1st in Manual";
  editOneBtn.append(eoSpan);
  editOneBtn.addEventListener("click", () => {
    if (_extractedBatchCards[0]) populateCardFormFields(_extractedBatchCards[0]);
    _extractedBatchCards = [];
    renderCardBatchPreview();
    _cardAutofillCtrl?.setMode("manual");
    focusIfFinePointer($("card-front-input"));
  });

  const importBtn = document.createElement("button");
  importBtn.type = "button";
  importBtn.className = "btn btn-primary btn-sm";
  const impSpan = document.createElement("span");
  impSpan.textContent = `Import all ${_extractedBatchCards.length} cards`;
  importBtn.append(impSpan);
  importBtn.addEventListener("click", async () => {
    importBtn.disabled = true;
    impSpan.textContent = "Importing...";
    try {
      const payloadCards = _extractedBatchCards.map((c) => ({
        deck: c.deck,
        card_type: c.card_type,
        front: c.front,
        back: c.back,
        example: c.example || "",
        notes: c.notes || "",
        voice_dialect: c.tts_dialect || c.voice_dialect || state.profile?.spoken_dialect || "es-MX",
      }));
      const res = await apiJson("/api/cards/import", {
        method: "POST",
        body: JSON.stringify({ cards: payloadCards }),
      });
      closeDialog($("card-dialog"));
      await Promise.all([loadAllCards(), loadReviewQueue()]);
      const count = Number(res.imported ?? payloadCards.length);
      showToast(
        count > 0 ? `Imported ${count} flashcard${count === 1 ? "" : "s"}.` : "Those cards already exist in your deck.",
        { tone: "ok" },
      );
    } catch (err) {
      _cardAutofillCtrl?.setStatus(err.message || "Could not import cards.", { tone: "danger" });
      importBtn.disabled = false;
      impSpan.textContent = `Import all ${_extractedBatchCards.length} cards`;
    }
  });

  actions.append(editOneBtn, importBtn);
  host.append(head, list, actions);
}

function initAutofillDialogs() {
  const cardDlg = $("card-dialog");
  _cardAutofillCtrl = attachAutofillPane(cardDlg, {
    endpoint: "/api/cards/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (text) fd.append("text", text);
      if (state.profile?.id) fd.append("profile_id", state.profile.id);
      if (file) fd.append("file", file, file.name || "capture.png");
      return {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal,
      };
    },
    onExtracted: (data, { setStatus }) => {
      const list = Array.isArray(data.cards) && data.cards.length ? data.cards : [data];
      const filled = populateCardFormFields(list[0]);
      if (list.length > 1) {
        _extractedBatchCards = list.slice();
        renderCardBatchPreview();
        setStatus(`Found ${list.length} cards — import all above or edit the 1st below.`, { tone: "ok" });
      } else {
        _extractedBatchCards = [];
        renderCardBatchPreview();
        setStatus("Autofilled — review & save.", { tone: "ok" });
      }
      return filled;
    },
  });

  $("card-autofill-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      _cardAutofillCtrl.runExtract();
    }
  });

  cardDlg.addEventListener("close", () => {
    _extractedBatchCards = [];
    renderCardBatchPreview();
    _cardAutofillCtrl.reset();
  });

  const drillDlg = $("drill-dialog");
  _drillAutofillCtrl = attachAutofillPane(drillDlg, {
    endpoint: "/api/drills/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (text) fd.append("text", text);
      if (state.profile?.id) fd.append("profile_id", state.profile.id);
      if (file) fd.append("file", file, file.name || "capture.png");
      return {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal,
      };
    },
    onExtracted: (res, { setStatus }) => {
      const filled = [];
      const setVal = (id, val) => {
        const el = $(id);
        const clean = val === null || val === undefined ? "" : String(val).trim();
        el.value = clean;
        if (clean) filled.push(el);
      };
      setVal("drill-title-input", res.title || "");
      const validCats = new Set(["scenario", "minimal_pairs", "shadowing"]);
      $("drill-category-input").value = validCats.has(res.category) ? res.category : "scenario";
      setVal("drill-diff-input", res.cefr_level || res.difficulty || state.profile?.cefr_level || "A2");
      setVal("drill-prompt-input", res.instructions || res.prompt || "");
      setVal("drill-target-input", res.reference_phrase || res.target_phrase || "");
      setStatus("Autofilled — review & save.", { tone: "ok" });
      return filled;
    },
  });

  $("drill-autofill-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      _drillAutofillCtrl.runExtract();
    }
  });

  drillDlg.addEventListener("close", () => {
    _drillAutofillCtrl.reset();
  });
}

function openCardDialog(card = null) {
  const isEdit = Boolean(card);
  _extractedBatchCards = [];
  renderCardBatchPreview();
  _cardAutofillCtrl.reset();
  $("card-dialog-title").textContent = isEdit ? "Edit Flashcard" : "Add Flashcard";
  $("card-edit-id").value = card ? card.id : "";
  $("card-deck-input").value = card ? card.deck : "Ordering & Tapas";
  $("card-type-input").value = card ? card.card_type : "speak";
  $("card-front-input").value = card ? card.front : "";
  $("card-back-input").value = card ? card.back : "";
  $("card-example-input").value = card ? card.example : "";
  setSelectValueWithFallback($("card-voice-input"), card ? card.voice_dialect : state.profile?.spoken_dialect || "es-MX");
  $("card-notes-input").value = card ? card.notes : "";
  $("card-mode-toggle").hidden = isEdit;
  setBtnLoading($("card-save-btn"), false);
  _cardAutofillCtrl.open({ mode: isEdit ? "manual" : "autofill" });
  window.requestAnimationFrame(() => {
    focusIfFinePointer(isEdit ? $("card-front-input") : $("card-autofill-text"));
  });
}

function openDrillDialog() {
  $("drill-form").reset();
  $("drill-diff-input").value = state.profile?.cefr_level || "A2";
  _drillAutofillCtrl.reset();
  setBtnLoading($("drill-save-btn"), false);
  _drillAutofillCtrl.open({ mode: "autofill" });
  window.requestAnimationFrame(() => {
    focusIfFinePointer($("drill-autofill-text"));
  });
}

function openProfileDialog(mode = "edit") {
  $("profile-mode-input").value = mode;
  const presetWrap = $("profile-preset-wrap");
  if (mode === "new") {
    $("profile-dialog-title").textContent = "New Language Profile";
    presetWrap.hidden = false;
    const sel = $("profile-preset-select");
    sel.replaceChildren();
    for (const pr of state.presets) {
      const opt = document.createElement("option");
      opt.value = pr.key;
      opt.textContent = pr.title;
      sel.append(opt);
    }
    const cust = document.createElement("option");
    cust.value = "custom";
    cust.textContent = "Blank Custom Profile";
    sel.append(cust);
    fillProfileFieldsFromPreset(sel.value);
  } else {
    $("profile-dialog-title").textContent = "Edit Language Profile";
    presetWrap.hidden = true;
    const p = state.profile || {};
    $("profile-name-input").value = p.name || "";
    $("profile-spoken-input").value = p.spoken_dialect || "es-MX";
    $("profile-listening-input").value = p.listening_dialect || p.spoken_dialect || "es-MX";
    $("profile-secondary-input").value = p.secondary_lang || "";
    $("profile-cefr-input").value = p.cefr_level || "A2";
    $("profile-goal-title-input").value = p.goal_title || "";
    $("profile-goal-date-input").value = p.goal_date || "";
    $("profile-daily-limit-input").value = String(p.daily_new_limit || 12);
    $("profile-notes-input").value = p.notes || "";
  }
  openDialog($("profile-dialog"));
}

function fillProfileFieldsFromPreset(presetKey) {
  const found = state.presets.find((p) => p.key === presetKey);
  const p = found?.profile || {
    name: "New Language",
    spoken_dialect: "es-MX",
    listening_dialect: "es-MX",
    secondary_lang: "",
    cefr_level: "A2",
    goal_title: "",
    goal_date: "",
    daily_new_limit: 12,
    notes: "",
  };
  $("profile-name-input").value = p.name || "";
  $("profile-spoken-input").value = p.spoken_dialect || "";
  $("profile-listening-input").value = p.listening_dialect || "";
  $("profile-secondary-input").value = p.secondary_lang || "";
  $("profile-cefr-input").value = p.cefr_level || "A2";
  $("profile-goal-title-input").value = p.goal_title || "";
  $("profile-goal-date-input").value = p.goal_date || "";
  $("profile-daily-limit-input").value = String(p.daily_new_limit || 12);
  $("profile-notes-input").value = p.notes || "";
}

// ── 3-Minute Placement Check Modal ───────────────────────────────────────────

async function openPlacementDialog() {
  $("placement-result-host").hidden = true;
  $("placement-result-host").replaceChildren();
  const host = $("placement-items-host");
  host.replaceChildren();
  try {
    const data = await apiJson("/api/placement/items");
    for (const item of data.items || []) {
      const box = document.createElement("div");
      box.className = "list-item-card";
      const lbl = document.createElement("label");
      lbl.htmlFor = `place_${item.id}`;
      lbl.style.fontWeight = "600";
      lbl.textContent = `[${item.level}] ${item.prompt}`;
      const ta = disableAutofill(document.createElement("textarea"));
      ta.id = `place_${item.id}`;
      ta.className = "tb-textarea";
      ta.rows = 2;
      ta.dataset.itemId = item.id;
      ta.dataset.prompt = item.prompt;
      ta.placeholder = "Type how you'd answer naturally (or leave blank if unsure)...";
      box.append(lbl, ta);
      host.append(box);
    }
    openDialog($("placement-dialog"));
  } catch (err) {
    showToast(err.message || "Could not load placement check.", { tone: "danger" });
  }
}

// ── AI Tutor Drawer (D9 Shared Primitives + 10s Proposal Undo) ───────────────

async function loadTutorThreads() {
  if (state.tutorThreadsInFlight) return state.tutorThreadsInFlight;
  state.tutorThreadsInFlight = (async () => {
    try {
      const data = await apiJson("/api/tutor/threads");
      state.threads = data.threads || [];
      if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.threads[0]?.id || "";
      }
      renderThreadSelect();
      if (state.activeThreadId) await loadTutorMessages(state.activeThreadId);
    } catch (err) {
      showToast(err.message || "Could not load tutor threads.", { tone: "danger" });
    } finally {
      state.tutorThreadsInFlight = null;
    }
  })();
  return state.tutorThreadsInFlight;
}

function renderThreadSelect() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title;
    opt.selected = t.id === state.activeThreadId;
    sel.append(opt);
  }
  bar.hidden = state.threads.length === 0;
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
}

async function loadTutorMessages(threadId) {
  const data = await apiJson(`/api/tutor/threads/${encodeURIComponent(threadId)}/messages`);
  state.messages = data.messages || [];
  renderTutorMessages();
}

function buildToolTraceDetails(steps) {
  if (!Array.isArray(steps) || steps.length === 0) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  const summary = document.createElement("summary");
  const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
  const sumSpan = document.createElement("span");
  sumSpan.textContent = `Ran ${steps.length} tool${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
  summary.append(sumSpan);

  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("code");
    const dur = s.duration ? ` (${Number(s.duration).toFixed(1)}s)` : "";
    line.textContent = `${s.label || s.tool || "tool"}${dur}`;
    body.append(line);
  }
  details.append(summary, body);
  return details;
}

async function refreshAfterProposalMutation(action) {
  const jobs = [loadReviewQueue(), loadSpeakData(), loadVideos(), loadAllCards()];
  if (action === "update_profile") {
    jobs.push(
      fetchBootstrap({ urls: ["/api/bootstrap", "/api/me", "/api/auth/me"] })
        .then((boot) => {
          if (boot.authenticated && boot.raw?.profile) {
            state.profile = boot.raw.profile;
            state.profiles = boot.raw.profiles || state.profiles;
            syncProfileChrome();
          }
        })
        .catch(() => undefined),
    );
  }
  await Promise.all(jobs);
}

function renderProposalGroup(container, messageId, proposals, malformedBlocks = []) {
  if (!container) return;
  const validProps = Array.isArray(proposals) ? proposals : [];
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const pendingLeft = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = pendingLeft < 2;
  };

  const applyOneProposal = async (prop) => {
    const res = await apiJson("/api/tutor/proposals/apply", {
      method: "POST",
      body: JSON.stringify({
        message_id: messageId || "",
        proposal_id: prop.id || "",
      }),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "applied";
    updateBatchVisibility();
    await refreshAfterProposalMutation(prop.action || prop.kind);
    showToast(res.summary || `Applied “${prop.title || prop.action}”.`, { tone: "ok" });
  };

  const dismissOneProposal = async (prop) => {
    await apiJson("/api/tutor/proposals/dismiss", {
      method: "POST",
      body: JSON.stringify({
        message_id: messageId || "",
        proposal_id: prop.id || "",
      }),
    }).catch(() => undefined);
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiJson(`/api/tutor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "undone";
    await refreshAfterProposalMutation(prop.action || prop.kind);
    showToast(res.summary || `Undid “${prop.title || prop.action}”.`, { tone: "accent" });
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        try {
          const res = await apiJson("/api/tutor/proposals/batch-apply", {
            method: "POST",
            body: JSON.stringify({
              message_id: messageId || "",
              proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
            }),
          });
          const byId = new Map((res.applied || []).map((p) => [p.id, p]));
          const failedIds = new Set((res.failed || []).map((p) => p?.id).filter(Boolean));
          let touchedProfile = false;
          for (const entry of toApply) {
            const updated = byId.get(entry.prop.id);
            if (updated) {
              Object.assign(entry.prop, updated);
              entry.card.setProposalState("applied");
              if ((updated.action || updated.kind) === "update_profile") touchedProfile = true;
            } else if (failedIds.has(entry.prop.id)) {
              entry.prop.status = "failed";
              entry.card.setProposalState("failed");
            }
          }
          updateBatchVisibility();
          await refreshAfterProposalMutation(touchedProfile ? "update_profile" : "");
          const appliedCount = res.count || byId.size;
          if (failedIds.size > 0) {
            showToast(`Applied ${appliedCount}, ${failedIds.size} failed.`, { tone: "warm" });
          } else {
            showToast(`Applied ${appliedCount} tutor proposals.`, { tone: "ok" });
          }
        } catch (err) {
          showToast(err.message || "Could not apply all proposals.", { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const toDismiss = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toDismiss.length) return;
        const ids = toDismiss.map((e) => e.prop.id).filter(Boolean);
        if (ids.length) {
          await apiJson("/api/tutor/proposals/dismiss", {
            method: "POST",
            body: JSON.stringify({ message_id: messageId || "", proposal_ids: ids }),
          }).catch(() => undefined);
        }
        for (const entry of toDismiss) {
          entry.prop.status = "dismissed";
          entry.card.setProposalState("dismissed");
        }
        updateBatchVisibility();
      },
    });
    container.append(batchBar);
  }

  for (const prop of validProps) {
    const normalized = {
      ...prop,
      action: prop.action || prop.kind || "proposal",
      summary: prop.applied_summary || prop.summary || "",
    };
    let undoWindowMs = 10000;
    if ((normalized.status || "pending") === "applied") {
      const expiresAt = normalized.meta?.undo_expires_at ? Date.parse(normalized.meta.undo_expires_at) : 0;
      undoWindowMs = expiresAt ? Math.max(0, expiresAt - Date.now()) : 0;
    }
    const card = renderProposalCard(normalized, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: () => undoOneProposal(prop),
      undoWindowMs,
    });
    cardEntries.push({ prop, card });
    container.append(card);
  }

  for (const rawBad of malformedBlocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Malformed AI proposal (click to inspect)",
        malformedRaw: rawBad,
      }),
    );
  }
}

function getLastUserMessageText() {
  for (let i = state.messages.length - 1; i >= 0; i -= 1) {
    if (state.messages[i].role === "user") {
      return state.messages[i].content || "";
    }
  }
  return "";
}

function buildMessageBubble(m, { allowRetry = false } = {}) {
  const el = document.createElement("div");
  el.className = `chat-msg ${m.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;

  if (m.role === "assistant" && m.steps?.length) {
    const trace = buildToolTraceDetails(m.steps);
    if (trace) el.append(trace);
  }

  const prose = document.createElement("div");
  prose.className = m.role === "assistant" ? "chat-md" : "chat-body";
  if (m.role === "assistant") {
    renderMarkdown(prose, m.content || "");
  } else {
    prose.textContent = m.content || "";
  }
  el.append(prose);

  if (m.proposals?.length || m.malformed_proposals?.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, m.id, m.proposals || [], m.malformed_proposals || []);
    el.append(stack);
  }

  if (m.role === "assistant") {
    const retryPrompt = allowRetry ? getLastUserMessageText() : "";
    const modelLabel = m.model
      ? `${m.model}${m.duration_seconds ? ` · ${Number(m.duration_seconds).toFixed(1)}s` : ""}`
      : "";
    el.append(
      renderTurnFooter({
        text: m.content || "",
        model: modelLabel,
        onRetry: retryPrompt ? () => sendTutorMessage(retryPrompt) : null,
      }),
    );
  }

  return el;
}

function renderTutorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.messages.length) {
    const intro = document.createElement("div");
    intro.className = "chat-msg chat-msg-assistant";
    intro.textContent =
      "¡Hola! Ask me to generate custom flashcards, build a speaking drill from your Accent Trouble Log, or run a live conversation roleplay.";
    box.append(intro);
    return;
  }
  const lastAssistantIdx = state.messages.reduce(
    (acc, m, idx) => (m.role === "assistant" ? idx : acc),
    -1,
  );
  state.messages.forEach((m, idx) => {
    box.append(buildMessageBubble(m, { allowRetry: idx === lastAssistantIdx }));
  });
  _chatAutoScroll?.reset();
}

async function sendTutorMessage(rawText) {
  const clean = String(rawText || "").trim();
  if (!clean || state.tutorStreaming) return;
  if (!state.activeThreadId) await loadTutorThreads();
  if (!state.activeThreadId) return;

  $("advisor-input").value = "";
  _chatComposer?.resize();
  state.tutorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;

  const statusEl = $("advisor-status");
  const startedPerf = performance.now();
  const statusTimer = window.setInterval(() => {
    const sec = ((performance.now() - startedPerf) / 1000).toFixed(1);
    statusEl.textContent = `Tutor working... ${sec}s`;
  }, 250);

  const box = $("advisor-messages");
  if (!state.messages.length) box.replaceChildren();
  state.messages.push({ role: "user", content: clean });
  box.append(buildMessageBubble({ role: "user", content: clean }));

  const aEl = document.createElement("div");
  aEl.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const proseEl = document.createElement("div");
  proseEl.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  aEl.append(activityEl, traceSlot, proseEl, proposalSlot, footerSlot);
  box.append(aEl);
  _chatAutoScroll?.reset();

  let activityCtrl = renderLiveActivity(activityEl, {
    text: "Reading your language profile...",
    startedAt: startedPerf,
    active: true,
  });
  const liveSteps = [];
  let latestText = "";
  let lastRenderAt = 0;

  const paintLive = (force = false) => {
    const now = performance.now();
    if (!force && now - lastRenderAt < 65) return;
    lastRenderAt = now;
    const sanitized = sanitizeStreamingProposals(latestText, PROPOSAL_FENCE, { isFinal: force });
    renderMarkdown(proseEl, sanitized.text);
    syncPendingProposalPlaceholder(proposalSlot, sanitized);
    _chatAutoScroll?.scrollToBottom();
  };

  const refreshLiveTrace = () => {
    traceSlot.replaceChildren();
    const trace = buildToolTraceDetails(liveSteps);
    if (trace) traceSlot.append(trace);
  };

  try {
    const resp = await apiFetch(`/api/tutor/threads/${encodeURIComponent(state.activeThreadId)}/stream`, {
      method: "POST",
      body: JSON.stringify({ message: clean, active_tab: state.activeTab }),
    });
    if (!resp.ok || !resp.body) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `Tutor error (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let finishedPayload = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        let ev;
        try {
          ev = JSON.parse(line.slice(5).trim());
        } catch {
          continue;
        }
        if (ev.type === "delta") {
          latestText = ev.content || "";
          if (latestText) {
            activityCtrl.stop();
            activityEl.hidden = true;
          }
          paintLive(false);
        } else if (ev.type === "proposal_building") {
          syncPendingProposalPlaceholder(proposalSlot, {
            buildingProposal: Boolean(ev.building),
            pendingCount: ev.titles?.length || 1,
            titles: ev.titles || [],
          });
          _chatAutoScroll?.scrollToBottom();
        } else if (ev.type === "step") {
          const step = ev.step || ev;
          liveSteps.push(step);
          refreshLiveTrace();
          activityCtrl = renderLiveActivity(activityEl, {
            text: `Running ${step.tool || step.label || "tool"}...`,
            startedAt: startedPerf,
            active: true,
          });
        } else if (ev.type === "status") {
          activityCtrl = renderLiveActivity(activityEl, {
            text: ev.label || ev.message || "Working...",
            startedAt: startedPerf,
            active: true,
          });
        } else if (ev.type === "error") {
          throw new Error(ev.error || ev.message || "Tutor turn failed.");
        } else if (ev.type === "done") {
          finishedPayload = ev;
        }
      }
    }

    activityCtrl.stop();
    activityEl.hidden = true;
    const finalSanitized = sanitizeStreamingProposals(
      finishedPayload?.content ?? latestText,
      PROPOSAL_FENCE,
      { isFinal: true },
    );
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });

    if (finishedPayload) {
      await loadTutorMessages(state.activeThreadId);
      const extraBad = [
        ...(finishedPayload.malformed_proposals || []),
        ...finalSanitized.malformedBlocks,
      ];
      if (extraBad.length && state.messages.length) {
        const last = state.messages[state.messages.length - 1];
        if (last.role === "assistant") {
          last.malformed_proposals = Array.from(new Set(extraBad));
          renderTutorMessages();
        }
      }
    } else {
      paintLive(true);
    }
  } catch (err) {
    activityCtrl.stop();
    activityEl.hidden = true;
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
    proseEl.textContent = `Error: ${err.message}`;
    showToast(err.message || "Tutor turn failed.", { tone: "danger" });
  } finally {
    window.clearInterval(statusTimer);
    state.tutorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    statusEl.textContent = "Ready";
  }
}

function openAdvisorWithPrompt(prompt) {
  _advisorDrawer?.setOpen(true);
  $("advisor-input").value = prompt;
  _chatComposer?.resize();
  focusIfFinePointer($("advisor-input"));
}

// ── Tabs & URL Hash Sync ─────────────────────────────────────────────────────

function switchTab(tabKey, { updateHash = true } = {}) {
  cancelRecording();
  const valid = new Set(["review", "watch", "speak", "decks"]);
  const next = valid.has(tabKey) ? tabKey : "review";
  state.activeTab = next;

  const panelsRoot = $("panel-review")?.parentElement || document.body;
  swapPanel(panelsRoot, () => {
    for (const key of valid) {
      const btn = $(`tab-${key}`);
      const panel = $(`panel-${key}`);
      const selected = key === next;
      btn.classList.toggle("active", selected);
      btn.setAttribute("aria-selected", String(selected));
      panel.hidden = !selected;
      if (selected) scrollIntoViewSafe(btn, { block: "nearest", inline: "center", behavior: "instant" });
    }
  });
  if (updateHash) {
    const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    params.set("tab", next);
    history.replaceState(null, "", `#${params.toString()}`);
  }
  if (next === "watch") loadVideos();
  if (next === "speak") loadSpeakData();
  if (next === "decks") loadAllCards();
}

function applyHashState({ resetDefaults = false } = {}) {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const tab = params.get("tab") || (resetDefaults ? "review" : state.activeTab);
  switchTab(tab, { updateHash: false });
}

// ── Event Binding ────────────────────────────────────────────────────────────

function wireEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev-login", { method: "POST" });
      await bootAuthenticated();
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());
  suiteMenu?.addEventListener("tb-logout", signOut);

  document.querySelectorAll("#speak-mode-toggle button[data-accent-mode]").forEach((btn) => {
    btn.addEventListener("click", () => setAccentMode(btn.dataset.accentMode));
  });

  // Tabs
  document.querySelectorAll("#main-tablist .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  });
  $("review-practice-more-btn").addEventListener("click", () => {
    state.reviewDeckFilter = "";
    loadReviewQueue();
  });

  // Watch events
  $("video-paste-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("video-url-input");
    const btn = $("video-paste-btn");
    const url = input.value.trim();
    if (!url) return;
    setBtnLoading(btn, true);
    try {
      const res = await apiJson("/api/videos/add", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      input.value = "";
      await loadVideos();
      openVideoTheater(res.video);
      showToast("Added YouTube video! Tap 'Break Down with Gemini' for key phrases.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not add video.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });

  $("video-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("video-search-input").value.trim();
    if (!q) return;
    runCurateVideos(q, "Custom Search", $("video-curate-btn"));
  });

  document.querySelectorAll("#video-status-filters .tb-chip").forEach((ch) => {
    ch.addEventListener("click", () => {
      state.videoStatusFilter = ch.dataset.videoStatus;
      document.querySelectorAll("#video-status-filters .tb-chip").forEach((x) => {
        x.setAttribute("aria-pressed", String(x === ch));
      });
      loadVideos();
    });
  });

  $("theater-close-btn").addEventListener("click", () => {
    cancelRecording();
    state.shadowEvalSeq += 1;
    stopVideoLoop();
    state.activeVideo = null;
    $("video-theater").hidden = true;
  });
  $("loop-stop-btn").addEventListener("click", stopVideoLoop);

  $("theater-analyze-btn").addEventListener("click", async () => {
    if (!state.activeVideo) return;
    const btn = $("theater-analyze-btn");
    setBtnLoading(btn, true);
    try {
      const res = await apiJson(`/api/videos/${encodeURIComponent(state.activeVideo.id)}/analyze`, {
        method: "POST",
      });
      state.activeVideo = res.video;
      renderTheaterHeaderAndSheet();
      await loadVideos();
      showToast("Study breakdown ready — tap any phrase to loop & shadow!", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Video analysis failed.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });

  $("theater-watched-btn").addEventListener("click", async () => {
    if (!state.activeVideo) return;
    const next = state.activeVideo.status === "watched" ? "queued" : "watched";
    const res = await apiJson(`/api/videos/${encodeURIComponent(state.activeVideo.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ status: next }),
    });
    state.activeVideo = res.video;
    renderTheaterHeaderAndSheet();
    await loadVideos();
  });

  // Speak Lab events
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

  $("add-drill-btn").addEventListener("click", () => openDrillDialog());
  $("drill-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!$("drill-autofill-pane").hidden) {
      _drillAutofillCtrl.runExtract();
      return;
    }
    setBtnLoading($("drill-save-btn"), true);
    try {
      await apiJson("/api/speak/drills", {
        method: "POST",
        body: JSON.stringify({
          title: $("drill-title-input").value.trim(),
          category: $("drill-category-input").value,
          difficulty: $("drill-diff-input").value.trim(),
          prompt: $("drill-prompt-input").value.trim(),
          target_phrase: $("drill-target-input").value.trim(),
        }),
      });
      $("drill-form").reset();
      closeDialog($("drill-dialog"));
      await loadSpeakData();
      showToast("Created new speaking drill.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not create drill.", { tone: "danger" });
    } finally {
      setBtnLoading($("drill-save-btn"), false);
    }
  });

  $("drill-troubles-tutor-btn").addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Review my Accent Trouble Log and recent speaking evaluations, then propose a targeted minimal-pair speaking drill and 5 flashcards for my top recurring sound issues.",
    );
  });

  // Decks & Profile events
  $("add-card-btn").addEventListener("click", () => openCardDialog(null));
  $("card-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!$("card-autofill-pane").hidden) {
      _cardAutofillCtrl.runExtract();
      return;
    }
    const editId = $("card-edit-id").value;
    const payload = {
      deck: $("card-deck-input").value.trim(),
      card_type: $("card-type-input").value,
      front: $("card-front-input").value.trim(),
      back: $("card-back-input").value.trim(),
      example: $("card-example-input").value.trim(),
      voice_dialect: $("card-voice-input").value,
      notes: $("card-notes-input").value.trim(),
    };
    setBtnLoading($("card-save-btn"), true);
    try {
      if (editId) {
        await apiJson(`/api/cards/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      } else {
        await apiJson("/api/cards", { method: "POST", body: JSON.stringify(payload) });
      }
      closeDialog($("card-dialog"));
      await Promise.all([loadAllCards(), loadReviewQueue()]);
      showToast(editId ? "Updated flashcard." : "Added flashcard.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not save flashcard.", { tone: "danger" });
    } finally {
      setBtnLoading($("card-save-btn"), false);
    }
  });

  let searchDebounce = null;
  $("cards-search-input").addEventListener("input", () => {
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(loadAllCards, 180);
  });
  $("cards-deck-filter").addEventListener("change", loadAllCards);
  $("cards-type-filter").addEventListener("change", loadAllCards);

  $("profile-switcher").addEventListener("change", async (e) => {
    flushPendingUndoCommits({ keepalive: true });
    await apiJson(`/api/profiles/${encodeURIComponent(e.target.value)}/activate`, { method: "POST" });
    await bootAuthenticated();
  });
  $("edit-profile-btn").addEventListener("click", () => openProfileDialog("edit"));
  $("new-profile-btn").addEventListener("click", () => openProfileDialog("new"));
  $("profile-preset-select").addEventListener("change", (e) => fillProfileFieldsFromPreset(e.target.value));

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const mode = $("profile-mode-input").value;
    const payload = {
      name: $("profile-name-input").value.trim(),
      spoken_dialect: $("profile-spoken-input").value.trim(),
      listening_dialect: $("profile-listening-input").value.trim(),
      secondary_lang: $("profile-secondary-input").value.trim(),
      cefr_level: $("profile-cefr-input").value,
      goal_title: $("profile-goal-title-input").value.trim(),
      goal_date: $("profile-goal-date-input").value.trim(),
      daily_new_limit: Number($("profile-daily-limit-input").value || 12),
      notes: $("profile-notes-input").value.trim(),
    };
    try {
      if (mode === "new") {
        payload.preset_key = $("profile-preset-select").value;
        await apiJson("/api/profiles", { method: "POST", body: JSON.stringify(payload) });
      } else {
        await apiJson(`/api/profiles/${encodeURIComponent(state.profile.id)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      }
      closeDialog($("profile-dialog"));
      await bootAuthenticated();
      showToast(mode === "new" ? "Created language profile & starter deck!" : "Saved profile.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not save profile.", { tone: "danger" });
    }
  });

  $("open-placement-btn").addEventListener("click", openPlacementDialog);
  $("placement-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("placement-submit-btn");
    const responses = [];
    $("placement-items-host")
      .querySelectorAll("textarea")
      .forEach((ta) => {
        responses.push({ id: ta.dataset.itemId, prompt: ta.dataset.prompt, answer: ta.value.trim() });
      });
    setBtnLoading(btn, true);
    try {
      const res = await apiJson("/api/placement/evaluate", {
        method: "POST",
        body: JSON.stringify({ responses }),
      });
      state.profile = res.profile;
      syncProfileChrome();
      const host = $("placement-result-host");
      host.replaceChildren();
      host.hidden = false;
      const box = document.createElement("div");
      box.className = "feedback-card";
      const pill = document.createElement("span");
      pill.className = "pill pill-ok";
      pill.style.alignSelf = "flex-start";
      pill.textContent = `Calibrated Level: ${res.placement.cefr_level}`;
      const sum = document.createElement("p");
      sum.className = "small-copy";
      sum.textContent = res.placement.summary;
      box.append(pill, sum);
      host.append(box);
      showToast(`Profile calibrated to ${res.placement.cefr_level}.`, { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Placement evaluation failed.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });

  $("open-usage-btn").addEventListener("click", async () => {
    const body = $("usage-dialog-body");
    body.textContent = "Loading...";
    openDialog($("usage-dialog"));
    try {
      const data = await apiJson("/api/admin/usage");
      body.replaceChildren();
      const summary = document.createElement("div");
      summary.className = "list-item-card";
      summary.textContent = `Month ${data.month}: ${data.total_tokens.toLocaleString()} tokens · Est. $${Number(data.estimated_usd || 0).toFixed(4)} (${data.calls} calls)`;
      body.append(summary);
      for (const row of data.breakdown || []) {
        const r = document.createElement("div");
        r.className = "list-item-card";
        r.textContent = `${row.workflow} (${row.model}) — ${row.calls} calls · ${Number(row.total_tokens || 0).toLocaleString()} tok · $${Number(row.estimated_usd || 0).toFixed(4)}`;
        body.append(r);
      }
    } catch (err) {
      body.textContent = err.message;
    }
  });

  // Tutor events
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await apiJson("/api/tutor/threads", {
      method: "POST",
      body: JSON.stringify({ title: `${state.profile?.name || "Language"} Tutor` }),
    });
    state.activeThreadId = res.thread.id;
    await loadTutorThreads();
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    state.activeThreadId = e.target.value;
    loadTutorMessages(state.activeThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmDialog({
      title: "Delete Tutor Thread?",
      message: "This permanently removes this conversation and its proposals.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/tutor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = "";
    await loadTutorThreads();
  });
  $("chat-cancel-btn").addEventListener("click", () => {
    apiJson("/api/tutor/cancel", { method: "POST" }).catch(() => undefined);
  });
  document.querySelectorAll("[data-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => sendTutorMessage(btn.dataset.quickPrompt));
  });

  // Review & tab keyboard shortcuts (? and Cmd/Ctrl+./a/Esc are handled by toolbox-ui)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    const isTyping = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    if (isTyping || e.metaKey || e.ctrlKey || e.altKey) return;

    if (state.activeTab === "review" && e.key === " " && !state.cardRevealed && $("reveal-card-btn")) {
      e.preventDefault();
      revealCurrentCardAnswer();
      return;
    }
    if (state.activeTab === "review" && state.cardRevealed && ["1", "2", "3", "4"].includes(e.key)) {
      const card = state.reviewQueue?.cards?.[state.reviewIndex];
      if (card) {
        e.preventDefault();
        submitReviewGrade(card, Number(e.key));
        return;
      }
    }
    const tabMap = { 1: "review", 2: "watch", 3: "speak", 4: "decks" };
    if (tabMap[e.key]) {
      e.preventDefault();
      switchTab(tabMap[e.key]);
    }
  });

  window.addEventListener("hashchange", () => applyHashState({ resetDefaults: true }));
  window.addEventListener("online", syncPendingReviews);
}

// ── Boot Sequence ────────────────────────────────────────────────────────────

async function loadPublicConfig() {
  try {
    const resp = await fetch("/api/public-config", { credentials: "same-origin", cache: "no-store" });
    if (resp.ok) {
      state.config = await resp.json();
    }
  } catch {
    // ignore network error
  }
}

async function bootAuthenticated() {
  const boot = await fetchBootstrap({ urls: ["/api/bootstrap", "/api/me", "/api/auth/me"] });
  if (boot.raw?.config) state.config = boot.raw.config;
  if (!boot.authenticated || !boot.user) {
    if (!state.config?.google_oauth_client_id && !state.config?.dev_bypass_enabled) {
      await loadPublicConfig();
    }
    showAuthGate();
    return false;
  }

  const raw = boot.raw || {};
  state.user = boot.user;
  reviewQueue.setUserScope(state.user?.id);
  await reviewQueue.claimUnowned(state.user.email);
  state.profile = raw.profile || null;
  state.profiles = raw.profiles || [];
  state.presets = raw.presets || [];
  state.suite = boot.suite || raw.suite || null;
  state.capabilities = boot.capabilities || raw.capabilities || {};

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  syncProfileChrome();
  $("suite-menu")?.setSuite?.(state.suite || {}, state.user);

  if (_advisorDrawer?.isOpen()) {
    loadTutorThreads();
  }

  applyHashState({ resetDefaults: false });
  await Promise.all([loadReviewQueue(), refreshOfflineBadge()]);
  syncPendingReviews();
  return true;
}

async function init() {
  syncTimezoneCookie();
  let lastSeenLocalDate = localPlainDateIso();
  let lastSeenTz = detectClientTimezone();
  const handleRollover = () => {
    if (document.visibilityState && document.visibilityState !== "visible") return;
    const nowTz = syncTimezoneCookie();
    const nowDate = localPlainDateIso();
    if (nowTz !== lastSeenTz || nowDate !== lastSeenLocalDate) {
      lastSeenTz = nowTz;
      lastSeenLocalDate = nowDate;
      if (state.user) {
        syncProfileChrome();
        loadReviewQueue().catch(() => undefined);
      }
    }
  };
  document.addEventListener("visibilitychange", handleRollover);
  window.addEventListener("pageshow", handleRollover);

  // Initialize shared Makita Battery UI controllers
  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    storageKey: "language.advisorWidthPx",
    minPx: 340,
    defaultWidth: 480,
  });

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: "language.advisorOpen",
    onOpen: () => loadTutorThreads(),
  });

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  _chatComposer = initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (value) => {
      if (String(value || "").trim()) sendTutorMessage(value);
    },
  });

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd", "."], description: "Toggle AI Tutor" },
      { keys: ["A"], description: "Toggle AI Tutor" },
      { keys: ["1", "4"], description: "Switch tabs (or rate flipped card)" },
      { keys: ["Space"], description: "Reveal flashcard answer" },
      { keys: ["?"], description: "Show keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer, popover, or dialog" },
    ],
  });

  initAutofillDialogs();
  wireEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }

  await loadPublicConfig();
  await bootAuthenticated();
}

init();
