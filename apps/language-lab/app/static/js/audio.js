import { formatModelLabel, scrollIntoViewSafe, showToast } from "toolbox-ui";
import { apiFetch, apiJson } from "./api.js";
import { INTELLIGIBILITY_META, actions, getDeckProfile, state } from "./state.js";

// ── Session TTS Blob Cache (avoids repeat fetches during Dual-Track replay) ──

/** @type {Map<string, string>} */
const _phraseBlobCache = new Map();
const _MAX_CACHED_PHRASES = 12;

function _cachePhraseUrl(key, url) {
  if (_phraseBlobCache.has(key)) {
    const old = _phraseBlobCache.get(key);
    _phraseBlobCache.delete(key);
    if (old && old !== url) URL.revokeObjectURL(old);
  }
  _phraseBlobCache.set(key, url);
  while (_phraseBlobCache.size > _MAX_CACHED_PHRASES) {
    const firstKey = _phraseBlobCache.keys().next().value;
    if (firstKey === undefined) break;
    const staleUrl = _phraseBlobCache.get(firstKey);
    _phraseBlobCache.delete(firstKey);
    if (staleUrl) URL.revokeObjectURL(staleUrl);
  }
}

export function clearPhraseAudioCache() {
  for (const url of _phraseBlobCache.values()) {
    URL.revokeObjectURL(url);
  }
  _phraseBlobCache.clear();
}

// ── Audio Playback (Cached Native TTS & Dual-Track A/B Booth) ────────────────

export function stopActiveAudio() {
  if (typeof state.activeAudioCleanup === "function") {
    const fn = state.activeAudioCleanup;
    state.activeAudioCleanup = null;
    try {
      fn();
    } catch {
      // ignore audio cleanup error
    }
  }
  if (state.activeAudio) {
    try {
      state.activeAudio.pause();
      state.activeAudio.src = "";
    } catch {
      // ignore
    }
    state.activeAudio = null;
  }
}

/**
 * Play an already-resolved audio URL (or object URL) with compositor-friendly progress reporting.
 * @param {string} srcUrl
 * @param {{
 *   revokeOnStop?: boolean,
 *   onProgress?: ((ratio: number) => void) | null,
 *   onDone?: (() => void) | null,
 *   isCancelled?: (() => boolean) | null,
 * }} [opts]
 * @returns {Promise<void>}
 */
function playResolvedAudioUrl(
  srcUrl,
  { revokeOnStop = false, onProgress = null, onDone = null, isCancelled = null } = {},
) {
  return new Promise((resolve, reject) => {
    const audio = new Audio(srcUrl);
    state.activeAudio = audio;
    let settled = false;

    const cleanup = (didCancel = false) => {
      if (settled) return;
      settled = true;
      audio.removeEventListener("timeupdate", onTimeUpdate);
      audio.removeEventListener("ended", onEnded);
      audio.removeEventListener("error", onError);
      try {
        audio.pause();
        audio.src = "";
      } catch {
        // ignore
      }
      if (state.activeAudio === audio) state.activeAudio = null;
      if (revokeOnStop && srcUrl.startsWith("blob:")) {
        URL.revokeObjectURL(srcUrl);
      }
      onProgress?.(0);
      onDone?.();
      if (didCancel) resolve();
    };

    const onTimeUpdate = () => {
      if (isCancelled?.()) {
        cleanup(true);
        return;
      }
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        onProgress?.(Math.max(0, Math.min(1, audio.currentTime / audio.duration)));
      }
    };

    const onEnded = () => {
      onProgress?.(1);
      cleanup(false);
      resolve();
    };

    const onError = () => {
      cleanup(false);
      reject(new Error("Could not decode audio clip."));
    };

    audio.addEventListener("timeupdate", onTimeUpdate);
    audio.addEventListener("ended", onEnded);
    audio.addEventListener("error", onError);

    const prevCleanup = state.activeAudioCleanup;
    state.activeAudioCleanup = () => {
      prevCleanup?.();
      cleanup(true);
    };

    audio.play().catch((err) => {
      cleanup(false);
      reject(err);
    });
  });
}

export async function fetchPhraseAudioUrl(text, voiceDialect, speed = "normal") {
  const cleanText = String(text || "").trim();
  const cleanDialect = String(voiceDialect || "es-MX").trim() || "es-MX";
  const cleanSpeed = speed === "slow" ? "slow" : "normal";
  const cacheKey = `${cleanDialect}|${cleanSpeed}|${cleanText}`;
  const cached = _phraseBlobCache.get(cacheKey);
  if (cached) return cached;

  const resp = await apiFetch("/api/tts/phrase", {
    method: "POST",
    body: JSON.stringify({ text: cleanText, voice_dialect: cleanDialect, speed: cleanSpeed }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.detail || `TTS error (${resp.status})`);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  _cachePhraseUrl(cacheKey, url);
  return url;
}

export async function playCardAudio(
  cardId,
  speed = "normal",
  btn = null,
  { onProgress = null, onStatus = null, onEnd = null } = {},
) {
  stopActiveAudio();
  const labelSpan = btn?.querySelector("span") || btn;
  const orig = labelSpan ? labelSpan.textContent : "";
  if (btn) btn.disabled = true;
  if (labelSpan) labelSpan.textContent = "Loading...";
  onStatus?.("Loading audio...");

  let cancelled = false;
  state.activeAudioCleanup = () => {
    cancelled = true;
    onProgress?.(0);
    onEnd?.();
  };

  try {
    const resp = await apiFetch(
      `/api/tts/card/${encodeURIComponent(cardId)}?speed=${encodeURIComponent(speed)}`,
    );
    if (cancelled) return;
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `TTS error (${resp.status})`);
    }
    const blob = await resp.blob();
    if (cancelled) return;
    const blobUrl = URL.createObjectURL(blob);
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
    onStatus?.(speed === "slow" ? "Playing 0.75×..." : "Playing native...");
    await playResolvedAudioUrl(blobUrl, {
      revokeOnStop: true,
      onProgress,
      onDone: () => onEnd?.(),
      isCancelled: () => cancelled,
    });
  } catch (err) {
    if (!cancelled) {
      showToast(`Could not play native audio: ${err.message || "check GEMINI_API_KEY"}`, {
        tone: "danger",
      });
    }
  } finally {
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
  }
}

export async function playPhraseAudio(
  text,
  voiceDialect,
  speed = "normal",
  btn = null,
  { onProgress = null, onEnd = null } = {},
) {
  stopActiveAudio();
  const labelSpan = btn?.querySelector("span") || btn;
  const orig = labelSpan ? labelSpan.textContent : "";
  if (btn) btn.disabled = true;
  if (labelSpan) labelSpan.textContent = "Loading...";

  let cancelled = false;
  state.activeAudioCleanup = () => {
    cancelled = true;
    onProgress?.(0);
    onEnd?.();
  };

  try {
    const url = await fetchPhraseAudioUrl(text, voiceDialect, speed);
    if (cancelled) return;
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
    await playResolvedAudioUrl(url, {
      revokeOnStop: false,
      onProgress,
      onDone: () => onEnd?.(),
      isCancelled: () => cancelled,
    });
  } catch (err) {
    if (!cancelled) {
      showToast(err.message || "Could not synthesize audio.", { tone: "danger" });
    }
  } finally {
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
  }
}

/**
 * Play a saved user recording URL, distinguishing HTTP 404 (30-day audio expiry) cleanly.
 * @param {string} audioUrl
 * @param {{
 *   onProgress?: ((ratio: number) => void) | null,
 *   onExpired?: (() => void) | null,
 *   onDone?: (() => void) | null,
 *   btn?: HTMLButtonElement | null,
 * }} [opts]
 * @returns {Promise<"played" | "expired" | "cancelled" | "error">}
 */
export async function playRecordingUrl(
  audioUrl,
  { onProgress = null, onExpired = null, onDone = null, btn = null } = {},
) {
  stopActiveAudio();
  if (!audioUrl) {
    onExpired?.();
    return "expired";
  }
  const labelSpan = btn?.querySelector("span") || btn;
  const orig = labelSpan ? labelSpan.textContent : "";
  if (btn) btn.disabled = true;
  if (labelSpan) labelSpan.textContent = "Loading...";

  let cancelled = false;
  state.activeAudioCleanup = () => {
    cancelled = true;
    onProgress?.(0);
    onDone?.();
  };

  try {
    const resp = await apiFetch(audioUrl, { method: "GET" });
    if (cancelled) return "cancelled";
    if (resp.status === 404) {
      onExpired?.();
      onDone?.();
      return "expired";
    }
    if (!resp.ok) {
      throw new Error(`Could not load recording (${resp.status})`);
    }
    const blob = await resp.blob();
    if (cancelled) return "cancelled";
    const blobUrl = URL.createObjectURL(blob);
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
    await playResolvedAudioUrl(blobUrl, {
      revokeOnStop: true,
      onProgress,
      onDone,
      isCancelled: () => cancelled,
    });
    return cancelled ? "cancelled" : "played";
  } catch (err) {
    if (!cancelled) {
      showToast(err.message || "Could not replay recording.", { tone: "danger" });
      onDone?.();
    }
    return cancelled ? "cancelled" : "error";
  } finally {
    if (btn) btn.disabled = false;
    if (labelSpan) labelSpan.textContent = orig;
  }
}

/**
 * Cassette-style sequential Dual-Track playback: Track A (Native Model) -> 450ms gap -> Track B (Learner Take).
 * @param {{
 *   targetText: string,
 *   voiceDialect: string,
 *   recordingUrl: string,
 *   gapMs?: number,
 *   onPhase?: ((phase: "loading" | "track-a" | "gap" | "track-b" | "idle", message: string) => void) | null,
 *   onProgressA?: ((ratio: number) => void) | null,
 *   onProgressB?: ((ratio: number) => void) | null,
 *   onExpired?: (() => void) | null,
 * }} opts
 * @returns {Promise<void>}
 */
export async function playDualTrackCompare({
  targetText,
  voiceDialect,
  recordingUrl,
  gapMs = 450,
  onPhase = null,
  onProgressA = null,
  onProgressB = null,
  onExpired = null,
}) {
  stopActiveAudio();
  let cancelled = false;
  /** @type {number | null} */
  let gapTimer = null;
  /** @type {(() => void) | null} */
  let resolveGap = null;

  const setCleanup = () => {
    state.activeAudioCleanup = () => {
      cancelled = true;
      if (gapTimer !== null) {
        window.clearTimeout(gapTimer);
        gapTimer = null;
      }
      if (resolveGap) {
        const fn = resolveGap;
        resolveGap = null;
        fn();
      }
      onProgressA?.(0);
      onProgressB?.(0);
      onPhase?.("idle", "Ready · 0.45s gap between tracks");
    };
  };
  setCleanup();

  try {
    onPhase?.("loading", "Loading Track A & Track B...");
    const [nativeUrl, recResp] = await Promise.all([
      fetchPhraseAudioUrl(targetText, voiceDialect, "normal"),
      apiFetch(recordingUrl, { method: "GET" }),
    ]);
    if (cancelled) return;

    if (recResp.status === 404) {
      onExpired?.();
      onPhase?.("idle", "Recording expired (30-day retention)");
      // Still play Track A native model cleanly so the tap isn't wasted
      onPhase?.("track-a", `Track A: Native Model (${voiceDialect})...`);
      await playResolvedAudioUrl(nativeUrl, {
        revokeOnStop: false,
        onProgress: onProgressA,
        isCancelled: () => cancelled,
      });
      if (!cancelled) {
        onProgressA?.(0);
        onPhase?.("idle", "Recording expired — native model available");
      }
      return;
    }
    if (!recResp.ok) {
      throw new Error(`Could not load recording (${recResp.status})`);
    }
    const recBlob = await recResp.blob();
    if (cancelled) return;
    const recBlobUrl = URL.createObjectURL(recBlob);

    try {
      // Track A: Native Model
      onPhase?.("track-a", `Track A: Native Model (${voiceDialect})...`);
      await playResolvedAudioUrl(nativeUrl, {
        revokeOnStop: false,
        onProgress: onProgressA,
        isCancelled: () => cancelled,
      });
      if (cancelled) return;

      // 450ms Listening Gap
      setCleanup();
      onProgressA?.(1);
      onPhase?.("gap", "0.45s gap — listen for rhythm & vowels...");
      await /** @type {Promise<void>} */ (
        new Promise((resolve) => {
          resolveGap = () => resolve();
          gapTimer = window.setTimeout(() => {
            gapTimer = null;
            resolveGap = null;
            resolve();
          }, gapMs);
        })
      );
      if (cancelled) return;

      // Track B: Learner Take
      onPhase?.("track-b", "Track B: Your Take...");
      await playResolvedAudioUrl(recBlobUrl, {
        revokeOnStop: false,
        onProgress: onProgressB,
        isCancelled: () => cancelled,
      });
    } finally {
      URL.revokeObjectURL(recBlobUrl);
    }

    if (!cancelled) {
      onProgressA?.(0);
      onProgressB?.(0);
      onPhase?.("idle", "Ready · 0.45s gap between tracks");
    }
  } catch (err) {
    if (!cancelled) {
      onProgressA?.(0);
      onProgressB?.(0);
      onPhase?.("idle", "Ready · 0.45s gap between tracks");
      showToast(err.message || "Could not play dual-track comparison.", { tone: "danger" });
    }
  }
}

// ── Cross-Platform Mobile Audio Recorder ─────────────────────────────────────

export function pickRecorderMime() {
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

export function cancelRecording() {
  if (typeof state.recorderCancel === "function") {
    const fn = state.recorderCancel;
    state.recorderCancel = null;
    fn();
  }
}

export async function toggleRecording({ key = "default", onStart, onTick, onStop, onCancel, onError }) {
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
  actions.stopVideoLoop?.();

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

export async function evaluateAudioBlob({
  blob,
  mimeType,
  durationSec,
  promptText = "",
  targetText = "",
  cardId = "",
  videoId = "",
  drillId = "",
  profileId = "",
}) {
  const fd = new FormData();
  const ext = mimeType.includes("mp4") ? "m4a" : "webm";
  fd.append("audio", blob, `speech.${ext}`);
  fd.append("prompt_text", promptText);
  fd.append("target_text", targetText);
  fd.append("card_id", cardId);
  fd.append("video_id", videoId);
  fd.append("drill_id", drillId);
  const targetProfId =
    profileId || (cardId ? getDeckProfile()?.id || state.profile?.id || "" : state.profile?.id || "");
  if (targetProfId) fd.append("profile_id", targetProfId);
  fd.append("duration_sec", String(durationSec.toFixed(2)));
  fd.append("mode", state.user?.accent_mode === "fast" ? "fast" : "deep");
  return apiJson("/api/speak/evaluate", { method: "POST", body: fd });
}

// ── Blurry Span Matching & Dual-Track Feedback Booth Renderer ────────────────

function _matchSpanToFixIndex(spanText, fixes, fallbackIndex) {
  if (!Array.isArray(fixes) || !fixes.length) return -1;
  const words = String(spanText || "")
    .toLowerCase()
    .split(/[^a-z0-9\u00c0-\u024f]+/)
    .filter((w) => w.length >= 2);
  let bestIdx = -1;
  let bestScore = 0;
  for (let i = 0; i < fixes.length; i += 1) {
    const f = fixes[i] || {};
    const hay = `${f.sound || ""} ${f.what_happened || ""} ${f.how_to_fix || ""}`.toLowerCase();
    let score = 0;
    for (const w of words) {
      if (hay.includes(w)) score += 1;
    }
    if (score > bestScore) {
      bestScore = score;
      bestIdx = i;
    }
  }
  return bestIdx >= 0 ? bestIdx : fallbackIndex % fixes.length;
}

/**
 * Split `blindHeard` into plain text and highlighted blurry span segments without innerHTML.
 * @param {string} blindHeard
 * @param {readonly string[]} ambiguousSpans
 * @param {readonly Record<string, any>[]} fixes
 * @returns {{
 *   segments: Array<{ text: string, blurry: boolean, fixIndex: number, spanIndex: number }>,
 *   unmatchedSpans: Array<{ text: string, fixIndex: number, spanIndex: number }>,
 * }}
 */
export function buildHighlightedBlindSegments(blindHeard, ambiguousSpans, fixes) {
  const source = String(blindHeard || "");
  const spans = Array.isArray(ambiguousSpans)
    ? ambiguousSpans.map((s) => String(s || "").trim()).filter(Boolean)
    : [];
  if (!source || !spans.length) {
    return {
      segments: source ? [{ text: source, blurry: false, fixIndex: -1, spanIndex: -1 }] : [],
      unmatchedSpans: [],
    };
  }

  const lower = source.toLowerCase();
  /** @type {Array<{ start: number, end: number, fixIndex: number, spanIndex: number }>} */
  const matches = [];
  /** @type {Array<{ text: string, fixIndex: number, spanIndex: number }>} */
  const unmatchedSpans = [];

  spans.forEach((rawSpan, spanIndex) => {
    const needle = rawSpan.replace(/^[“"«']+|[”"»']+$/g, "").trim();
    if (!needle) return;
    const fixIndex = _matchSpanToFixIndex(needle, fixes, spanIndex);
    const needleLow = needle.toLowerCase();
    let searchFrom = 0;
    let placed = false;
    while (searchFrom < lower.length) {
      const idx = lower.indexOf(needleLow, searchFrom);
      if (idx < 0) break;
      const end = idx + needleLow.length;
      const overlaps = matches.some((m) => idx < m.end && end > m.start);
      if (!overlaps) {
        matches.push({ start: idx, end, fixIndex, spanIndex });
        placed = true;
        break;
      }
      searchFrom = idx + 1;
    }
    if (!placed) {
      unmatchedSpans.push({ text: needle, fixIndex, spanIndex });
    }
  });

  matches.sort((a, b) => a.start - b.start);
  /** @type {Array<{ text: string, blurry: boolean, fixIndex: number, spanIndex: number }>} */
  const segments = [];
  let cursor = 0;
  for (const m of matches) {
    if (m.start > cursor) {
      segments.push({ text: source.slice(cursor, m.start), blurry: false, fixIndex: -1, spanIndex: -1 });
    }
    segments.push({
      text: source.slice(m.start, m.end),
      blurry: true,
      fixIndex: m.fixIndex,
      spanIndex: m.spanIndex,
    });
    cursor = m.end;
  }
  if (cursor < source.length) {
    segments.push({ text: source.slice(cursor), blurry: false, fixIndex: -1, spanIndex: -1 });
  }
  return { segments, unmatchedSpans };
}

/**
 * Append highlighted blind-heard text & interactive blurry span buttons to a parent container.
 * @param {HTMLElement} parent
 * @param {string} blindHeard
 * @param {readonly string[]} ambiguousSpans
 * @param {readonly Record<string, any>[]} fixes
 * @param {((fixIndex: number, btn: HTMLButtonElement) => void) | null} [onSelectFix]
 */
export function appendBlindTranscript(parent, blindHeard, ambiguousSpans, fixes, onSelectFix = null) {
  const { segments, unmatchedSpans } = buildHighlightedBlindSegments(blindHeard, ambiguousSpans, fixes);
  const txt = document.createElement("div");
  txt.append(document.createTextNode("“"));
  for (const seg of segments) {
    if (!seg.blurry) {
      txt.append(document.createTextNode(seg.text));
      continue;
    }
    const spanBtn = document.createElement("button");
    spanBtn.type = "button";
    spanBtn.className = "span-blurry";
    spanBtn.dataset.fixIndex = String(seg.fixIndex);
    spanBtn.textContent = seg.text;
    spanBtn.title = seg.fixIndex >= 0 ? "Tap to highlight the matching pronunciation fix" : "Blurry acoustic span";
    spanBtn.addEventListener("click", () => onSelectFix?.(seg.fixIndex, spanBtn));
    txt.append(spanBtn);
  }
  txt.append(document.createTextNode("”"));
  parent.append(txt);

  if (unmatchedSpans.length) {
    const extraRow = document.createElement("div");
    extraRow.className = "blurry-spans-fallback";
    const lbl = document.createElement("span");
    lbl.className = "muted tiny";
    lbl.textContent = "Blurry spans:";
    extraRow.append(lbl);
    for (const item of unmatchedSpans) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "span-blurry";
      chip.dataset.fixIndex = String(item.fixIndex);
      chip.textContent = item.text;
      chip.addEventListener("click", () => onSelectFix?.(item.fixIndex, chip));
      extraRow.append(chip);
    }
    parent.append(extraRow);
  }
}

export function renderFeedbackCard(
  container,
  result,
  { targetText = "", voiceDialect = "", takeLabel = "My Take", onAudioExpired = null } = {},
) {
  container.replaceChildren();
  container.hidden = false;
  const attempt = result.attempt || result;
  const meta = INTELLIGIBILITY_META[attempt.intelligibility] || INTELLIGIBILITY_META.understood_with_accent;
  const spans = Array.isArray(attempt.ambiguous_spans) ? attempt.ambiguous_spans.filter(Boolean) : [];
  const fixes = Array.isArray(attempt.fixes) ? attempt.fixes : [];

  const card = document.createElement("div");
  card.className = "feedback-card";

  // Header: Intelligibility badge + blurry spans count + model tier
  const head = document.createElement("div");
  head.className = "row-between";
  const headLeft = document.createElement("div");
  headLeft.className = "row-inline wrap";
  const badge = document.createElement("span");
  badge.className = `pill ${meta.cls}`;
  badge.textContent = meta.label;
  headLeft.append(badge);

  if (spans.length > 0) {
    const spanBadge = document.createElement("span");
    spanBadge.className = "pill pill-warn num";
    spanBadge.textContent = `${spans.length} blurry span${spans.length === 1 ? "" : "s"}`;
    headLeft.append(spanBadge);
  } else if (attempt.eval_mode !== "fast" && attempt.intelligibility === "clear_natural") {
    const cleanBadge = document.createElement("span");
    cleanBadge.className = "badge";
    cleanBadge.textContent = "0 blurry spans";
    headLeft.append(cleanBadge);
  }

  const modelMeta = document.createElement("span");
  modelMeta.className = "muted tiny";
  const modeLabel = attempt.eval_mode === "fast" ? "Fast" : "Detailed 2-Pass";
  const tierLabel = attempt.model_used ? formatModelLabel(attempt.model_used) : "";
  modelMeta.textContent = tierLabel ? `${modeLabel} · ${tierLabel}` : modeLabel;
  head.append(headLeft, modelMeta);
  card.append(head);

  if (attempt.headline) {
    const hl = document.createElement("strong");
    hl.textContent = attempt.headline;
    card.append(hl);
  }

  /** @type {HTMLElement[]} */
  const fixEls = [];
  let activeFixIdx = -1;

  const toggleFocusFix = (fixIndex, clickedBtn) => {
    const isSame = activeFixIdx === fixIndex && clickedBtn.classList.contains("active");
    activeFixIdx = isSame ? -1 : fixIndex;
    for (const b of card.querySelectorAll(".span-blurry")) {
      b.classList.toggle("active", !isSame && b === clickedBtn);
    }
    fixEls.forEach((el, idx) => {
      el.classList.toggle("focused", activeFixIdx >= 0 && idx === activeFixIdx);
    });
    if (activeFixIdx >= 0 && fixEls[activeFixIdx]) {
      scrollIntoViewSafe(fixEls[activeFixIdx], { block: "nearest" });
    }
  };

  if (attempt.blind_heard) {
    const box = document.createElement("div");
    box.className = "blind-heard-box";
    const lbl = document.createElement("div");
    lbl.className = "muted tiny";
    lbl.textContent =
      spans.length && fixes.length
        ? "Blind native-ear hearing (tap a highlighted span to focus its fix):"
        : "Blind native-ear hearing (before seeing your script):";
    box.append(lbl);
    appendBlindTranscript(box, attempt.blind_heard, spans, fixes, toggleFocusFix);
    card.append(box);
  }

  // Dual-Track A/B Comparison Booth (Track A Native Model -> Track B Learner Take)
  const refPhrase = String(targetText || attempt.target_text || attempt.natural_alt || "").trim();
  const dialect = voiceDialect || state.profile?.spoken_dialect || "es-MX";
  const isAudioExpired =
    attempt.audio_expired === true ||
    (Boolean(attempt.audio_filename) && attempt.audio_available === false);
  let recordingUrl = isAudioExpired
    ? ""
    : String(
        result.audio_url ||
          attempt.audio_url ||
          (attempt.audio_filename
            ? `/api/speak/recording/${encodeURIComponent(attempt.audio_filename)}`
            : ""),
      ).trim();

  if (refPhrase || recordingUrl || isAudioExpired) {
    const deck = document.createElement("div");
    deck.className = "dual-track-deck";

    const ctrlRow = document.createElement("div");
    ctrlRow.className = "row-between";
    const btnGroup = document.createElement("div");
    btnGroup.className = "row-inline wrap";

    const statusEl = document.createElement("span");
    statusEl.className = "muted tiny num";
    statusEl.textContent =
      refPhrase && recordingUrl
        ? "Ready · 0.45s gap between tracks"
        : isAudioExpired
          ? "Recording expired (30-day retention)"
          : "Ready";

    const laneA = document.createElement("div");
    laneA.className = "track-lane";
    const lblA = document.createElement("span");
    lblA.className = "track-lbl muted";
    lblA.textContent = "Track A · Native";
    const progA = document.createElement("div");
    progA.className = "tb-progress";
    const fillA = document.createElement("span");
    fillA.className = "tb-progress-fill";
    progA.append(fillA);
    const metaA = document.createElement("span");
    metaA.className = "muted tiny num";
    metaA.textContent = dialect;
    laneA.append(lblA, progA, metaA);

    const laneB = document.createElement("div");
    laneB.className = "track-lane lane-user";
    const lblB = document.createElement("span");
    lblB.className = "track-lbl muted";
    lblB.textContent = `Track B · ${takeLabel}`;
    const progB = document.createElement("div");
    progB.className = "tb-progress";
    const fillB = document.createElement("span");
    fillB.className = "tb-progress-fill";
    progB.append(fillB);
    const metaB = document.createElement("span");
    metaB.className = "muted tiny num";
    const durVal = Number(attempt.duration_sec || 0);
    metaB.textContent = recordingUrl
      ? durVal > 0
        ? `${durVal.toFixed(1)}s`
        : "Saved"
      : "Expired (30d)";
    laneB.append(lblB, progB, metaB);

    const setProgressA = (ratio) => fillA.style.setProperty("--progress", String(ratio));
    const setProgressB = (ratio) => fillB.style.setProperty("--progress", String(ratio));

    const expiredNotice = document.createElement("span");
    expiredNotice.className = "audio-expired-note";
    expiredNotice.textContent = refPhrase
      ? "Recording expired after 30 days — native model still available."
      : "Recording expired after 30 days — transcript and fixes preserved.";
    expiredNotice.hidden = !isAudioExpired;

    /** @type {HTMLButtonElement | null} */
    let compareBtn = null;
    /** @type {HTMLButtonElement | null} */
    let selfBtn = null;

    const markExpired = () => {
      recordingUrl = "";
      if (compareBtn) compareBtn.hidden = true;
      if (selfBtn) selfBtn.hidden = true;
      expiredNotice.hidden = false;
      metaB.textContent = "Expired (30d)";
      statusEl.textContent = "Recording expired (30-day retention)";
      laneB.classList.remove("active-lane");
      setProgressB(0);
      onAudioExpired?.();
    };

    const stopBtn = document.createElement("button");
    stopBtn.type = "button";
    stopBtn.className = "btn btn-ghost btn-sm";
    stopBtn.hidden = true;
    const stSpan = document.createElement("span");
    stSpan.textContent = "Stop";
    stopBtn.append(stSpan);
    stopBtn.addEventListener("click", () => {
      stopActiveAudio();
      stopBtn.hidden = true;
      laneA.classList.remove("active-lane");
      laneB.classList.remove("active-lane");
    });

    if (refPhrase && recordingUrl) {
      compareBtn = document.createElement("button");
      compareBtn.type = "button";
      compareBtn.className = "btn btn-primary btn-sm";
      const cmpSpan = document.createElement("span");
      cmpSpan.textContent = `Compare (Model → ${takeLabel === "My Take" ? "Me" : takeLabel})`;
      compareBtn.append(cmpSpan);
      compareBtn.addEventListener("click", async () => {
        if (!recordingUrl) {
          markExpired();
          return;
        }
        stopBtn.hidden = false;
        await playDualTrackCompare({
          targetText: refPhrase,
          voiceDialect: dialect,
          recordingUrl,
          onPhase: (phase, msg) => {
            statusEl.textContent = msg;
            laneA.classList.toggle("active-lane", phase === "track-a");
            laneB.classList.toggle("active-lane", phase === "track-b");
            if (phase === "idle") stopBtn.hidden = true;
          },
          onProgressA: setProgressA,
          onProgressB: setProgressB,
          onExpired: markExpired,
        });
      });
      btnGroup.append(compareBtn);
    }

    if (refPhrase) {
      const nativeBtn = document.createElement("button");
      nativeBtn.type = "button";
      nativeBtn.className = "btn btn-secondary btn-sm";
      const nSpan = document.createElement("span");
      nSpan.textContent = "Native";
      nativeBtn.append(nSpan);
      nativeBtn.addEventListener("click", async () => {
        stopBtn.hidden = false;
        laneA.classList.add("active-lane");
        laneB.classList.remove("active-lane");
        statusEl.textContent = `Track A: Native Model (${dialect})...`;
        await playPhraseAudio(refPhrase, dialect, "normal", nativeBtn, {
          onProgress: setProgressA,
          onEnd: () => {
            laneA.classList.remove("active-lane");
            stopBtn.hidden = true;
            statusEl.textContent = recordingUrl
              ? "Ready · 0.45s gap between tracks"
              : "Ready";
          },
        });
      });

      const slowBtn = document.createElement("button");
      slowBtn.type = "button";
      slowBtn.className = "btn btn-secondary btn-sm";
      const sSpan = document.createElement("span");
      sSpan.textContent = "Slow";
      slowBtn.append(sSpan);
      slowBtn.addEventListener("click", async () => {
        stopBtn.hidden = false;
        laneA.classList.add("active-lane");
        laneB.classList.remove("active-lane");
        statusEl.textContent = `Track A: Slow Native (${dialect})...`;
        await playPhraseAudio(refPhrase, dialect, "slow", slowBtn, {
          onProgress: setProgressA,
          onEnd: () => {
            laneA.classList.remove("active-lane");
            stopBtn.hidden = true;
            statusEl.textContent = recordingUrl
              ? "Ready · 0.45s gap between tracks"
              : "Ready";
          },
        });
      });

      btnGroup.append(nativeBtn, slowBtn);
    }

    if (recordingUrl) {
      selfBtn = document.createElement("button");
      selfBtn.type = "button";
      selfBtn.className = "btn btn-secondary btn-sm";
      const bSpan = document.createElement("span");
      bSpan.textContent = takeLabel;
      selfBtn.append(bSpan);
      selfBtn.addEventListener("click", async () => {
        if (!recordingUrl) {
          markExpired();
          return;
        }
        stopBtn.hidden = false;
        laneA.classList.remove("active-lane");
        laneB.classList.add("active-lane");
        statusEl.textContent = `Track B: ${takeLabel}...`;
        await playRecordingUrl(recordingUrl, {
          btn: selfBtn,
          onProgress: setProgressB,
          onExpired: markExpired,
          onDone: () => {
            laneB.classList.remove("active-lane");
            stopBtn.hidden = true;
            if (recordingUrl) {
              statusEl.textContent = refPhrase
                ? "Ready · 0.45s gap between tracks"
                : "Ready";
            }
          },
        });
      });
      btnGroup.append(selfBtn);
    }

    btnGroup.append(stopBtn);
    ctrlRow.append(btnGroup, statusEl);
    deck.append(ctrlRow);
    if (refPhrase) deck.append(laneA);
    if (recordingUrl || isAudioExpired) deck.append(laneB);
    deck.append(expiredNotice);
    card.append(deck);
  }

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
      fixEls.push(item);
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

  container.append(card);
}
