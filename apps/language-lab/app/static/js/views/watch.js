import { createQueryEpoch, scrollIntoViewSafe, showToast, showUndoToast, swapPanel, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import { cancelRecording, evaluateAudioBlob, renderFeedbackCard, toggleRecording } from "../audio.js";
import { $, formatDuration, setBtnLoading } from "../dom.js";
import { actions, getDeckProfile, state } from "../state.js";

// ── TAB 2: WATCH (Curated YouTube Immersion & A-B Loop Shadowing) ────────────

const videosEpoch = createQueryEpoch();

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
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  state.activeLoopPhraseId = "";
  state.pendingAutoLoop = null;
  const bar = $("loop-status-bar");
  if (bar) bar.hidden = true;
  document.querySelectorAll(".phrase-item.looping").forEach((el) => el.classList.remove("looping"));
}

export function startVideoLoop(phrase) {
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  if (!state.ytPlayer?.seekTo) {
    state.pendingAutoLoop = phrase;
    showToast("Video player is loading — clip loop will start automatically.", { tone: "accent" });
    return;
  }
  state.pendingAutoLoop = null;
  state.activeLoopPhraseId = phrase.id || phrase.phrase;
  const start = Math.max(0, Number(phrase.start_sec || 0));
  const end = Math.max(start + 2, Number(phrase.end_sec || start + 5));
  state.ytPlayer.seekTo(start, true);
  state.ytPlayer.playVideo();
  const rangeStart = phrase.timestamp || formatDuration(start) || "0:00";
  const rangeEnd = formatDuration(end);
  const labelPhrase = phrase.phrase ? `: “${phrase.phrase}”` : "";
  $("loop-status-text").textContent = `Looping ${rangeStart}–${rangeEnd}${labelPhrase}`;
  $("loop-status-bar").hidden = false;
  for (const el of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".phrase-item"))) {
    el.classList.toggle("looping", el.dataset.phraseId === state.activeLoopPhraseId);
  }
  state.loopTimer = window.setInterval(() => {
    if (!state.ytPlayer?.getCurrentTime) return;
    const t = state.ytPlayer.getCurrentTime();
    if (t >= end || t < start - 1) {
      state.ytPlayer.seekTo(start, true);
    }
  }, 250);
}

export async function mountVideoPlayer(youtubeId, { onReady = null } = {}) {
  if (state.loopTimer) {
    window.clearInterval(state.loopTimer);
    state.loopTimer = null;
  }
  state.ytPlayer = null;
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
      events: {
        onReady: () => {
          onReady?.();
        },
      },
    });
  } catch {
    const iframe = document.createElement("iframe");
    const startSec = Number(state.pendingAutoLoop?.start_sec || 0);
    const startParam = startSec > 0 ? `&start=${Math.floor(startSec)}` : "";
    iframe.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(youtubeId)}?rel=0&playsinline=1${startParam}`;
    iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
    iframe.allowFullscreen = true;
    iframe.title = state.activeVideo?.title || "YouTube video player";
    mount.replaceChildren(iframe);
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
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err.message || "Could not load videos.", { tone: "danger" });
  }
}

export function renderWatchTab() {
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
    p.textContent = "Pick a topic above or paste a YouTube URL to add a clip.";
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

    const actionsRow = document.createElement("div");
    actionsRow.className = "row-between";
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
    actionsRow.append(openBtn, delBtn);

    body.append(title, meta, badges, actionsRow);
    card.append(thumbBtn, body);
    grid.append(card);
  }
}

export function openVideoTheater(video, { autoLoop = null } = {}) {
  cancelRecording();
  stopVideoLoop();
  state.shadowEvalSeq += 1;
  state.activeVideo = video;
  state.pendingAutoLoop = autoLoop || null;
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
  const pid = String(card.profile_id || getDeckProfile()?.id || state.profile?.id || "");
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
    p.textContent = hasSavedVideoId
      ? "Select Break Down to extract timestamped phrases and dialect notes."
      : "Playing mined source clip directly from flashcard provenance.";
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
        actions.loadReviewQueue?.();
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
    det.className = "tb-disclosure";
    det.style.marginTop = "0.75rem";
    const sum = document.createElement("summary");
    sum.textContent = `Quick Comprehension Check (${bd.comprehension_checks.length})`;
    det.append(sum);
    const body = document.createElement("div");
    body.className = "attempt-disclosure-body";
    for (const chk of bd.comprehension_checks) {
      const box = document.createElement("div");
      box.className = "list-item-card";
      const q = document.createElement("strong");
      q.textContent = chk.question;
      const a = document.createElement("div");
      a.className = "muted small-copy";
      a.textContent = chk.answer;
      box.append(q, a);
      body.append(box);
    }
    det.append(body);
    sheet.append(det);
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
    tone: "danger",
    keepaliveUrl: `/api/videos/${encodeURIComponent(video.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.videos.unshift(video);
      renderWatchTab();
    },
  });
}

export function wireWatchEvents() {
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
      showToast("Added YouTube video — select Break Down for key phrases.", { tone: "ok" });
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
      showToast("Study breakdown ready — tap any phrase to loop and shadow.", { tone: "ok" });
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
