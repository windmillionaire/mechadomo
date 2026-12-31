/* Decisions — Pure Client-Side Sensitivity, Contribution Breakdown & Cycle Helpers */

/** @type {Record<string, number>} */
export const GUT_ORDER = { relief: 2, neutral: 1, "": 0, dread: -1 };

/**
 * Map criterion index to CORE-4 categorical series slot (`1..6`).
 * @param {number} index
 * @returns {number}
 */
export function seriesIndexForCriterion(index) {
  return (Math.max(0, Number(index) || 0) % 6) + 1;
}

/**
 * Stable signature for saved criteria IDs and weights.
 * @param {Array<{ id: string, weight?: number }>} criteria
 * @returns {string}
 */
export function weightsSignature(criteria) {
  return (criteria || []).map((c) => `${c.id}:${clampWeight(c.weight)}`).join(",");
}

/**
 * Clamp a criterion weight to integer `1..5`.
 * @param {unknown} value
 * @returns {number}
 */
export function clampWeight(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 3;
  return Math.max(1, Math.min(5, Math.round(num)));
}

/**
 * Evaluate per-criterion contributions, weighted scores, ranking order, closeness,
 * and key driver using an arbitrary weight map — mirroring `app/analytics.py:evaluate_decision`.
 *
 * @param {Array<any>} baseRankings
 * @param {Array<any>} criteria
 * @param {Record<string, number>} weightMap
 * @returns {{
 *   rankings: Array<any>,
 *   leader: any | null,
 *   runnerUp: any | null,
 *   gapPoints: number | null,
 *   closeness: string,
 *   keyDriver: {
 *     criterion_id: string,
 *     criterion_name: string,
 *     swing_points: number,
 *     favors_option_id: string,
 *     favors_title: string,
 *   } | null,
 * }}
 */
export function evaluateWhatIf(baseRankings, criteria, weightMap) {
  const critList = Array.isArray(criteria) ? criteria : [];
  const rows = (baseRankings || []).map((r) => {
    const per = r.per_criterion || {};
    let weightedSum = 0;
    let weightTotal = 0;
    /** @type {Record<string, { points: number, score: number, normalized: number, weight: number }>} */
    const contributions = {};

    for (const c of critList) {
      const entry = per[c.id];
      if (!entry) continue;
      const w = clampWeight(weightMap?.[c.id] ?? c.weight);
      const rawScore = Math.max(1, Math.min(5, Number(entry.score) || 3));
      const norm = Number.isFinite(Number(entry.normalized)) ? Number(entry.normalized) : (rawScore - 1) * 25;
      weightedSum += norm * w;
      weightTotal += w;
      contributions[c.id] = { points: 0, score: rawScore, normalized: norm, weight: w };
    }

    const weightedScore = weightTotal > 0 ? Math.round((weightedSum / weightTotal) * 10) / 10 : null;
    if (weightTotal > 0) {
      for (const cid of Object.keys(contributions)) {
        const entry = contributions[cid];
        entry.points = (entry.normalized * entry.weight) / weightTotal;
      }
    }

    const baselineScore =
      r.weighted_score !== null && r.weighted_score !== undefined ? Number(r.weighted_score) : null;
    const delta =
      weightedScore !== null && baselineScore !== null
        ? Math.round((weightedScore - baselineScore) * 10) / 10
        : 0;

    return {
      ...r,
      weighted_score: weightedScore,
      baseline_score: baselineScore,
      delta,
      contributions,
    };
  });

  rows.sort((a, b) => {
    const dbA = a.dealbreaker_failed ? 1 : 0;
    const dbB = b.dealbreaker_failed ? 1 : 0;
    if (dbA !== dbB) return dbA - dbB;
    const sA = a.weighted_score !== null ? a.weighted_score : -1;
    const sB = b.weighted_score !== null ? b.weighted_score : -1;
    if (sA !== sB) return sB - sA;
    const gA = GUT_ORDER[a.gut_reaction || ""] ?? 0;
    const gB = GUT_ORDER[b.gut_reaction || ""] ?? 0;
    return gB - gA;
  });

  const eligible = rows.filter((r) => !r.dealbreaker_failed && r.weighted_score !== null);
  const leader = eligible[0] || (rows[0] && rows[0].weighted_score !== null ? rows[0] : null);
  const runnerUp = eligible.length >= 2 ? eligible[1] : null;

  let gapPoints = null;
  let closeness = "none";
  let keyDriver = null;

  if (rows.length === 0) {
    closeness = "none";
  } else if (rows.length === 1) {
    closeness = "single";
  } else if (!leader) {
    closeness = "unscored";
  } else if (!runnerUp) {
    closeness = eligible.length > 0 ? "clear_lead" : "unscored";
  } else {
    gapPoints = Math.round((leader.weighted_score - runnerUp.weighted_score) * 10) / 10;
    if (gapPoints >= 12) closeness = "clear_lead";
    else if (gapPoints >= 5) closeness = "moderate_lead";
    else closeness = "close_call";

    let totalSharedW = 0;
    /** @type {Array<{ absDiff: number, crit: any, signedDelta: number }>} */
    const diffs = [];
    for (const c of critList) {
      const lc = leader.contributions[c.id];
      const rc = runnerUp.contributions[c.id];
      if (lc && rc) {
        const w = lc.weight;
        totalSharedW += w;
        const signed = (lc.normalized - rc.normalized) * w;
        diffs.push({ absDiff: Math.abs(signed), crit: c, signedDelta: signed });
      }
    }
    if (diffs.length > 0 && totalSharedW > 0) {
      diffs.sort((a, b) => b.absDiff - a.absDiff);
      const top = diffs[0];
      if (top.absDiff > 0) {
        const favors = top.signedDelta >= 0 ? leader : runnerUp;
        keyDriver = {
          criterion_id: top.crit.id,
          criterion_name: top.crit.name,
          swing_points: Math.round((top.absDiff / totalSharedW) * 10) / 10,
          favors_option_id: favors.option_id,
          favors_title: favors.title,
        };
      }
    }
  }

  return { rankings: rows, leader, runnerUp, gapPoints, closeness, keyDriver };
}

/**
 * Scan single-criterion perturbations (`1..5`) to determine whether the current leader
 * is robust or flips on a small weight shift.
 *
 * @param {Array<any>} baseRankings
 * @param {Array<any>} criteria
 * @param {Record<string, number>} baseWeights
 * @returns {{
 *   criterionId: string,
 *   criterionName: string,
 *   fromWeight: number,
 *   toWeight: number,
 *   dist: number,
 *   newLeaderId: string,
 *   newLeaderTitle: string,
 *   newGap: number,
 * } | null}
 */
export function findTippingPoint(baseRankings, criteria, baseWeights) {
  const baseEval = evaluateWhatIf(baseRankings, criteria, baseWeights);
  if (!baseEval.leader || !baseEval.runnerUp) return null;
  const currentLeaderId = baseEval.leader.option_id;
  let closest = null;

  for (const c of criteria || []) {
    const fromW = clampWeight(baseWeights?.[c.id] ?? c.weight);
    for (let testW = 1; testW <= 5; testW += 1) {
      if (testW === fromW) continue;
      const trial = { ...baseWeights, [c.id]: testW };
      const res = evaluateWhatIf(baseRankings, criteria, trial);
      if (res.leader && res.leader.option_id !== currentLeaderId) {
        const dist = Math.abs(testW - fromW);
        const newGap = res.gapPoints ?? 0;
        if (!closest || dist < closest.dist || (dist === closest.dist && newGap > closest.newGap)) {
          closest = {
            criterionId: c.id,
            criterionName: c.name,
            fromWeight: fromW,
            toWeight: testW,
            dist,
            newLeaderId: res.leader.option_id,
            newLeaderTitle: res.leader.title,
            newGap,
          };
        }
      }
    }
  }
  return closest;
}

/**
 * Detect strongly connected intransitive preference cycles (`A > ... > B > ... > A`)
 * from Guided Rank pairwise answers — mirrors `app/guided.py:detect_intransitive_cycles`.
 *
 * @param {string[]} criterionIds
 * @param {Array<{ a: string, b: string, winner: string }>} answers
 * @returns {string[][]}
 */
export function detectPreferenceCycles(criterionIds, answers) {
  const ids = (criterionIds || []).filter(Boolean);
  const idSet = new Set(ids);
  /** @type {Map<string, Set<string>>} */
  const beats = new Map(ids.map((id) => [id, new Set()]));
  for (const ans of answers || []) {
    const a = String(ans?.a || "");
    const b = String(ans?.b || "");
    const winner = String(ans?.winner || "tie");
    if (!idSet.has(a) || !idSet.has(b) || a === b) continue;
    if (winner === a) beats.get(a)?.add(b);
    else if (winner === b) beats.get(b)?.add(a);
  }

  const reaches = (src, dst) => {
    const seen = new Set([src]);
    const stack = [src];
    while (stack.length > 0) {
      const cur = stack.pop();
      for (const nxt of beats.get(cur) || []) {
        if (nxt === dst) return true;
        if (!seen.has(nxt)) {
          seen.add(nxt);
          stack.push(nxt);
        }
      }
    }
    return false;
  };

  const visited = new Set();
  /** @type {string[][]} */
  const cycles = [];
  for (const cid of ids) {
    if (visited.has(cid)) continue;
    const comp = ids.filter((other) => other === cid || (reaches(cid, other) && reaches(other, cid)));
    for (const m of comp) visited.add(m);
    if (comp.length >= 2) cycles.push(comp);
  }
  return cycles;
}

/**
 * Walk directed `beats` edges inside a cycle component to produce an ordered loop `[a, b, c, a]`.
 * @param {string[]} cycleIds
 * @param {Array<{ a: string, b: string, winner: string }>} answers
 * @returns {string[]}
 */
export function orderCycleChain(cycleIds, answers) {
  const comp = (cycleIds || []).filter(Boolean);
  if (comp.length < 2) return comp;
  const compSet = new Set(comp);
  /** @type {Map<string, string[]>} */
  const adj = new Map(comp.map((id) => [id, []]));
  for (const ans of answers || []) {
    const a = String(ans?.a || "");
    const b = String(ans?.b || "");
    const winner = String(ans?.winner || "tie");
    if (!compSet.has(a) || !compSet.has(b) || a === b) continue;
    if (winner === a) adj.get(a)?.push(b);
    else if (winner === b) adj.get(b)?.push(a);
  }

  // BFS from start to find the shortest directed cycle returning to start
  const start = comp[0];
  /** @type {Array<string[]>} */
  const queue = [[start]];
  const visited = new Set();
  while (queue.length > 0) {
    const path = queue.shift();
    if (!path) break;
    const tail = path[path.length - 1];
    for (const nxt of adj.get(tail) || []) {
      if (nxt === start && path.length >= 2) {
        return [...path, start];
      }
      if (!visited.has(nxt) && !path.includes(nxt)) {
        visited.add(nxt);
        queue.push([...path, nxt]);
      }
    }
  }
  return [...comp, comp[0]];
}
