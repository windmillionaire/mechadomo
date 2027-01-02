import {
  createCardActions,
  createQueryEpoch,
  openRememberDialog,
  scrollIntoViewSafe,
  showToast,
  showUndoToast,
  swapPanel,
  tbIcon,
} from "toolbox-ui";
import { apiJson, memoryApiFetch } from "../api.js";
import { cancelRecording, evaluateAudioBlob, renderFeedbackCard, toggleRecording } from "../audio.js";
import { $, formatDuration, setBtnLoading } from "../dom.js";
import { actions, getActiveProfile, state } from "../state.js";

// ── TAB 2: WATCH (Curated YouTube Immersion & A-B Loop Shadowing) ────────────

const videosEpoch = createQueryEpoch();

export const WATCH_PLAYBACK_RATES = [0.75, 0.85, 1];
export const WATCH_GAP_MODES = ["off", "2", "4", "auto"];

export function formatClipTime(sec) {
  const clean = Math.max(0, Math.round((Number(sec) || 0) * 10) / 10);
  const whole = Math.floor(clean);
  const frac = Math.round((clean - whole) * 10);
  const m = Math.floor(whole / 60);
  const s = whole % 60;
  const base = `${m}:${String(s).padStart(2, "0")}`;
  return frac > 0 ? `${base}.${frac}` : base;
}

export function computeSpeakGapMs(gapMode, startSec, endSec) {
  const mode = String(gapMode ?? "off").trim().toLowerCase();
  if (!mode || mode === "off" || mode === "0") return 0;
  if (mode === "auto") {
    const clipLen = Math.max(0, (Number(endSec) || 0) - (Number(startSec) || 0));
    const sec = Math.min(8, Math.max(2, clipLen || 3));
    return Math.round(sec * 1000);
  }
  const numeric = Number(mode);
  if (Number.isFinite(numeric) && numeric > 0) {
    return Math.round(Math.min(12, Math.max(0.5, numeric)) * 1000);
  }
  return 0;
}

export function nudgeLoopBounds(startSec, endSec, { edge = "start", delta = 0, maxDuration = 0, minSpan = 1 } = {}) {
  const round1 = (v) => Math.round(v * 10) / 10;
  const curStart = Math.max(0, round1(Number(startSec) || 0));
  const curEnd = Math.max(round1(curStart + minSpan), round1(Number(endSec) || curStart + 5));
  const step = Number(delta) || 0;
  let nextStart = curStart;
  let nextEnd = curEnd;
  if (edge === "start") {
    nextStart = Math.max(0, round1(curStart + step));
    nextStart = Math.min(nextStart, Math.max(0, round1(curEnd - minSpan)));
  } else if (edge === "end") {
    nextEnd = round1(curEnd + step);
    if (Number(maxDuration) > 0) {
      nextEnd = Math.min(nextEnd, round1(Number(maxDuration)));
    }
    nextEnd = Math.max(round1(curStart + minSpan), nextEnd);
  }
  return {
    start_sec: nextStart,
    end_sec: nextEnd,
    changed: nextStart !== curStart || nextEnd !== curEnd,
  };
}

function applyWatchPlaybackRate(rate = state.loopPlaybackRate) {
  const clean = WATCH_PLAYBACK_RATES.includes(Number(rate)) ? Number(rate) : 1;
  state.loopPlaybackRate = clean;
  if (typeof state.ytPlayer?.setPlaybackRate === "function") {
    try {
      state.ytPlayer.setPlaybackRate(clean);
    } catch {
      // Ignore if player iframe is still initializing
    }
  }
  syncShadowConsoleUI();
}

function syncShadowConsoleUI() {
  const speedGroup = $("watch-speed-toggle");
  if (speedGroup) {
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (speedGroup.querySelectorAll("button[data-playback-rate]"))) {
      const rate = Number(btn.dataset.playbackRate || 1);
      btn.setAttribute("aria-pressed", String(rate === state.loopPlaybackRate));
    }
  }
  const gapGroup = $("watch-gap-toggle");
  if (gapGroup) {
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (gapGroup.querySelectorAll("button[data-loop-gap]"))) {
      const mode = btn.dataset.loopGap || "off";
      btn.setAttribute("aria-pressed", String(mode === state.loopGapMode));
    }
  }
}

function updateLoopReadouts() {
  const lp = state.loopPhrase;
  if (!lp) return;
  const startLabel = formatClipTime(lp.start_sec);
  const endLabel = formatClipTime(lp.end_sec);
  const startEl = $("loop-start-readout");
  const endEl = $("loop-end-readout");
  if (startEl) startEl.textContent = startLabel;
  if (endEl) endEl.textContent = endLabel;

  const statusEl = $("loop-status-text");
  if (!statusEl) return;
  if (state.loopGapEndsAt > 0) {
    const remSec = Math.max(0, (state.loopGapEndsAt - Date.now()) / 1000);
    statusEl.textContent = `Speak now · ${remSec.toFixed(1)}s — repeat aloud`;
    return;
  }
  const rateSuffix = state.loopPlaybackRate !== 1 ? ` · ${state.loopPlaybackRate}×` : "";
  const gapSuffix =
    state.loopGapMode === "off"
      ? ""
      : state.loopGapMode === "auto"
        ? " · auto gap"
        : ` · ${state.loopGapMode}s gap`;
  const labelPhrase = lp.phrase ? `: “${lp.phrase}”` : "";
  statusEl.textContent = `Looping ${startLabel}–${endLabel}${rateSuffix}${gapSuffix}${labelPhrase}`;
}

function clearSpeakGapVisuals() {
  state.loopGapEndsAt = 0;
  state.loopGapTotalMs = 0;
  const wrap = $("loop-gap-progress-wrap");
  if (wrap) wrap.hidden = true;
  const fill = $("loop-gap-progress-fill");
  if (fill) fill.style.setProperty("--progress", "0");
  const bar = $("loop-gap-progressbar");
  if (bar) bar.setAttribute("aria-valuenow", "0");
  const replayBtn = $("loop-replay-btn");
  if (replayBtn) replayBtn.hidden = true;
}

function resumeLoopFromStart(sessionId) {
  if (sessionId !== state.loopSessionId || !state.loopPhrase || !state.ytPlayer?.seekTo) return;
  clearSpeakGapVisuals();
  // Hold end-of-clip re-trigger briefly while the YouTube iframe processes the async seek
  state.loopSeekHoldUntil = Date.now() + 550;
  applyWatchPlaybackRate(state.loopPlaybackRate);
  state.ytPlayer.seekTo(state.loopPhrase.start_sec, true);
  state.ytPlayer.playVideo?.();
  updateLoopReadouts();
}

function enterSpeakGapPause(sessionId, gapMs) {
  if (sessionId !== state.loopSessionId || !state.loopPhrase) return;
  state.ytPlayer?.pauseVideo?.();
  state.loopGapTotalMs = gapMs;
  state.loopGapEndsAt = Date.now() + gapMs;
  const wrap = $("loop-gap-progress-wrap");
  if (wrap) wrap.hidden = false;
  const fill = $("loop-gap-progress-fill");
  if (fill) fill.style.setProperty("--progress", "1");
  const bar = $("loop-gap-progressbar");
  if (bar) bar.setAttribute("aria-valuenow", "100");
  const replayBtn = $("loop-replay-btn");
  if (replayBtn) replayBtn.hidden = false;
  updateLoopReadouts();
}

export function nudgeActiveLoop(edge, delta) {
  const lp = state.loopPhrase;
  if (!lp) return;
  const playerDur = typeof state.ytPlayer?.getDuration === "function" ? Number(state.ytPlayer.getDuration() || 0) : 0;
  const maxDuration = playerDur > 0 ? playerDur : Number(state.activeVideo?.duration_sec || 0);
  const next = nudgeLoopBounds(lp.start_sec, lp.end_sec, { edge, delta, maxDuration, minSpan: 1 });
  if (!next.changed) return;
  lp.start_sec = next.start_sec;
  lp.end_sec = next.end_sec;
  clearSpeakGapVisuals();
  updateLoopReadouts();
  if (state.ytPlayer?.seekTo) {
    const targetSec = edge === "start" ? lp.start_sec : Math.max(lp.start_sec, Math.round((lp.end_sec - 1.5) * 10) / 10);
    state.loopSeekHoldUntil = Date.now() + 550;
    applyWatchPlaybackRate(state.loopPlaybackRate);
    state.ytPlayer.seekTo(targetSec, true);
    state.ytPlayer.playVideo?.();
  }
}

function loadYouTubeIframeApi() {
  const win = /** @type {any} */ (window);
  if (win.YT?.Player) return Promise.resolve(win.YT);
  if (state.ytApiPromise) return state.ytApiPromise;
  state.ytApiPromise = new Promise((resolve) => {
    const prev = win.onYouTubeIframeAPIReady;
    win.onYouTubeIframeAPIReady = () => {
      prev?.();
      resolve(win.YT);
    };
    const tag = document.createElement("script");
    tag.src = "https://www.youtube.com/iframe_api";
    tag.async = true;
    document.head.append(tag);
  });
  return state.ytApiPromise;
}

export function stopVideoLoop() {
  state.loopSessionId += 1;
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  state.loopPhrase = null;
  state.loopSeekHoldUntil = 0;
  state.activeLoopPhraseId = "";
  state.pendingAutoLoop = null;
  clearSpeakGapVisuals();
  const bar = $("loop-status-bar");
  if (bar) bar.hidden = true;
  document.querySelectorAll(".phrase-item.looping").forEach((el) => el.classList.remove("looping"));
  document.querySelectorAll(".phrase-loop-btn.is-active").forEach((el) => el.classList.remove("is-active"));
}

export function startVideoLoop(phrase) {
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  clearSpeakGapVisuals();
  if (!state.ytPlayer?.seekTo) {
    state.pendingAutoLoop = phrase;
    showToast("Video player is loading — clip loop will start automatically.", { tone: "accent" });
    return;
  }
  const sessionId = ++state.loopSessionId;
  state.pendingAutoLoop = null;
  const start = Math.max(0, Math.round((Number(phrase.start_sec) || 0) * 10) / 10);
  const rawEnd = Number(phrase.end_sec);
  const end = Math.max(
    Math.round((start + 2) * 10) / 10,
    Number.isFinite(rawEnd) && rawEnd > 0 ? Math.round(rawEnd * 10) / 10 : Math.round((start + 5) * 10) / 10,
  );
  state.loopPhrase = {
    id: phrase.id || phrase.phrase || "clip",
    phrase: phrase.phrase || "",
    start_sec: start,
    end_sec: end,
  };
  state.activeLoopPhraseId = state.loopPhrase.id;
  state.loopSeekHoldUntil = Date.now() + 550;
  applyWatchPlaybackRate(state.loopPlaybackRate);
  state.ytPlayer.seekTo(start, true);
  state.ytPlayer.playVideo();
  updateLoopReadouts();
  $("loop-status-bar").hidden = false;
  for (const el of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".phrase-item"))) {
    const isLooping = el.dataset.phraseId === state.activeLoopPhraseId;
    el.classList.toggle("looping", isLooping);
    el.querySelector?.(".phrase-loop-btn")?.classList.toggle("is-active", isLooping);
  }
  state.loopTimer = window.setInterval(() => {
    if (sessionId !== state.loopSessionId || !state.loopPhrase) {
      if (state.loopTimer) {
        window.clearInterval(state.loopTimer);
        state.loopTimer = null;
      }
      return;
    }
    if (state.loopGapEndsAt > 0) {
      const remMs = Math.max(0, state.loopGapEndsAt - Date.now());
      const ratio = state.loopGapTotalMs > 0 ? Math.max(0, Math.min(1, remMs / state.loopGapTotalMs)) : 0;
      const fill = $("loop-gap-progress-fill");
      if (fill) fill.style.setProperty("--progress", String(ratio));
      const bar = $("loop-gap-progressbar");
      if (bar) bar.setAttribute("aria-valuenow", String(Math.round(ratio * 100)));
      updateLoopReadouts();
      if (remMs <= 0) {
        resumeLoopFromStart(sessionId);
      }
      return;
    }
    if (!state.ytPlayer?.getCurrentTime) return;
    const pState = typeof state.ytPlayer.getPlayerState === "function" ? state.ytPlayer.getPlayerState() : 1;
    // Respect manual user pause or buffering while not inside a speak-gap pause
    if (pState === 2 || pState === 3 || pState === -1) return;
    const t = Number(state.ytPlayer.getCurrentTime());
    if (!Number.isFinite(t)) return;
    if (state.loopSeekHoldUntil > 0) {
      if (t >= state.loopPhrase.start_sec - 0.5 && t < state.loopPhrase.end_sec - 0.25) {
        state.loopSeekHoldUntil = 0;
      } else if (Date.now() < state.loopSeekHoldUntil) {
        return;
      } else {
        state.loopSeekHoldUntil = 0;
      }
    }
    if (t >= state.loopPhrase.end_sec || pState === 0) {
      const gapMs = computeSpeakGapMs(state.loopGapMode, state.loopPhrase.start_sec, state.loopPhrase.end_sec);
      if (gapMs > 0) {
        enterSpeakGapPause(sessionId, gapMs);
      } else {
        resumeLoopFromStart(sessionId);
      }
    } else if (t < state.loopPhrase.start_sec - 1) {
      state.loopSeekHoldUntil = Date.now() + 550;
      state.ytPlayer.seekTo(state.loopPhrase.start_sec, true);
    }
  }, 100);
}

export async function mountVideoPlayer(youtubeId, { onReady = null } = {}) {
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  clearSpeakGapVisuals();
  state.ytPlayer = null;
  const mount = $("yt-player-mount");
  mount.replaceChildren();
  const inner = document.createElement("div");
  inner.id = "yt-player-inner";
  mount.append(inner);

  const applyIframeReferrerPolicy = (iframe) => {
    if (!iframe) return;
    iframe.referrerPolicy = "strict-origin-when-cross-origin";
    iframe.setAttribute?.("referrerpolicy", "strict-origin-when-cross-origin");
  };

  try {
    const YT = await loadYouTubeIframeApi();
    const origin =
      window.location?.origin && window.location.origin !== "null" ? window.location.origin : "";
    const playerVars = origin
      ? { rel: 0, modestbranding: 1, playsinline: 1, origin }
      : { rel: 0, modestbranding: 1, playsinline: 1 };
    state.ytPlayer = new YT.Player("yt-player-inner", {
      host: "https://www.youtube-nocookie.com",
      width: "100%",
      height: "100%",
      videoId: youtubeId,
      playerVars,
      events: {
        onReady: (ev) => {
          applyIframeReferrerPolicy(ev?.target?.getIframe?.() || state.ytPlayer?.getIframe?.());
          applyWatchPlaybackRate(state.loopPlaybackRate);
          onReady?.();
        },
        onStateChange: (ev) => {
          if (ev?.data === 1 && state.loopPlaybackRate !== 1) {
            applyWatchPlaybackRate(state.loopPlaybackRate);
          }
        },
      },
    });
    applyIframeReferrerPolicy(state.ytPlayer?.getIframe?.());
  } catch {
    const iframe = document.createElement("iframe");
    const startSec = Number(state.pendingAutoLoop?.start_sec || 0);
    const startParam = startSec > 0 ? `&start=${Math.floor(startSec)}` : "";
    iframe.referrerPolicy = "strict-origin-when-cross-origin";
    iframe.setAttribute("referrerpolicy", "strict-origin-when-cross-origin");
    iframe.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(youtubeId)}?rel=0&playsinline=1${startParam}`;
    iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
    iframe.allowFullscreen = true;
    iframe.title = state.activeVideo?.title || "YouTube video player";
    mount.replaceChildren(iframe);
  }
}

export function syncWatchCurateVisibility(configured = state.youtubeSearchConfigured) {
  const isConfigured = Boolean(configured);
  state.youtubeSearchConfigured = isConfigured;
  const curateRow = $("video-curate-row");
  if (curateRow) curateRow.hidden = !isConfigured;
  const mobileCurateBtn = $("watch-open-curate-btn");
  if (mobileCurateBtn) mobileCurateBtn.hidden = !isConfigured;
  const mobileTriggers = $("watch-mobile-triggers");
  if (mobileTriggers) mobileTriggers.classList.toggle("no-curate", !isConfigured);
  const curateHint = $("watch-curate-hint");
  if (curateHint) curateHint.hidden = isConfigured;
  if (!isConfigured && $("watch-curate-dialog")?.open) {
    actions.closeDialogById?.("watch-curate-dialog");
  }
}

export async function loadVideos({ profileId = "" } = {}) {
  const token = videosEpoch.next();
  const pid = profileId || state.profile?.id || "";
  const params = new URLSearchParams();
  params.set("status", state.videoStatusFilter);
  if (pid) params.set("profile_id", pid);
  try {
    const data = await apiJson(`/api/videos?${params.toString()}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    state.videos = data.videos || [];
    state.suggestedQueries = data.suggested_queries || [];
    const configured = Boolean(data.youtube_search_configured);
    syncWatchCurateVisibility(configured);
    const pill = $("yt-status-pill");
    if (configured) {
      pill.textContent = "YouTube Search Active";
      pill.title = "YouTube topic search and paste-URL ready";
      pill.className = "pill pill-ok";
    } else {
      pill.textContent = "Paste-URL Mode";
      pill.title = "Paste any YouTube URL to save clips; topic search requires a YouTube API key in server setup";
      pill.className = "badge";
    }
    renderWatchTab();
  } catch (err) {
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err.message || "Could not load videos.", { tone: "danger" });
  }
}

function isValidYouTubeId(ytId) {
  return /^[A-Za-z0-9_-]{11}$/.test(String(ytId || "").trim());
}

function buildVideoThumbFallback(v) {
  const wrap = document.createElement("div");
  wrap.className = "video-thumb-fallback";

  const kickerText = [v.dialect_tag, v.topic_tag].filter(Boolean).join(" · ") || "Immersion Clip";
  const kicker = document.createElement("span");
  kicker.className = "video-thumb-kicker";
  kicker.textContent = kickerText;

  const meta = document.createElement("span");
  meta.className = "video-thumb-meta";
  if (v.duration_sec) {
    const dur = document.createElement("span");
    dur.className = "video-thumb-dur num";
    dur.textContent = formatDuration(v.duration_sec);
    meta.append(dur);
  }
  const playBadge = document.createElement("span");
  playBadge.className = "video-thumb-play";
  playBadge.setAttribute("aria-hidden", "true");
  playBadge.append(tbIcon("play", "sm"));
  meta.append(playBadge);

  wrap.append(kicker, meta);
  return wrap;
}

function syncTheaterMobileTabs() {
  const theater = $("video-theater");
  const active = state.theaterMobileTab || "phrases";
  if (theater) {
    theater.dataset.mobileTab = active;
  }
  const tabsHost = $("theater-mobile-tabs");
  if (tabsHost) {
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
      tabsHost.querySelectorAll("button[data-theater-tab]")
    )) {
      btn.setAttribute("aria-pressed", String(btn.dataset.theaterTab === active));
    }
  }
}

export function renderWatchTab() {
  syncWatchCurateVisibility(state.youtubeSearchConfigured);
  const renderCurateChips = (host, { closeSheet = false } = {}) => {
    if (!host) return;
    host.replaceChildren();
    if (!state.youtubeSearchConfigured) return;
    for (const q of state.suggestedQueries) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      const span = document.createElement("span");
      span.textContent = `Curate: ${q.topic}`;
      btn.append(span);
      btn.addEventListener("click", async () => {
        await runCurateVideos(q.query, q.topic, btn);
        if (closeSheet) actions.closeDialogById?.("watch-curate-dialog");
      });
      host.append(btn);
    }
  };

  renderCurateChips($("video-curate-chips"));
  renderCurateChips($("watch-mobile-curate-chips"), { closeSheet: true });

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
    p.textContent = state.youtubeSearchConfigured
      ? "Pick a topic above or paste a YouTube URL to add a clip."
      : "Paste a YouTube URL above to add a study clip.";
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

    const rawThumb = String(v.thumbnail_url || "").trim();
    const isDefaultYtThumb = !rawThumb || rawThumb.includes("i.ytimg.com/vi/");
    const shouldFetchThumb = isDefaultYtThumb ? isValidYouTubeId(v.youtube_id) : Boolean(rawThumb);

    if (shouldFetchThumb) {
      const img = document.createElement("img");
      img.src = rawThumb || `https://i.ytimg.com/vi/${v.youtube_id}/hqdefault.jpg`;
      img.alt = "";
      img.loading = "lazy";
      img.addEventListener("error", () => {
        thumbBtn.classList.add("is-fallback");
        thumbBtn.querySelector(".video-dur-tag")?.remove();
        img.replaceWith(buildVideoThumbFallback(v));
      });
      thumbBtn.append(img);
      if (v.duration_sec) {
        const dur = document.createElement("span");
        dur.className = "video-dur-tag";
        dur.textContent = formatDuration(v.duration_sec);
        thumbBtn.append(dur);
      }
    } else {
      thumbBtn.classList.add("is-fallback");
      thumbBtn.append(buildVideoThumbFallback(v));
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

    const hasPhrases = Boolean(v.breakdown?.key_phrases?.length);
    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const videoPrimary = [
      {
        label: hasPhrases ? "Study & Shadow" : "Open Video",
        icon: "play",
        variant: "primary",
        onClick: () => openVideoTheater(v),
      },
      {
        label: "Remove",
        icon: "trash",
        variant: "danger",
        ariaLabel: `Remove ${v.title}`,
        title: "Remove video",
        onClick: () => scheduleDeleteVideo(v),
      },
    ];
    const actionsBar = createCardActions({
      ariaLabel: `Actions for ${v.title}`,
      primary: videoPrimary,
    });

    body.append(title);
    if (meta.textContent) body.append(meta);
    if (badges.childElementCount) body.append(badges);
    card.append(thumbBtn, body, actionsBar);
    grid.append(card);
  }
}

export function openVideoTheater(video, { autoLoop = null } = {}) {
  cancelRecording();
  stopVideoLoop();
  state.shadowEvalSeq += 1;
  state.activeVideo = video;
  state.pendingAutoLoop = autoLoop || null;
  state.theaterMobileTab = video?.breakdown?.key_phrases?.length ? "phrases" : "controls";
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
  syncShadowConsoleUI();
  renderTheaterHeaderAndSheet();
  void mountVideoPlayer(video.youtube_id, {
    onReady: () => {
      if (state.pendingAutoLoop && state.activeVideo?.youtube_id === video.youtube_id) {
        const clip = state.pendingAutoLoop;
        state.pendingAutoLoop = null;
        startVideoLoop(clip);
      }
    },
  });
  scrollIntoViewSafe(theater, { block: "nearest" });
}

/**
 * Jump directly from a YouTube-mined flashcard to Watch Theater and start its exact A-B loop.
 * @param {Record<string, any>} card
 */
export async function jumpToSourceClip(card) {
  const videoId = String(card?.video_id || "").trim();
  if (!videoId) return;
  const clip = {
    id: `mined:${card.id}`,
    start_sec: Math.max(0, Number(card.clip_start_sec || 0)),
    end_sec: Math.max(0, Number(card.clip_end_sec || 0)),
    phrase: card.example || card.back || card.front || "",
  };
  const pid = String(card.profile_id || getActiveProfile()?.id || "");
  actions.switchTab?.("watch");
  await loadVideos({ profileId: pid });

  const matched =
    state.videos.find((v) => v.youtube_id === videoId || v.id === videoId) || {
      id: String(card.video_record_id || ""),
      youtube_id: videoId,
      title: String(card.video_title || "Mined Source Clip"),
      channel: "",
      duration_sec: 0,
      topic_tag: card.deck || "YouTube Immersion",
      dialect_tag: card.voice_dialect || "",
      cefr_estimate: "",
      status: "queued",
      breakdown: {},
    };
  openVideoTheater(matched, { autoLoop: clip });
}

export function renderTheaterHeaderAndSheet() {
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

  const analyzeBtn = $("theater-analyze-btn");
  const watchedBtn = $("theater-watched-btn");
  const hasSavedVideoId = Boolean(v.id);
  analyzeBtn.hidden = !hasSavedVideoId;
  watchedBtn.hidden = !hasSavedVideoId;

  if (v.status === "watched") {
    const span = document.createElement("span");
    span.textContent = "Watched";
    watchedBtn.replaceChildren(tbIcon("check", "sm"), span);
    watchedBtn.classList.add("is-watched");
  } else {
    const span = document.createElement("span");
    span.textContent = "Mark Watched";
    watchedBtn.replaceChildren(span);
    watchedBtn.classList.remove("is-watched");
  }

  const phrasesCount = Array.isArray(bd.key_phrases) ? bd.key_phrases.length : 0;
  const quizCount = Array.isArray(bd.comprehension_checks) ? bd.comprehension_checks.length : 0;
  const phrasesTabLbl = $("theater-tab-phrases-count");
  if (phrasesTabLbl) {
    phrasesTabLbl.textContent = phrasesCount > 0 ? `Phrases (${phrasesCount})` : "Phrases";
  }
  const quizTabLbl = $("theater-tab-quiz-count");
  if (quizTabLbl) {
    quizTabLbl.textContent = quizCount > 0 ? `Quiz (${quizCount})` : "Quiz";
  }
  if (state.theaterMobileTab === "quiz" && quizCount === 0) {
    state.theaterMobileTab = phrasesCount > 0 ? "phrases" : "controls";
  }
  syncTheaterMobileTabs();

  const sheet = $("theater-study-sheet");
  sheet.replaceChildren();

  if (!bd.key_phrases?.length) {
    const box = document.createElement("div");
    box.className = "list-item-card";
    const p = document.createElement("p");
    p.className = "muted small-copy";
    p.textContent = hasSavedVideoId
      ? "Select AI Breakdown to extract timestamped phrases and dialect notes."
      : "Playing mined source clip directly from flashcard provenance.";
    box.append(p);
    sheet.append(box);
    return;
  }

  if (bd.summary || bd.dialect_notes?.length) {
    const sumWrap = document.createElement("div");
    sumWrap.className = "theater-summary-block";
    if (bd.summary) {
      const sum = document.createElement("p");
      sum.className = "small-copy";
      sum.style.marginTop = "0";
      sum.textContent = bd.summary;
      sumWrap.append(sum);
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
      sumWrap.append(ul);
    }
    sheet.append(sumWrap);
  }

  const list = document.createElement("div");
  list.className = "phrase-list";
  for (const kp of bd.key_phrases) {
    const phraseId = kp.id || kp.phrase;
    const isLooping = Boolean(state.activeLoopPhraseId && state.activeLoopPhraseId === phraseId);
    const row = document.createElement("article");
    row.className = `phrase-item${isLooping ? " looping" : ""}`;
    row.dataset.phraseId = phraseId;

    const itemBody = document.createElement("div");
    itemBody.className = "phrase-item-body";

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

    itemBody.append(top, mean);
    if (kp.note) {
      const nt = document.createElement("div");
      nt.className = "muted tiny";
      nt.textContent = kp.note;
      itemBody.append(nt);
    }

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const phrasePrimary = [
      {
        label: "Loop Clip",
        icon: "retry",
        active: isLooping,
        className: "phrase-loop-btn",
        onClick: () => startVideoLoop(kp),
      },
      {
        label: "Shadow",
        icon: "play",
        className: "record-btn phrase-shadow-btn",
        onClick: (_ev, shadowBtn) => {
          const targetVideoId = v.id;
          const phraseKey = `shadow:${targetVideoId}:${phraseId}`;
          /** @type {HTMLSpanElement | null} */
          let liveLbl = null;
          const resetShadowBtn = (labelText = "Shadow") => {
            shadowBtn.classList.remove("recording");
            const span = document.createElement("span");
            span.textContent = labelText;
            shadowBtn.replaceChildren(tbIcon("play", "md"), span);
            liveLbl = span;
          };
          toggleRecording({
            key: phraseKey,
            onStart: () => {
              state.shadowEvalSeq += 1;
              $("shadow-feedback-host").hidden = true;
              $("shadow-feedback-host").replaceChildren();
              shadowBtn.classList.add("recording");
              const dot = document.createElement("span");
              dot.className = "rec-dot";
              dot.setAttribute("aria-hidden", "true");
              const span = document.createElement("span");
              span.textContent = "Stop (0s)";
              liveLbl = span;
              shadowBtn.replaceChildren(dot, span);
            },
            onTick: (sec) => {
              if (liveLbl) liveLbl.textContent = `Stop (${sec}s)`;
            },
            onCancel: () => {
              shadowBtn.disabled = false;
              resetShadowBtn("Shadow");
            },
            onError: (msg) => {
              shadowBtn.disabled = false;
              resetShadowBtn("Shadow");
              showToast(msg, { tone: "danger" });
            },
            onStop: async ({ blob, mimeType, durationSec }) => {
              const mySeq = ++state.shadowEvalSeq;
              shadowBtn.disabled = true;
              resetShadowBtn("Grading...");
              try {
                const res = await evaluateAudioBlob({
                  blob,
                  mimeType,
                  durationSec,
                  promptText: `Shadow phrase from YouTube video (${v.title}): ${kp.meaning}`,
                  targetText: kp.phrase,
                  videoId: targetVideoId,
                  profileId: v.profile_id || state.profile?.id || "",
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
                resetShadowBtn("Shadow");
              }
            },
          });
        },
      },
      {
        label: "Mine Card",
        icon: "memory",
        variant: "primary",
        hidden: !state.memoryEnabled,
        onClick: (_ev, mineBtn) => {
          const prof = getActiveProfile();
          const pid = String(v.profile_id || prof?.id || "");
          const cardType = String(kp.card_type || "speak").toLowerCase();
          const isListen = cardType === "listen";
          const dialect = isListen
            ? prof?.listening_dialect || prof?.spoken_dialect || "es-MX"
            : prof?.spoken_dialect || "es-MX";
          const startSec = Math.max(0, Number(kp.start_sec || 0));
          const endSec = Math.max(0, Number(kp.end_sec || 0));
          const sourceUrl = `${window.location.origin}/#tab=watch&profile=${encodeURIComponent(pid)}&video=${encodeURIComponent(v.youtube_id)}&start=${startSec}&end=${endSec}`;
          openRememberDialog({
            defaultDeck: prof?.name || "Language",
            cardType: cardType === "cloze" ? "cloze" : "basic",
            front: isListen ? `«${kp.phrase}»` : kp.meaning,
            back: isListen ? kp.meaning : kp.phrase,
            notes: [kp.note || "", v.title ? `From YouTube: ${v.title}` : ""].filter(Boolean).join("\n\n"),
            tags: ["YouTube Immersion", cardType],
            ttsDialect: dialect,
            audioFirst: isListen,
            audioText: isListen ? kp.phrase : "",
            sourceId: pid,
            sourceRef: {
              profile_id: pid,
              video_id: v.youtube_id,
              clip_start_sec: startSec,
              clip_end_sec: endSec,
            },
            sourceLabel: v.title || prof?.name || "YouTube Immersion",
            sourceUrl,
            apiFetch: memoryApiFetch,
            onSaved: () => {
              const doneSpan = document.createElement("span");
              doneSpan.textContent = "Mined";
              mineBtn.replaceChildren(tbIcon("check", "md"), doneSpan);
              mineBtn.classList.add("is-active");
              actions.loadProfiles?.();
            },
          });
        },
      },
    ];

    const phraseActionsBar = createCardActions({
      ariaLabel: `Actions for ${kp.phrase}`,
      primary: phrasePrimary,
    });

    row.append(itemBody, phraseActionsBar);
    list.append(row);
  }
  sheet.append(list);

  if (bd.comprehension_checks?.length) {
    const sec = document.createElement("div");
    sec.className = "comprehension-section";

    const head = document.createElement("div");
    head.className = "row-between comprehension-head";
    const heading = document.createElement("h4");
    heading.className = "comprehension-heading";
    heading.textContent = "Quick Comprehension Check";
    const count = document.createElement("span");
    count.className = "badge num";
    count.textContent = String(bd.comprehension_checks.length);
    head.append(heading, count);

    const checkList = document.createElement("div");
    checkList.className = "comprehension-list";
    for (const chk of bd.comprehension_checks) {
      const box = document.createElement("div");
      box.className = "list-item-card comprehension-item";

      const q = document.createElement("div");
      q.className = "comprehension-question";
      q.textContent = chk.question;

      const ansDet = document.createElement("details");
      ansDet.className = "tb-disclosure comprehension-answer-disclosure";
      const ansSum = document.createElement("summary");
      ansSum.textContent = "Reveal answer";
      const ansBody = document.createElement("div");
      ansBody.className = "comprehension-answer-body small-copy";
      ansBody.textContent = chk.answer;
      ansDet.append(ansSum, ansBody);

      box.append(q, ansDet);
      checkList.append(box);
    }

    sec.append(head, checkList);
    sheet.append(sec);
  }
}

export async function runCurateVideos(query, topicTag, btn = null) {
  const isLoadable = btn?.classList?.contains("btn-loadable");
  const labelEl = !isLoadable ? btn?.querySelector("span") || btn : null;
  const orig = labelEl ? labelEl.textContent : "";
  if (isLoadable) setBtnLoading(btn, true);
  else if (btn) btn.disabled = true;
  if (labelEl) labelEl.textContent = "Curating...";
  try {
    const res = await apiJson("/api/videos/curate", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.profile?.id || "",
        query,
        topic_tag: topicTag,
        max_results: 8,
      }),
    });
    await loadVideos();
    if (!res.added_count) {
      showToast("No new videos found for that topic.", { tone: "accent" });
    }
  } catch (err) {
    showToast(err.message || "Could not curate videos.", { tone: "danger" });
  } finally {
    if (isLoadable) setBtnLoading(btn, false);
    else if (btn) btn.disabled = false;
    if (labelEl) labelEl.textContent = orig;
  }
}

export function scheduleDeleteVideo(video) {
  state.videos = state.videos.filter((x) => x.id !== video.id);
  if (state.activeVideo?.id === video.id) {
    state.activeVideo = null;
    stopVideoLoop();
    $("video-theater").hidden = true;
  }
  renderWatchTab();
  showUndoToast(`Removed “${video.title}”`, {
    durationMs: 5000,
    tone: "accent",
    keepaliveUrl: `/api/videos/${encodeURIComponent(video.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.videos.unshift(video);
      renderWatchTab();
    },
  });
}

async function submitAddVideoUrl(input, btn, { closeSheet = false } = {}) {
  const url = input.value.trim();
  if (!url) return;
  setBtnLoading(btn, true);
  try {
    const res = await apiJson("/api/videos/add", {
      method: "POST",
      body: JSON.stringify({ profile_id: state.profile?.id || "", url }),
    });
    input.value = "";
    if (closeSheet) actions.closeDialogById?.("watch-add-dialog");
    await loadVideos();
    openVideoTheater(res.video);
  } catch (err) {
    showToast(err.message || "Could not add video.", { tone: "danger" });
  } finally {
    setBtnLoading(btn, false);
  }
}

export function wireWatchEvents() {
  $("watch-open-add-btn")?.addEventListener("click", () => {
    actions.openDialogById?.("watch-add-dialog");
  });
  $("watch-open-curate-btn")?.addEventListener("click", () => {
    actions.openDialogById?.("watch-curate-dialog");
  });

  $("video-paste-form").addEventListener("submit", (e) => {
    e.preventDefault();
    void submitAddVideoUrl($("video-url-input"), $("video-paste-btn"));
  });

  $("watch-mobile-paste-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    void submitAddVideoUrl($("watch-mobile-url-input"), $("watch-mobile-paste-btn"), { closeSheet: true });
  });

  $("video-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("video-search-input").value.trim();
    if (!q) return;
    runCurateVideos(q, "Custom Search", $("video-curate-btn"));
  });

  $("watch-mobile-search-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("watch-mobile-search-input");
    const q = input.value.trim();
    if (!q) return;
    await runCurateVideos(q, "Custom Search", $("watch-mobile-curate-btn"));
    input.value = "";
    actions.closeDialogById?.("watch-curate-dialog");
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#theater-mobile-tabs button[data-theater-tab]")
  )) {
    btn.addEventListener("click", () => {
      state.theaterMobileTab = btn.dataset.theaterTab || "phrases";
      syncTheaterMobileTabs();
    });
  }

  for (const ch of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#video-status-filters .tb-chip"))) {
    ch.addEventListener("click", () => {
      state.videoStatusFilter = ch.dataset.videoStatus || "all";
      document.querySelectorAll("#video-status-filters .tb-chip").forEach((x) => {
        x.setAttribute("aria-pressed", String(x === ch));
      });
      loadVideos();
    });
  }

  $("theater-close-btn").addEventListener("click", () => {
    cancelRecording();
    state.shadowEvalSeq += 1;
    stopVideoLoop();
    state.activeVideo = null;
    $("video-theater").hidden = true;
  });
  $("loop-stop-btn").addEventListener("click", stopVideoLoop);
  $("loop-replay-btn").addEventListener("click", () => resumeLoopFromStart(state.loopSessionId));

  syncShadowConsoleUI();
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#watch-speed-toggle button[data-playback-rate]")
  )) {
    btn.addEventListener("click", () => {
      const rate = Number(btn.dataset.playbackRate || 1);
      applyWatchPlaybackRate(rate);
      if (state.loopPhrase) updateLoopReadouts();
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#watch-gap-toggle button[data-loop-gap]")
  )) {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.loopGap || "off";
      state.loopGapMode = WATCH_GAP_MODES.includes(mode) ? mode : "off";
      syncShadowConsoleUI();
      if (state.loopGapMode === "off" && state.loopGapEndsAt > 0) {
        resumeLoopFromStart(state.loopSessionId);
      } else if (state.loopPhrase) {
        updateLoopReadouts();
      }
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#loop-status-bar button[data-nudge-edge]")
  )) {
    btn.addEventListener("click", () => {
      const edge = btn.dataset.nudgeEdge === "end" ? "end" : "start";
      const delta = Number(btn.dataset.nudgeDelta || 0);
      nudgeActiveLoop(edge, delta);
    });
  }

  $("theater-analyze-btn").addEventListener("click", async () => {
    if (!state.activeVideo?.id) return;
    const btn = $("theater-analyze-btn");
    setBtnLoading(btn, true);
    try {
      const res = await apiJson(`/api/videos/${encodeURIComponent(state.activeVideo.id)}/analyze`, {
        method: "POST",
      });
      state.activeVideo = res.video;
      renderTheaterHeaderAndSheet();
      await loadVideos();
    } catch (err) {
      showToast(err.message || "Video analysis failed.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });

  $("theater-watched-btn").addEventListener("click", async () => {
    if (!state.activeVideo?.id) return;
    const next = state.activeVideo.status === "watched" ? "queued" : "watched";
    const res = await apiJson(`/api/videos/${encodeURIComponent(state.activeVideo.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ status: next }),
    });
    state.activeVideo = res.video;
    renderTheaterHeaderAndSheet();
    await loadVideos();
  });
}
