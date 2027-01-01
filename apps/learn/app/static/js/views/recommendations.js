/* Learn — Book & YouTube Recommendations Renderer + Shelf Save Controls */

import { scrollIntoViewSafe, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import { els, makeCheckSvg, safeExternalUrl } from "../dom.js";
import { scheduleScrollJumpSync } from "../nav.js";
import { appHooks, state } from "../state.js";

export function formatRecommendationMetaBits(item, kind) {
  const bits = [item?.creator, item?.year, item?.duration].filter(Boolean);
  if (kind === "video") {
    if (item?.verified === false) {
      if (!bits.some((b) => /youtube\s+search/i.test(String(b)))) {
        bits.push("YouTube search");
      }
    } else if (!bits.some((b) => /youtube/i.test(String(b)))) {
      bits.push("YouTube");
    }
  }
  return bits;
}

export function syncLessonActionTilesExpanded() {
  const quizDet = els.lessonQuizPanel.querySelector(":scope > .quiz-results-details");
  const recsDet = els.lessonRecsPanel.querySelector(":scope > .recs-details");
  const quizOpen = Boolean(!els.lessonQuizPanel.hidden && quizDet?.open);
  const recsOpen = Boolean(!els.lessonRecsPanel.hidden && recsDet?.open);
  els.startQuizBtn.setAttribute("aria-expanded", String(quizOpen));
  els.lessonRecsBtn.setAttribute("aria-expanded", String(recsOpen));
}

export function renderRecommendationsInto(
  container,
  batch,
  {
    lessonId = null,
    lessonTitle = "",
    showHeader = true,
    collapsible = false,
    open = true,
    onRefresh = null,
  } = {},
) {
  const books = Array.isArray(batch?.books) ? batch.books : [];
  const videos = Array.isArray(batch?.videos) ? batch.videos : [];
  container.hidden = false;
  container.replaceChildren();

  const totalCount = books.length + videos.length;
  const countBits = [];
  if (books.length) countBits.push(`${books.length} ${books.length === 1 ? "book" : "books"}`);
  if (videos.length) countBits.push(`${videos.length} ${videos.length === 1 ? "video" : "videos"}`);
  const hasBothGroups = books.length > 0 && videos.length > 0;
  const titleLabel =
    hasBothGroups || totalCount === 0 ? "Books & Videos" : books.length ? "Books" : "Videos";

  let targetEl = container;
  if (collapsible) {
    const details = document.createElement("details");
    details.className = "recs-details";
    details.open = Boolean(open);

    const summary = document.createElement("summary");
    summary.className = "recs-details-summary";
    const left = document.createElement("span");
    left.className = "recs-summary-left";
    const lbl = document.createElement("span");
    lbl.textContent = titleLabel;
    left.append(lbl);
    if (countBits.length) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = countBits.join(" · ");
      left.append(badge);
    }
    const toggleLbl = document.createElement("span");
    toggleLbl.className = "recs-summary-toggle";
    summary.append(left, toggleLbl);
    details.append(summary);

    const body = document.createElement("div");
    body.className = "recs-details-body";
    if (typeof onRefresh === "function") {
      const bar = document.createElement("div");
      bar.className = "recs-details-bar";
      const note = document.createElement("span");
      note.className = "muted tiny";
      note.textContent = "Saved recommendations";
      const refreshBtn = document.createElement("button");
      refreshBtn.type = "button";
      refreshBtn.className = "btn btn-ghost btn-sm";
      refreshBtn.textContent = "Refresh";
      refreshBtn.addEventListener("click", () => onRefresh());
      bar.append(note, refreshBtn);
      body.append(bar);
    }
    details.append(body);
    details.addEventListener("toggle", () => {
      syncLessonActionTilesExpanded();
      scheduleScrollJumpSync();
    });
    container.append(details);
    targetEl = body;
  } else if (showHeader) {
    const head = document.createElement("div");
    head.className = "related-table-head";
    const label = document.createElement("span");
    label.className = "related-table-label";
    label.textContent = titleLabel;
    const count = document.createElement("span");
    count.className = "related-table-count";
    count.textContent = countBits.join(" · ");
    head.append(label, count);
    container.append(head);
  }

  if (totalCount === 0) {
    const empty = document.createElement("p");
    empty.className = "muted recs-status-msg";
    empty.textContent = "No recommendations found for this topic yet.";
    targetEl.append(empty);
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
    return;
  }

  const renderGroup = (label, items, kind) => {
    if (!items.length) return;
    const block = document.createElement("div");
    block.className = "recs-section-block";

    if (hasBothGroups || !showHeader || collapsible) {
      const sub = document.createElement("div");
      sub.className = "recs-group-head";
      const subLbl = document.createElement("span");
      subLbl.className = "related-table-label";
      subLbl.textContent = label;
      const subCnt = document.createElement("span");
      subCnt.className = "related-table-count";
      subCnt.textContent = String(items.length);
      sub.append(subLbl, subCnt);
      block.append(sub);
    }

    const rows = document.createElement("div");
    rows.className = "related-table-rows";
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "rec-row";

      const lead = document.createElement("div");
      lead.className = "rec-row-lead";

      if (item.thumbnail_url) {
        const safeThumb = safeExternalUrl(item.thumbnail_url);
        if (safeThumb) {
          const img = document.createElement("img");
          img.src = safeThumb;
          img.alt = "";
          img.loading = "lazy";
          img.className = kind === "video" ? "rec-thumb video-thumb" : "rec-thumb";
          lead.append(img);
        }
      }

      const copy = document.createElement("div");
      copy.className = "rec-row-copy";
      const href = safeExternalUrl(item.url);
      const titleEl = href ? document.createElement("a") : document.createElement("div");
      titleEl.className = "rec-card-title";
      titleEl.textContent = item.title;
      if (href && titleEl instanceof HTMLAnchorElement) {
        titleEl.href = href;
        titleEl.target = "_blank";
        titleEl.rel = "noopener noreferrer";
      }
      copy.append(titleEl);

      const bits = formatRecommendationMetaBits(item, kind);
      if (bits.length) {
        const byline = document.createElement("div");
        byline.className = "rec-row-meta";
        byline.textContent = bits.join(" · ");
        copy.append(byline);
      }

      if (item.why) {
        const why = document.createElement("p");
        why.className = "rec-row-why";
        why.textContent = item.why;
        copy.append(why);
      }

      lead.append(copy);

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "quiz-remember-btn rec-save-btn";
      const saveLbl = document.createElement("span");
      saveLbl.textContent = "Save";
      saveBtn.append(saveLbl);
      saveBtn.addEventListener("click", async () => {
        saveBtn.disabled = true;
        saveLbl.textContent = "Saving...";
        try {
          await apiJson("/api/shelf", {
            method: "POST",
            body: {
              kind,
              title: item.title,
              creator: item.creator || "",
              why: item.why || "",
              url: item.url || "",
              thumbnail_url: item.thumbnail_url || "",
              meta: {
                year: item.year || "",
                duration: item.duration || "",
                angle: item.angle || "",
              },
              domain_key: item.domain_key || "general",
              domain_name: item.domain_name || "General",
              lesson_id: lessonId,
              lesson_title: lessonTitle,
            },
          });
          const savedBadge = document.createElement("span");
          savedBadge.className = "pill pill-ok";
          const sLbl = document.createElement("span");
          sLbl.textContent = "Saved";
          savedBadge.append(makeCheckSvg(), sLbl);
          saveBtn.replaceWith(savedBadge);
          if (state.atlas) {
            appHooks.loadAtlasData();
          }
          showToast("Saved to your Shelf.", { durationMs: 2400 });
        } catch (err) {
          saveBtn.disabled = false;
          saveLbl.textContent = "Save";
          showToast(err.message);
        }
      });

      row.append(lead, saveBtn);
      rows.append(row);
    }
    block.append(rows);
    targetEl.append(block);
  };

  renderGroup("Books", books, "book");
  renderGroup("Videos", videos, "video");
  syncLessonActionTilesExpanded();
  scheduleScrollJumpSync();
}

export async function toggleOrLoadLessonRecs({ forceRefresh = false } = {}) {
  const lsn = state.activeLesson;
  if (!lsn || state.recsLoading) return;

  if (!forceRefresh && lsn.recommendations) {
    let details = els.lessonRecsPanel.querySelector(":scope > .recs-details");
    if (!details || els.lessonRecsPanel.hidden) {
      renderRecommendationsInto(els.lessonRecsPanel, lsn.recommendations, {
        lessonId: lsn.id,
        lessonTitle: lsn.title,
        collapsible: true,
        open: false,
        onRefresh: () => toggleOrLoadLessonRecs({ forceRefresh: true }),
      });
      details = els.lessonRecsPanel.querySelector(":scope > .recs-details");
    }
    if (details) {
      details.open = !details.open;
      if (details.open) {
        scrollIntoViewSafe(els.lessonRecsPanel, { block: "nearest" });
      }
    }
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
    return;
  }

  state.recsLoading = true;
  try {
    await generateRecommendationsFor(els.lessonRecsPanel, {
      scopeType: "lesson",
      scopeKey: lsn.id,
      lessonId: lsn.id,
      lessonTitle: lsn.title,
      collapsible: true,
      open: true,
      onRefresh: () => toggleOrLoadLessonRecs({ forceRefresh: true }),
    });
  } finally {
    state.recsLoading = false;
  }
}

export async function generateRecommendationsFor(
  targetContainer,
  {
    scopeType = "lesson",
    scopeKey = "",
    lessonId = null,
    lessonTitle = "",
    showHeader = true,
    scrollIntoView = true,
    collapsible = false,
    open = true,
    onRefresh = null,
  } = {},
) {
  targetContainer.hidden = false;
  targetContainer.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted recs-status-msg";
  p.textContent = "Finding books & videos...";
  targetContainer.append(p);
  if (scrollIntoView) {
    scrollIntoViewSafe(targetContainer, { block: "nearest" });
  }
  scheduleScrollJumpSync();

  try {
    const res = await apiJson("/api/recommendations", {
      method: "POST",
      body: { scope_type: scopeType, scope_key: scopeKey },
    });
    if (scopeType === "lesson") {
      if (state.activeLesson && state.activeLesson.id === scopeKey) {
        state.activeLesson.recommendations = res.recommendations;
      }
    }
    renderRecommendationsInto(targetContainer, res.recommendations, {
      lessonId,
      lessonTitle,
      showHeader,
      collapsible,
      open,
      onRefresh,
    });
    return res.recommendations;
  } catch (err) {
    targetContainer.replaceChildren();
    const wrap = document.createElement("div");
    wrap.className = "recs-status-wrap";
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    wrap.append(errP);
    targetContainer.append(wrap);
    scheduleScrollJumpSync();
    return null;
  }
}
