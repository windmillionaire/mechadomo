import { formatModelLabel, showToast } from "toolbox-ui";
import { apiFetch, apiJson } from "./api.js";
import { INTELLIGIBILITY_META, actions, getDeckProfile, state } from "./state.js";

// ── Audio Playback (Cached Native TTS) ───────────────────────────────────────

export function stopActiveAudio() {
  if (state.activeAudio) {
    state.activeAudio.pause();
    state.activeAudio.src = "";
    state.activeAudio = null;
  }
}

export async function playCardAudio(cardId, speed = "normal", btn = null) {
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

export async function playPhraseAudio(text, voiceDialect, speed = "normal", btn = null) {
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
}) {
  const fd = new FormData();
  const ext = mimeType.includes("mp4") ? "m4a" : "webm";
  fd.append("audio", blob, `speech.${ext}`);
  fd.append("prompt_text", promptText);
  fd.append("target_text", targetText);
  fd.append("card_id", cardId);
  fd.append("video_id", videoId);
  fd.append("drill_id", drillId);
  const targetProfId = cardId ? getDeckProfile()?.id || state.profile?.id || "" : state.profile?.id || "";
  if (targetProfId) fd.append("profile_id", targetProfId);
  fd.append("duration_sec", String(durationSec.toFixed(2)));
  fd.append("mode", state.user?.accent_mode === "fast" ? "fast" : "deep");
  return apiJson("/api/speak/evaluate", { method: "POST", body: fd });
}

export function renderFeedbackCard(container, result, { targetText = "", voiceDialect = "" } = {}) {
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
  const modeLabel = attempt.eval_mode === "fast" ? "Fast" : "Detailed 2-Pass";
  const tierLabel = attempt.model_used ? formatModelLabel(attempt.model_used) : "";
  modelMeta.textContent = tierLabel ? `${modeLabel} · ${tierLabel}` : modeLabel;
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
