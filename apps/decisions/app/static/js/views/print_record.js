/* Decisions — 1-Page Printable Decision Record (CORE-1 Print Kit + printSection) */

import { printSection } from "toolbox-ui";
import { $, formatShortDate } from "../dom.js";
import { modeLabel, REVERSIBILITY_META } from "../state.js";

const OUTCOME_LABELS = {
  glad: "Glad I chose it",
  mixed: "Mixed",
  regret: "Would pick differently",
};

const WORRY_LABELS = {
  no: "Worry did not happen",
  partly: "Worry partly happened",
  yes: "Worry happened",
};

/**
 * Populate the hidden print-only `.tb-print-sheet` dossier for the active decision.
 * Uses CORE-1 classes (`.tb-print-header`, `.tb-print-cols-2`, `.tb-print-keep`).
 *
 * @param {HTMLElement | null} slot
 * @param {any} dec
 * @param {any} analysis
 */
export function renderDecisionPrintSheet(slot, dec, analysis) {
  if (!slot) return;
  slot.replaceChildren();
  if (!dec) return;

  const revMeta = REVERSIBILITY_META[dec.reversibility] || REVERSIBILITY_META.two_way;
  const options = Array.isArray(dec.options) ? dec.options : [];
  const criteria = Array.isArray(dec.criteria) ? dec.criteria : [];
  const parked = Array.isArray(dec.parked) ? dec.parked : [];
  const outcomes = Array.isArray(dec.outcomes) ? dec.outcomes : [];
  const rankings = Array.isArray(analysis?.rankings) ? analysis.rankings : [];
  const rankById = new Map(rankings.map((r) => [r.option_id, r]));
  const stress = dec.stress_test || {};

  const chosenOpt = options.find((o) => o.id === dec.chosen_option_id) || null;
  const leaderRank = rankings.find((r) => !r.dealbreaker_failed && r.weighted_score !== null) || rankings[0] || null;
  const runnerUpRank =
    rankings.find(
      (r) =>
        r.option_id !== (chosenOpt?.id || leaderRank?.option_id) &&
        !r.dealbreaker_failed &&
        r.weighted_score !== null,
    ) || null;

  // 1. Header rule
  const header = document.createElement("header");
  header.className = "tb-print-header";

  const headLeft = document.createElement("div");
  const eyebrow = document.createElement("div");
  eyebrow.className = "eyebrow";
  eyebrow.textContent = `Decision Record · ${revMeta.label} · ${modeLabel(dec.mode)}`;
  const h2 = document.createElement("h2");
  h2.className = "print-record-title";
  h2.textContent = dec.title || "Decision Record";
  headLeft.append(eyebrow, h2);
  if (dec.core_question && dec.core_question !== dec.title) {
    const q = document.createElement("p");
    q.className = "muted tiny";
    q.textContent = dec.core_question;
    headLeft.append(q);
  }

  const headRight = document.createElement("div");
  headRight.className = "print-record-meta num tiny";
  const statusLabel =
    dec.status === "decided" ? "Decided" : dec.status === "archived" ? "Archived" : "In Progress";
  const metaLines = [];
  if (dec.decided_at) {
    metaLines.push(`${statusLabel} ${formatShortDate(dec.decided_at)}`);
  } else {
    metaLines.push(`${statusLabel} · Updated ${formatShortDate(dec.updated_at)}`);
  }
  if (dec.confidence !== null && dec.confidence !== undefined) {
    metaLines.push(`Confidence: ${dec.confidence} / 5`);
  }
  if (dec.deadline) {
    metaLines.push(`Deadline: ${dec.deadline}`);
  }
  for (const line of metaLines) {
    const div = document.createElement("div");
    div.textContent = line;
    headRight.append(div);
  }

  header.append(headLeft, headRight);
  slot.append(header);

  // 2. Two-column core summary (Chosen/Leading Option + Commitment & Safeguard)
  const cols = document.createElement("div");
  cols.className = "tb-print-cols-2";

  const choiceBox = document.createElement("section");
  choiceBox.className = "print-box tb-print-keep";
  const choiceLbl = document.createElement("strong");
  choiceLbl.className = "eyebrow";
  choiceLbl.textContent = chosenOpt ? "Chosen Option" : "Current Standing";
  choiceBox.append(choiceLbl);

  const primaryOpt = chosenOpt || (leaderRank ? options.find((o) => o.id === leaderRank.option_id) : null);
  const primaryRank = primaryOpt ? rankById.get(primaryOpt.id) : leaderRank;
  const primaryLine = document.createElement("div");
  primaryLine.className = "print-primary-value";
  if (primaryOpt) {
    const scoreStr =
      primaryRank?.weighted_score !== null && primaryRank?.weighted_score !== undefined
        ? ` (${Number(primaryRank.weighted_score).toFixed(1)} / 100)`
        : "";
    primaryLine.textContent = `${primaryOpt.title}${scoreStr}`;
  } else {
    primaryLine.textContent = "Not selected yet";
  }
  choiceBox.append(primaryLine);

  if (runnerUpRank) {
    const ru = document.createElement("p");
    ru.className = "tiny muted";
    ru.textContent = `Runner-up: ${runnerUpRank.title} (${Number(runnerUpRank.weighted_score).toFixed(1)} / 100)`;
    choiceBox.append(ru);
  }
  if (analysis?.key_driver) {
    const kd = analysis.key_driver;
    const kdLine = document.createElement("p");
    kdLine.className = "tiny muted";
    kdLine.textContent = `Key driver: ${kd.criterion_name} (+${Number(kd.swing_points).toFixed(1)} pts for ${kd.favors_title})`;
    choiceBox.append(kdLine);
  }

  const commitBox = document.createElement("section");
  commitBox.className = "print-box tb-print-keep";
  const commitLbl = document.createElement("strong");
  commitLbl.className = "eyebrow";
  commitLbl.textContent = "Commitment & Safeguard";
  commitBox.append(commitLbl);

  const commitRows = [];
  if (dec.first_step) {
    commitRows.push(`First step: ${dec.first_step} ${dec.first_step_done ? "[Done]" : "[Open]"}`);
  }
  if (dec.pivot_trigger) {
    commitRows.push(`Reconsider if: ${dec.pivot_trigger}`);
  }
  if (dec.revisit_date) {
    commitRows.push(`Revisit date: ${dec.revisit_date}`);
  }
  if (dec.good_enough_bar) {
    commitRows.push(`Good-enough bar: ${dec.good_enough_bar}`);
  }
  if (commitRows.length === 0) {
    commitRows.push("No commitment details recorded yet.");
  }
  for (const line of commitRows) {
    const p = document.createElement("p");
    p.className = "tiny";
    p.textContent = line;
    commitBox.append(p);
  }

  cols.append(choiceBox, commitBox);
  slot.append(cols);

  // 3. Future-Me Memo (or Brain Dump excerpt when active)
  if (dec.decision_reason || dec.brain_dump) {
    const memoBox = document.createElement("section");
    memoBox.className = "print-box tb-print-keep";
    const memoLbl = document.createElement("strong");
    memoLbl.className = "eyebrow";
    memoLbl.textContent = dec.decision_reason ? "Future-Me Memo" : "Context Notes";
    const memoText = document.createElement("p");
    memoText.className = "tiny";
    memoText.textContent = dec.decision_reason || String(dec.brain_dump || "").slice(0, 600);
    memoBox.append(memoLbl, memoText);
    slot.append(memoBox);
  }

  // 4. Options & Priorities Comparison Summary
  if (options.length > 0 || criteria.length > 0) {
    const detailCols = document.createElement("div");
    detailCols.className = "tb-print-cols-2";

    if (options.length > 0) {
      const optBox = document.createElement("section");
      optBox.className = "print-box tb-print-keep";
      const lbl = document.createElement("strong");
      lbl.className = "eyebrow";
      lbl.textContent = "Options Considered";
      const ul = document.createElement("ul");
      ul.className = "print-list";
      for (const opt of options) {
        const li = document.createElement("li");
        const r = rankById.get(opt.id);
        const parts = [opt.title];
        if (opt.id === dec.chosen_option_id) parts.push("[Chosen]");
        if (opt.status === "eliminated") parts.push("[Ruled out]");
        if (r?.weighted_score !== null && r?.weighted_score !== undefined) {
          parts.push(`— ${Number(r.weighted_score).toFixed(1)}/100`);
        }
        if (r?.dealbreaker_failed) parts.push("(Fails must-have)");
        if (opt.gut_note) parts.push(`· Gut: ${opt.gut_note}`);
        li.textContent = parts.join(" ");
        ul.append(li);
      }
      optBox.append(lbl, ul);
      detailCols.append(optBox);
    }

    if (criteria.length > 0) {
      const critBox = document.createElement("section");
      critBox.className = "print-box tb-print-keep";
      const lbl = document.createElement("strong");
      lbl.className = "eyebrow";
      lbl.textContent = "Priorities & Weights";
      const ul = document.createElement("ul");
      ul.className = "print-list";
      const sortedCrits = criteria.toSorted((a, b) => Number(b.weight) - Number(a.weight));
      for (const c of sortedCrits) {
        const li = document.createElement("li");
        const db = c.is_dealbreaker ? " · Must-Have" : "";
        li.textContent = `${c.name} (${c.weight}/5${db})`;
        ul.append(li);
      }
      critBox.append(lbl, ul);
      detailCols.append(critBox);
    }

    slot.append(detailCols);
  }

  // 5. Premortem, Worries Jar & Logged Outcome Check-Ins
  const hasStress = Boolean(stress.premortem || stress.mitigation || stress.info_check);
  if (hasStress || parked.length > 0 || outcomes.length > 0) {
    const logBox = document.createElement("section");
    logBox.className = "print-box tb-print-keep";
    const lbl = document.createElement("strong");
    lbl.className = "eyebrow";
    lbl.textContent = "Premortem, Worries & Outcome Check-Ins";
    logBox.append(lbl);

    if (stress.premortem) {
      const p = document.createElement("p");
      p.className = "tiny";
      p.textContent = `Main risk (premortem): ${stress.premortem}`;
      logBox.append(p);
    }
    if (stress.mitigation) {
      const p = document.createElement("p");
      p.className = "tiny";
      p.textContent = `Safeguard: ${stress.mitigation}`;
      logBox.append(p);
    }
    if (stress.info_check) {
      const p = document.createElement("p");
      p.className = "tiny";
      p.textContent = `15-min info check ${stress.info_check_done ? "[Done]" : "[Open]"}: ${stress.info_check}`;
      logBox.append(p);
    }
    if (parked.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "print-list";
      for (const item of parked.slice(0, 8)) {
        const li = document.createElement("li");
        const mark = item.resolved ? "[Settled]" : "[Open]";
        li.textContent = `${mark} (${item.kind}) ${item.text}`;
        ul.append(li);
      }
      logBox.append(ul);
    }
    for (const o of outcomes.slice(0, 5)) {
      const p = document.createElement("p");
      p.className = "tiny";
      const dateStr = formatShortDate(o.reviewed_at);
      const rLabel = OUTCOME_LABELS[o.outcome_rating] || o.outcome_rating;
      const wLabel = WORRY_LABELS[o.worry_happened] || o.worry_happened;
      const takeaway = o.takeaway ? ` — ${o.takeaway}` : "";
      p.textContent = `Check-In (${dateStr}): ${rLabel} · ${wLabel}${takeaway}`;
      logBox.append(p);
    }
    slot.append(logBox);
  }
}

/**
 * Render and print the isolated 1-page Decision Record using CORE-1 `printSection()`.
 * @param {any} dec
 * @param {any} analysis
 * @returns {boolean}
 */
export function printDecisionRecord(dec, analysis) {
  const sheet = $("decision-print-sheet");
  if (!sheet || !dec) return false;
  renderDecisionPrintSheet(sheet, dec, analysis);
  return printSection(sheet, { title: `${dec.title || "Decision"} — Decision Record` });
}
