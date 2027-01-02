/* Picks — Explore Home, Branching Exploration Trails, Program Notes & Pick Cards */

import {
  closeActionMenu,
  confirmDialog,
  createCardActions,
  openActionMenu,
  preserveViewportState,
  safeHttpUrl,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson, refreshAllData } from "../api.js";
import {
  $,
  buildCoverMonogramTile,
  formatShortTime,
  googleSearchUrl,
  isSyntheticTrailerSearchUrl,
  parseLengthRefinerLimit,
  parseLengthValue,
  resetMainScroll,
  setLabelWithRobotIcon,
  youtubeTrailerSearchUrl,
} from "../dom.js";
import { RATING_TIERS, appHooks, saveMedium, state } from "../state.js";

export function renderExploreView() {
  const hasTrail = Boolean(state.activeTrail);
  $("explore-home").hidden = hasTrail;
  $("trail-view").hidden = !hasTrail;
  $("explore-loading").hidden = true;
  if (hasTrail) renderTrailView();
  else renderExploreHome();
}

export function renderExploreHome() {
  const grid = $("genres-grid");
  grid.replaceChildren();
  const genres = [...(state.taste?.genres || [])];
  for (const g of genres) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "genre-card";
    const top = document.createElement("div");
    top.className = "genre-card-top";
    const name = document.createElement("span");
    name.className = "genre-card-name";
    name.textContent = g.name;
    top.append(name);
    if (g.count > 0) {
      const count = document.createElement("span");
      count.className = "muted tiny num";
      count.textContent = String(g.count);
      top.append(count);
    }
    btn.append(top);
    if (g.sample_greats?.length) {
      const sub = document.createElement("div");
      sub.className = "genre-card-samples";
      sub.textContent = `Loved: ${g.sample_greats.join(", ")}`;
      btn.append(sub);
    }
    btn.addEventListener("click", () => startExploration({ genre: g.name }));
    grid.append(btn);
  }

  const recentSec = $("recent-trails-section");
  const recentList = $("recent-trails-list");
  recentList.replaceChildren();
  if (state.trails.length > 0) {
    recentSec.hidden = false;
    for (const t of state.trails.slice(0, 6)) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "trail-resume-card";
      const title = document.createElement("strong");
      title.textContent = t.title;
      card.append(title);
      const pickTitles = Array.isArray(t.pick_titles) ? t.pick_titles.filter(Boolean) : [];
      if (pickTitles.length > 0) {
        const picks = document.createElement("div");
        picks.className = "trail-resume-picks";
        picks.textContent = pickTitles.join(", ");
        card.append(picks);
      } else if (Number(t.total_pick_count || 0) > 0) {
        const picks = document.createElement("div");
        picks.className = "trail-resume-picks trail-resume-picks-done";
        picks.textContent = "All picks handled";
        card.append(picks);
      }
      const meta = document.createElement("span");
      meta.className = "muted tiny trail-resume-time";
      meta.textContent = formatShortTime(t.updated_at);
      card.append(meta);
      card.addEventListener("click", () => openTrail(t.id));
      recentList.append(card);
    }
  } else {
    recentSec.hidden = true;
  }
}

export async function openTrail(
  trailId,
  stepId = "",
  { updateHash = true, silentNotFound = false } = {},
) {
  try {
    const isSwitchingTrail = !state.activeTrail || state.activeTrail.id !== trailId;
    const data = await apiJson(`/api/trails/${encodeURIComponent(trailId)}`);
    state.activeTrail = data.trail;
    if (
      (data.trail?.medium === "book" || data.trail?.medium === "movie") &&
      data.trail.medium !== state.medium
    ) {
      state.medium = data.trail.medium;
      saveMedium(data.trail.medium);
      appHooks.applyMediumUi?.();
    }
    const steps = data.trail.steps || [];
    state.activeStepId =
      (stepId && steps.some((s) => s.id === stepId) ? stepId : steps[steps.length - 1]?.id) || "";
    if (isSwitchingTrail) {
      const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
      if (scroller) scroller.scrollTop = 0;
    }
    renderExploreView();
    appHooks.syncHash?.({ push: Boolean(updateHash) });
  } catch (err) {
    const isNotFound =
      err?.status === 404 || /trail not found|not found/i.test(String(err?.message || ""));
    if (isNotFound) {
      state.activeTrail = null;
      state.activeStepId = "";
      renderExploreView();
      appHooks.syncHash?.({ push: false });
      if (silentNotFound || !Array.isArray(state.trails) || state.trails.length === 0) {
        return;
      }
    }
    showToast(err.message || "Could not load trail.", { tone: "danger" });
  }
}

function setExploreLoading(loading, title = "Curating 4 picks...", sub = "") {
  $("explore-loading-title").textContent = title;
  if (sub) $("explore-loading-sub").textContent = sub;
  $("explore-loading").hidden = !loading;
  if (loading) {
    $("explore-home").hidden = true;
    $("trail-view").hidden = true;
  }
}

export async function startExploration({
  medium = "",
  genre = "",
  query = "",
  label = "",
  surprise = false,
} = {}) {
  const normalizedMedium = String(medium || "").trim().toLowerCase();
  const targetMedium =
    normalizedMedium === "book" || normalizedMedium === "movie" ? normalizedMedium : state.medium;
  const mediumChanged = targetMedium !== state.medium;
  if (mediumChanged) {
    state.medium = targetMedium;
    saveMedium(targetMedium);
    state.shelfGenre = "";
    state.shelfGenres = null;
    state.stackItems = [];
    state.unpinnedWantPool = [];
    state.drawItemIds = [];
    state.finishingItemId = "";
    state.finishingRating = "";
    state.finishingNote = "";
    appHooks.applyMediumUi?.();
    appHooks.renderAdvisorPrompts?.();
  }
  const cleanLabel = label.trim();
  const displayLabel =
    cleanLabel || genre || (surprise ? "a surprise direction" : query.trim() || targetMedium);
  setExploreLoading(
    true,
    `Curating 4 ${targetMedium === "book" ? "books" : "movies"} for ${displayLabel}...`,
    "Matching your ratings and verifying metadata.",
  );
  try {
    const data = await apiJson("/api/explore/start", {
      method: "POST",
      body: JSON.stringify({
        medium: targetMedium,
        genre,
        query,
        label: cleanLabel,
        surprise,
        refiners: { ...state.refiners },
      }),
    });
    state.activeTrail = data.trail;
    state.activeStepId = data.active_step?.id || "";
    if (mediumChanged) {
      const tasteData = await apiJson(`/api/taste?medium=${encodeURIComponent(targetMedium)}`);
      state.taste = tasteData.taste;
      state.trails = tasteData.trails || state.trails;
      state.sync = tasteData.sync || state.sync;
      appHooks.renderSyncBadges?.();
      appHooks.renderShelfFilterControls?.();
      appHooks.updateCountsUi?.();
    } else {
      const listData = await apiJson(`/api/trails?medium=${encodeURIComponent(targetMedium)}`);
      state.trails = listData.trails || state.trails;
    }
    renderExploreView();
    resetMainScroll();
    appHooks.syncHash?.();
  } catch (err) {
    if (mediumChanged) {
      await refreshAllData();
    } else {
      renderExploreView();
    }
    showToast(err.message || "Could not generate picks.", { tone: "danger" });
  }
}

export async function refineExploration({
  steerPrompt = "",
  label = "",
  anchorTitle = "",
  anchorCreator = "",
  reroll = false,
  refiners = null,
} = {}) {
  if (!state.activeTrail) return;
  const targetDesc = anchorTitle
    ? `more like ${anchorTitle}`
    : reroll
      ? "4 fresh alternatives"
      : label || steerPrompt || "refined picks";
  setExploreLoading(true, `Dealing ${targetDesc}...`, "Keeping your trail history so nothing repeats.");
  try {
    /** @type {Record<string, any>} */
    const payload = {
      trail_id: state.activeTrail.id,
      parent_step_id: state.activeStepId,
      label,
      steer_prompt: steerPrompt,
      anchor_title: anchorTitle,
      anchor_creator: anchorCreator,
      reroll,
    };
    if (refiners && typeof refiners === "object") {
      payload.refiners = refiners;
    }
    const data = await apiJson("/api/explore/refine", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.activeTrail = data.trail;
    state.activeStepId = data.active_step?.id || "";
    const listData = await apiJson(`/api/trails?medium=${encodeURIComponent(state.medium)}`);
    state.trails = listData.trails || state.trails;
    renderExploreView();
    appHooks.syncHash?.();
  } catch (err) {
    renderExploreView();
    showToast(err.message || "Could not refine picks.", { tone: "danger" });
  }
}

function getActiveStep() {
  const steps = state.activeTrail?.steps || [];
  return steps.find((s) => s.id === state.activeStepId) || steps[steps.length - 1] || null;
}

export function buildLineage(steps, activeStep) {
  if (!activeStep) return [];
  const byId = new Map(steps.map((s) => [s.id, s]));
  const chain = [];
  let cur = activeStep;
  const guard = new Set();
  while (cur && !guard.has(cur.id)) {
    guard.add(cur.id);
    chain.push(cur);
    cur = cur.parent_step_id ? byId.get(cur.parent_step_id) : null;
  }
  return chain.reverse();
}

/**
 * Inspect all steps in a trail tree to surface sibling branches (forks) along the active lineage,
 * plus any child branches descending from the currently selected ancestor step.
 */
export function computeTrailBranchGroups(steps, activeStep) {
  if (!Array.isArray(steps) || !steps.length || !activeStep) return [];
  const byId = new Map(steps.map((s) => [s.id, s]));
  /** @type {Map<string, any[]>} */
  const childrenByParent = new Map();
  for (const s of steps) {
    const pid = s.parent_step_id && byId.has(s.parent_step_id) ? s.parent_step_id : "";
    if (!childrenByParent.has(pid)) childrenByParent.set(pid, []);
    childrenByParent.get(pid).push(s);
  }

  const lineage = buildLineage(steps, activeStep);
  const lineageIds = new Set(lineage.map((s) => s.id));
  const groups = [];

  const rootSiblings = childrenByParent.get("") || [];
  if (rootSiblings.length >= 2) {
    groups.push({
      parentId: "",
      parentLabel: "Start",
      isRoot: true,
      branches: rootSiblings,
      activeBranchId: lineage[0]?.id || activeStep.id,
    });
  }

  for (const ancestor of lineage) {
    const kids = childrenByParent.get(ancestor.id) || [];
    const isActiveStep = ancestor.id === activeStep.id;
    if (kids.length >= 2 || (isActiveStep && kids.length >= 1)) {
      const onPathChild = kids.find((k) => lineageIds.has(k.id));
      groups.push({
        parentId: ancestor.id,
        parentLabel: ancestor.label || "Step",
        isRoot: false,
        branches: kids,
        activeBranchId: onPathChild ? onPathChild.id : "",
      });
    }
  }
  return groups;
}

function formatRefinerBadges(refiners) {
  if (!refiners || typeof refiners !== "object") return [];
  const out = [];
  if (refiners.length) {
    out.push({ label: String(refiners.length), accent: false });
  }
  if (refiners.era) {
    out.push({ label: String(refiners.era), accent: false });
  }
  if (refiners.familiarity) {
    const raw = String(refiners.familiarity);
    out.push({
      label: raw.toLowerCase().includes("deep cut") ? "Deep Cuts" : raw,
      accent: true,
    });
  }
  if (refiners.mood) {
    out.push({ label: String(refiners.mood), accent: false });
  }
  return out;
}

function closeTrailMoreMenu() {
  closeActionMenu();
}

export function renderTrailView() {
  const trail = state.activeTrail;
  const step = getActiveStep();
  if (!trail || !step) return;
  closeTrailMoreMenu();

  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("panel-explore");
  preserveViewportState(
    scroller,
    () => {
      const titleEl = $("trail-title");
      if (titleEl) titleEl.textContent = trail.title;
      const metaEl = $("trail-meta");
      if (metaEl) metaEl.textContent = `${trail.medium === "book" ? "Books" : "Movies"} · ${step.label}`;

      const crumbs = $("trail-breadcrumbs");
      const lineage = buildLineage(trail.steps || [], step);
      if (crumbs) {
        crumbs.replaceChildren();
        lineage.forEach((s, idx) => {
          if (idx > 0) {
            const sep = document.createElement("span");
            sep.className = "crumb-sep";
            sep.setAttribute("aria-hidden", "true");
            sep.append(tbIcon("chevron-right", "sm"));
            crumbs.append(sep);
          }
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `crumb-btn${s.id === step.id ? " active" : ""}`;
          btn.dataset.focusKey = `crumb:${s.id}`;
          btn.textContent = s.label;
          btn.addEventListener("click", () => {
            state.activeStepId = s.id;
            renderTrailView();
            appHooks.syncHash?.();
          });
          crumbs.append(btn);
        });
      }

      const refinersWrap = $("trail-refiners");
      if (refinersWrap) {
        refinersWrap.replaceChildren();
        const badges = formatRefinerBadges(trail.refiners);
        refinersWrap.hidden = badges.length === 0;
        for (const b of badges) {
          const el = document.createElement("span");
          el.className = b.accent ? "badge pill-accent" : "badge";
          el.textContent = b.label;
          refinersWrap.append(el);
        }
      }

      const branchRailWrap = $("trail-branch-rail");
      if (branchRailWrap) {
        branchRailWrap.replaceChildren();
        const groups = computeTrailBranchGroups(trail.steps || [], step);
        branchRailWrap.hidden = groups.length === 0;
        for (const group of groups) {
          const row = document.createElement("div");
          row.className = "branch-rail";
          row.setAttribute("role", "group");
          row.setAttribute(
            "aria-label",
            group.isRoot ? "Starting trail rounds" : `Forks from ${group.parentLabel}`,
          );

          const labelEl = document.createElement("span");
          labelEl.className = "branch-rail-label";
          const txt = document.createElement("span");
          txt.textContent = group.isRoot
            ? `Starting rounds (${group.branches.length}):`
            : `Forks from ${group.parentLabel} (${group.branches.length}):`;
          labelEl.append(tbIcon("arrow-right", "sm"), txt);

          const chips = document.createElement("div");
          chips.className = "branch-rail-chips";
          for (const branch of group.branches) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "tb-chip";
            btn.dataset.focusKey = `branch:${branch.id}`;
            btn.setAttribute("aria-pressed", String(branch.id === group.activeBranchId));
            const bSpan = document.createElement("span");
            bSpan.textContent = branch.label;
            btn.append(bSpan);
            btn.addEventListener("click", () => {
              state.activeStepId = branch.id;
              renderTrailView();
              appHooks.syncHash?.();
            });
            chips.append(btn);
          }

          row.append(labelEl, chips);
          branchRailWrap.append(row);
        }
      }

      const pivotWrap = $("pivot-chips");
      if (pivotWrap) {
        pivotWrap.replaceChildren();
        for (const chip of step.pivot_chips || []) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "tb-chip";
          const span = document.createElement("span");
          span.textContent = chip;
          btn.append(span);
          btn.addEventListener("click", () => refineExploration({ steerPrompt: chip, label: chip }));
          pivotWrap.append(btn);
        }
      }

      const grid = $("picks-grid");
      if (!grid) return;
      grid.replaceChildren();
      const maxLen = parseLengthRefinerLimit(trail.refiners?.length, trail.medium);
      const visiblePicks = (step.picks || []).filter((p) => {
        const st = p._loggedStatus || p.library_status || "";
        if (st === "consumed" || st === "passed") return false;
        if (maxLen !== null) {
          const parsedLen = parseLengthValue(p.runtime_or_pages, p.medium || trail.medium);
          if (parsedLen !== null && parsedLen > maxLen) return false;
        }
        return true;
      });
      if (!visiblePicks.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        msg.textContent = "All picks handled. Reroll or refine above.";
        const rerollNow = document.createElement("button");
        rerollNow.type = "button";
        rerollNow.className = "btn btn-ai btn-sm";
        setLabelWithRobotIcon(rerollNow, "Reroll 4");
        rerollNow.addEventListener("click", () => refineExploration({ reroll: true }));
        empty.append(msg, rerollNow);
        grid.append(empty);
        return;
      }
      for (const pick of visiblePicks) {
        grid.append(buildPickCard(pick));
      }
    },
    { focusContainer: panel },
  );
}

function makePickCoverPlaceholder(pick) {
  return buildCoverMonogramTile(pick, { className: "pick-cover-placeholder" });
}

function deepLookCacheKey(pick) {
  const trailId = state.activeTrail?.id || "";
  const stepId = state.activeStepId || "";
  const title = String(pick?.title || "").trim().toLowerCase();
  const creator = String(pick?.creator || "").trim().toLowerCase();
  return `${trailId}|${stepId}|${pick?.medium || ""}|${title}|${creator}`;
}

function normalizeCopyText(raw) {
  return String(raw || "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

export function renderProgramNotesContent(bodyEl, info, pick, onForkAngle = null) {
  bodyEl.replaceChildren();

  const descNorm = normalizeCopyText(pick?.description);
  const whyNorm = normalizeCopyText(pick?.why_it_fits);
  const isDuplicateSynopsis = (text) => {
    const norm = normalizeCopyText(text);
    if (!norm) return true;
    return Boolean((descNorm && norm === descNorm) || (whyNorm && norm === whyNorm));
  };

  if (info?.pitch && !isDuplicateSynopsis(info.pitch)) {
    const row = document.createElement("div");
    row.className = "pn-row";
    const lbl = document.createElement("span");
    lbl.className = "pn-label";
    lbl.textContent = "Craft & Voice";
    const val = document.createElement("p");
    val.className = "pn-text";
    val.textContent = info.pitch;
    row.append(lbl, val);
    bodyEl.append(row);
  }

  if (info?.pacing_and_mood && !isDuplicateSynopsis(info.pacing_and_mood)) {
    const row = document.createElement("div");
    row.className = "pn-row";
    const lbl = document.createElement("span");
    lbl.className = "pn-label";
    lbl.textContent = "Tempo & Mood";
    const val = document.createElement("p");
    val.className = "pn-text";
    val.textContent = info.pacing_and_mood;
    row.append(lbl, val);
    bodyEl.append(row);
  }

  if (info?.taste_alignment && !isDuplicateSynopsis(info.taste_alignment)) {
    const caveat = document.createElement("div");
    caveat.className = "pn-caveat";
    const strong = document.createElement("strong");
    strong.textContent = "Taste fit & caveats: ";
    caveat.append(strong, document.createTextNode(info.taste_alignment));
    bodyEl.append(caveat);
  }

  const angles = Array.isArray(info?.branch_angles) ? info.branch_angles.filter(Boolean) : [];
  if (angles.length > 0) {
    const row = document.createElement("div");
    row.className = "pn-row";
    const lbl = document.createElement("span");
    lbl.className = "pn-label";
    lbl.textContent = "Fork trail on a specific thread";
    const wrap = document.createElement("div");
    wrap.className = "pn-branches";
    for (const angle of angles) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-sm pn-branch-chip";
      const txt = document.createElement("span");
      txt.textContent = angle;
      btn.append(tbIcon("chevron-right", "sm"), txt);
      btn.addEventListener("click", () => {
        if (typeof onForkAngle === "function") {
          onForkAngle(angle);
          return;
        }
        refineExploration({
          anchorTitle: pick.title,
          anchorCreator: pick.creator || "",
          label: angle,
          steerPrompt: `Explore this specific thread from ${pick.title}: ${angle}`,
        });
      });
      wrap.append(btn);
    }
    row.append(lbl, wrap);
    bodyEl.append(row);
  }

  return bodyEl.childElementCount > 0;
}

function buildProgramNotesDisclosure(pick) {
  const details = document.createElement("details");
  details.className = "tb-disclosure pick-program-notes";

  const summary = document.createElement("summary");
  const label = document.createElement("span");
  label.className = "pn-summary-label";
  label.textContent = "Program Notes";
  const tag = document.createElement("span");
  tag.className = "badge pn-summary-tag";
  tag.textContent = "Spoiler-free";
  summary.append(label, tag);

  const body = document.createElement("div");
  body.className = "pn-body";

  const cacheKey = deepLookCacheKey(pick);
  let loading = false;

  const applyNotes = (info) => {
    const hasDistinct = renderProgramNotesContent(body, info, pick);
    if (!hasDistinct) {
      details.open = false;
      details.hidden = true;
      state.openProgramNotes?.delete(cacheKey);
    } else {
      details.hidden = false;
    }
  };

  const fetchNotes = async () => {
    if (loading) return;
    if (state.deepLookCache?.has(cacheKey)) {
      applyNotes(state.deepLookCache.get(cacheKey));
      return;
    }
    loading = true;
    body.replaceChildren();
    const loadingRow = document.createElement("div");
    loadingRow.className = "pn-loading muted tiny";
    const prog = document.createElement("progress");
    prog.className = "tb-spinner tb-spinner-sm";
    prog.setAttribute("aria-label", "Loading program notes");
    const msg = document.createElement("span");
    msg.textContent = "Drafting spoiler-free program notes...";
    loadingRow.append(prog, msg);
    body.append(loadingRow);

    try {
      const data = await apiJson("/api/explore/deep-look", {
        method: "POST",
        body: JSON.stringify({
          medium: pick.medium || state.medium,
          title: pick.title,
          creator: pick.creator || "",
          release_year: pick.release_year || null,
          description: pick.description || "",
        }),
      });
      const info = data?.deep_look;
      if (!info) throw new Error("Program notes unavailable.");
      state.deepLookCache?.set(cacheKey, info);
      applyNotes(info);
    } catch (err) {
      body.replaceChildren();
      const errWrap = document.createElement("div");
      errWrap.className = "pn-error";
      const errMsg = document.createElement("span");
      errMsg.className = "muted tiny";
      errMsg.textContent = err?.message || "Could not load program notes.";
      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn btn-ghost btn-sm";
      const retrySpan = document.createElement("span");
      retrySpan.textContent = "Retry";
      retryBtn.append(tbIcon("retry", "sm"), retrySpan);
      retryBtn.addEventListener("click", () => {
        void fetchNotes();
      });
      errWrap.append(errMsg, retryBtn);
      body.append(errWrap);
    } finally {
      loading = false;
    }
  };

  if (state.deepLookCache?.has(cacheKey)) {
    applyNotes(state.deepLookCache.get(cacheKey));
  }
  if (!details.hidden && state.openProgramNotes?.has(cacheKey)) {
    details.open = true;
    if (!state.deepLookCache?.has(cacheKey)) {
      void fetchNotes();
    }
  }

  details.addEventListener("toggle", () => {
    if (details.open) {
      state.openProgramNotes?.add(cacheKey);
      void fetchNotes();
    } else {
      state.openProgramNotes?.delete(cacheKey);
    }
  });

  details.append(summary, body);
  return details;
}

export function buildPickCard(pick) {
  const isBook = pick.medium === "book";
  const isAdded = Boolean(
    pick.on_shelf || pick._loggedStatus === "want" || pick.library_status === "want",
  );
  const card = document.createElement("article");
  card.className = "pick-card";
  if (isAdded) card.classList.add("is-logged");

  const top = document.createElement("div");
  top.className = "pick-top";

  const coverUrl = safeHttpUrl(pick.cover_url);
  if (coverUrl) {
    const img = document.createElement("img");
    img.className = "pick-cover";
    img.src = coverUrl;
    img.alt = `${pick.title} cover`;
    img.loading = "lazy";
    img.onerror = () => img.replaceWith(makePickCoverPlaceholder(pick));
    top.append(img);
  } else {
    top.append(makePickCoverPlaceholder(pick));
  }

  const head = document.createElement("header");
  head.className = "pick-header";

  const badges = document.createElement("div");
  badges.className = "pick-badges";
  for (const g of (pick.genres || []).slice(0, 2)) {
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = g;
    badges.append(b);
  }
  if (isAdded) {
    const shelfBadge = document.createElement("span");
    shelfBadge.className = "badge pill-ok";
    shelfBadge.textContent = "In Library";
    badges.append(shelfBadge);
  }
  head.append(badges);

  const h3 = document.createElement("h3");
  h3.className = "pick-title";
  h3.textContent = pick.title;
  head.append(h3);

  const bylineParts = [
    pick.creator,
    pick.release_year ? String(pick.release_year) : "",
    pick.runtime_or_pages || "",
  ].filter(Boolean);
  const byline = document.createElement("div");
  byline.className = "pick-byline";
  byline.textContent = bylineParts.join(" · ");
  head.append(byline);

  if (pick.subgenre) {
    const subg = document.createElement("div");
    subg.className = "muted tiny";
    subg.textContent = pick.subgenre;
    head.append(subg);
  }

  top.append(head);
  card.append(top);

  if (pick.why_it_fits) {
    const why = document.createElement("p");
    why.className = "pick-why";
    why.textContent = pick.why_it_fits;
    card.append(why);
  }

  if (pick.description) {
    const desc = document.createElement("p");
    desc.className = "pick-desc";
    desc.textContent = pick.description;
    card.append(desc);
  }

  if (pick.vibe_tags?.length) {
    const vibes = document.createElement("div");
    vibes.className = "pick-vibe-line";
    vibes.textContent = pick.vibe_tags.join(" · ");
    card.append(vibes);
  }

  const rawTrailerUrl = !isBook ? safeHttpUrl(pick.trailer_url) : "";
  const realTrailerUrl =
    rawTrailerUrl && !isSyntheticTrailerSearchUrl(rawTrailerUrl) ? rawTrailerUrl : "";
  const trailerUrl = realTrailerUrl || (!isBook ? youtubeTrailerSearchUrl(pick) : "");
  const googleUrl = googleSearchUrl(pick);
  if (trailerUrl || googleUrl) {
    const links = document.createElement("div");
    links.className = "pick-links";
    if (trailerUrl) {
      const a = document.createElement("a");
      a.href = trailerUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = realTrailerUrl ? "Trailer" : "Search Trailer";
      a.append(lbl, tbIcon("external", "sm"));
      links.append(a);
    }
    if (googleUrl) {
      const g = document.createElement("a");
      g.href = googleUrl;
      g.target = "_blank";
      g.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = "Google";
      g.append(lbl, tbIcon("external", "sm"));
      links.append(g);
    }
    card.append(links);
  }

  card.append(buildProgramNotesDisclosure(pick));

  const drawer = document.createElement("div");
  drawer.className = "tb-card-drawer";
  drawer.hidden = true;

  const ratingStrip = document.createElement("div");
  ratingStrip.className = "rating-strip";
  ratingStrip.setAttribute("role", "group");
  ratingStrip.setAttribute("aria-label", isBook ? "Rate book" : "Rate movie");
  ratingStrip.hidden = true;

  const passStrip = document.createElement("div");
  passStrip.className = "pass-strip";
  passStrip.hidden = true;

  /** @type {HTMLButtonElement | null} */
  let consumedBtnRef = null;
  const syncDrawer = () => {
    drawer.hidden = Boolean(ratingStrip.hidden && passStrip.hidden);
    if (consumedBtnRef) {
      consumedBtnRef.setAttribute("aria-pressed", String(!ratingStrip.hidden));
    }
  };

  for (const r of RATING_TIERS) {
    const rb = document.createElement("button");
    rb.type = "button";
    rb.className = "rating-btn";
    rb.dataset.ratingTier = r.tier;
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = r.emoji;
    const lbl = document.createElement("span");
    lbl.textContent = r.value;
    rb.append(em, lbl);
    rb.addEventListener("click", async () => {
      ratingStrip.hidden = true;
      syncDrawer();
      await savePickAction(pick, "consumed", r.value);
    });
    ratingStrip.append(rb);
  }

  const pLabel = document.createElement("span");
  pLabel.className = "pass-strip-label muted tiny";
  pLabel.textContent = "Why pass?";
  const pBtns = document.createElement("div");
  pBtns.className = "pass-strip-btns";
  for (const [code, label] of [
    ["not_mood", "Not the mood"],
    ["not_taste", "Not my taste"],
    ["too_long", "Too long"],
  ]) {
    const pb = document.createElement("button");
    pb.type = "button";
    pb.className = "rating-btn";
    pb.textContent = label;
    pb.addEventListener("click", async () => {
      passStrip.hidden = true;
      syncDrawer();
      await savePickAction(pick, "passed", "", code);
    });
    pBtns.append(pb);
  }
  passStrip.append(pLabel, pBtns);
  drawer.append(ratingStrip, passStrip);

  const actionsBar = createCardActions({
    ariaLabel: `Actions for ${pick.title}`,
    moreLabel: `More actions for ${pick.title}`,
    primary: [
      {
        label: isAdded ? "Added" : "Add",
        variant: isAdded ? "default" : "primary",
        disabled: isAdded,
        onClick: () => savePickAction(pick, "want", ""),
      },
      {
        label: isBook ? "Read" : "Watched",
        pressed: false,
        onClick: (_ev, btn) => {
          consumedBtnRef = btn;
          passStrip.hidden = true;
          ratingStrip.hidden = !ratingStrip.hidden;
          syncDrawer();
        },
      },
    ],
    overflow: [
      {
        label: "More like this",
        icon: "robot",
        tone: "accent",
        onSelect: () =>
          refineExploration({
            anchorTitle: pick.title,
            anchorCreator: pick.creator || "",
            label: `Like ${pick.title}`,
            steerPrompt: `Find 4 picks with the specific appeal of ${pick.title}`,
          }),
      },
      { divider: true },
      {
        label: "Pass…",
        icon: "ban",
        tone: "danger",
        onSelect: () => {
          ratingStrip.hidden = true;
          passStrip.hidden = !passStrip.hidden;
          syncDrawer();
        },
      },
    ],
  });

  const footer = document.createElement("footer");
  footer.className = "pick-footer";
  footer.append(actionsBar, drawer);

  card.append(footer);
  return card;
}

async function savePickAction(pick, status, rating = "", passReason = "") {
  if (pick._saving) return;
  pick._saving = true;
  const prevState = {
    library_status: pick.library_status,
    _loggedStatus: pick._loggedStatus,
    on_shelf: pick.on_shelf,
  };
  pick.library_status = status;
  pick._loggedStatus = status;
  if (status === "want") pick.on_shelf = true;
  renderTrailView();

  try {
    const res = await apiJson("/api/library", {
      method: "POST",
      body: JSON.stringify({
        medium: pick.medium,
        title: pick.title,
        creator: pick.creator || "",
        translator: pick.translator || "",
        release_year: pick.release_year || null,
        genres: pick.genres || [],
        subgenre: pick.subgenre || "",
        description: pick.description || "",
        cover_url: safeHttpUrl(pick.cover_url),
        trailer_url:
          pick.medium === "movie" && !isSyntheticTrailerSearchUrl(pick.trailer_url)
            ? safeHttpUrl(pick.trailer_url)
            : "",
        runtime_or_pages: pick.runtime_or_pages || "",
        status,
        rating,
        pass_reason: passReason,
        source: "explore",
        item_id: pick.library_id || null,
      }),
    });
    pick.library_id = res.item.id;
    if (status === "consumed" && res.sync_queued) {
      const verb = pick.medium === "book" ? "Read" : "Watched";
      const syncTarget = state.sync?.name || "connector";
      showToast(`Logged "${pick.title}" (${rating || verb}) — syncing to ${syncTarget}.`, {
        tone: "ok",
      });
    }
    const tasteData = await apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`);
    state.taste = tasteData.taste;
    state.trails = tasteData.trails || state.trails;
    state.sync = tasteData.sync;
    appHooks.updateCountsUi?.();
    appHooks.renderSyncBadges?.();
  } catch (err) {
    pick.library_status = prevState.library_status;
    pick._loggedStatus = prevState._loggedStatus;
    pick.on_shelf = prevState.on_shelf;
    renderTrailView();
    showToast(err.message || "Could not save item.", { tone: "danger" });
  } finally {
    pick._saving = false;
  }
}

export function wireExploreEvents() {
  $("seed-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("seed-input").value.trim();
    if (!q) return;
    startExploration({ query: q });
  });
  $("surprise-btn").addEventListener("click", () => startExploration({ surprise: true }));

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".refiner-chip")).forEach((chip) => {
    chip.addEventListener("click", () => {
      const key = chip.dataset.refiner;
      const val = chip.dataset.value;
      if (state.refiners[key] === val) {
        state.refiners[key] = "";
        chip.setAttribute("aria-pressed", "false");
      } else {
        document.querySelectorAll(`.refiner-chip[data-refiner="${key}"]`).forEach((c) => {
          c.setAttribute("aria-pressed", "false");
        });
        state.refiners[key] = val;
        chip.setAttribute("aria-pressed", "true");
      }
    });
  });

  $("include-shelf-toggle").addEventListener("change", (e) => {
    state.refiners.include_shelf = Boolean(e.target.checked);
  });

  $("back-to-home-btn").addEventListener("click", () => {
    closeTrailMoreMenu();
    state.activeTrail = null;
    state.activeStepId = "";
    renderExploreView();
    resetMainScroll();
    appHooks.syncHash?.();
  });
  $("reroll-btn").addEventListener("click", () => {
    closeTrailMoreMenu();
    refineExploration({ reroll: true });
  });
  const deleteActiveTrail = async () => {
    closeTrailMoreMenu();
    if (!state.activeTrail) return;
    const ok = await confirmDialog({
      title: "Delete trail",
      message: `Delete exploration trail "${state.activeTrail.title}"?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/trails/${encodeURIComponent(state.activeTrail.id)}`, { method: "DELETE" });
    state.activeTrail = null;
    state.activeStepId = "";
    await refreshAllData();
    resetMainScroll();
    appHooks.syncHash?.({ push: false });
  };

  const moreBtn = $("trail-more-btn");
  if (moreBtn) {
    moreBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openActionMenu(
        moreBtn,
        [
          {
            label: "Delete trail",
            icon: "trash",
            tone: "danger",
            onSelect: () => void deleteActiveTrail(),
          },
        ],
        {
          ariaLabel: "More trail actions",
          keyboard: e.detail === 0,
        },
      );
    });
  }
  $("delete-trail-btn")?.addEventListener("click", () => void deleteActiveTrail());
  $("custom-steer-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const steer = $("custom-steer-input").value.trim();
    if (!steer) return;
    $("custom-steer-input").value = "";
    refineExploration({ steerPrompt: steer });
  });
}
