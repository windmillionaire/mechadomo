"""Embedded practice test state, timer, draft sync, markdown/math, and submission script."""

from __future__ import annotations

PRACTICE_TEST_SCRIPT_CORE = r"""    const DATA = JSON.parse(document.getElementById("practice-test-state").textContent || "{}");
    const root = document.getElementById("root");
    const confirmDialog = document.getElementById("confirm-submit-dialog");
    const confirmMsg = document.getElementById("confirm-submit-msg");
    const photoLightbox = document.getElementById("photo-lightbox");
    const photoLightboxTitle = document.getElementById("photo-lightbox-title");
    const photoLightboxImg = document.getElementById("photo-lightbox-img");
    const SUPPORTS_FIELD_SIZING = typeof CSS !== "undefined" && CSS.supports("field-sizing", "content");
    const NO_AUTOFILL_ATTRS = Object.freeze({
      autocomplete: "off",
      "data-1p-ignore": "true",
      "data-lpignore": "true",
      "data-bwignore": "true",
      "data-form-type": "other",
    });
    function disableAutofill(el) {
      if (!el) return el;
      const tag = el.tagName?.toLowerCase();
      if (tag === "form") {
        el.setAttribute("autocomplete", "off");
      } else if (tag === "input" || tag === "textarea") {
        for (const [k, v] of Object.entries(NO_AUTOFILL_ATTRS)) {
          el.setAttribute(k, v);
        }
      }
      return el;
    }
    const DRAFT_STORAGE_KEY = `study.testDraft.${DATA.slug || "test"}`;
    const draft = {};
    const pendingFiles = {};
    const flagged = {};
    let submitting = false;
    let draftSaveTimer = null;
    let missedOnly = false;
    let timerInterval = null;
    let timerRunning = false;
    let timerInitialSec = Math.max(60, Math.round(Number(DATA.test?.estimated_minutes || 15) * 60));
    let timerRemainingSec = timerInitialSec;
    let retakeBtnRef = null;
    let retakeBtnLabel = "";
    const REDUCED_MOTION = typeof window !== "undefined"
      && window.matchMedia
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    function formatTimer(totalSec) {
      const clamped = Math.max(0, Math.floor(totalSec));
      const hrs = Math.floor(clamped / 3600);
      const mins = Math.floor((clamped % 3600) / 60);
      const secs = clamped % 60;
      const mm = String(mins).padStart(2, "0");
      const ss = String(secs).padStart(2, "0");
      return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
    }

    function stopExamTimer() {
      if (timerInterval !== null) {
        window.clearInterval(timerInterval);
        timerInterval = null;
      }
      timerRunning = false;
    }

    window.addEventListener("pagehide", () => {
      if (DATA.status === "ready" && (timerRunning || hasNonDefaultTimer())) {
        postDraftState();
      }
      stopExamTimer();
    });

    function syncTimerUi() {
      const wrap = document.getElementById("exam-timer");
      const readout = document.getElementById("timer-readout");
      const toggleBtn = document.getElementById("timer-toggle-btn");
      if (!wrap || !readout || !toggleBtn) return;
      readout.textContent = formatTimer(timerRemainingSec);
      wrap.classList.toggle("running", timerRunning && timerRemainingSec > 0);
      wrap.classList.toggle("low", timerRemainingSec > 0 && timerRemainingSec <= 120);
      wrap.classList.toggle("expired", timerRemainingSec <= 0);
      toggleBtn.setAttribute("aria-pressed", timerRunning ? "true" : "false");
      if (timerRemainingSec <= 0) {
        toggleBtn.textContent = "Time's up";
        toggleBtn.disabled = true;
      } else {
        toggleBtn.disabled = false;
        toggleBtn.textContent = timerRunning
          ? "Pause"
          : (timerRemainingSec < timerInitialSec ? "Resume" : "Start");
      }
    }

    function toggleExamTimer() {
      if (timerRemainingSec <= 0) return;
      if (timerRunning) {
        stopExamTimer();
        syncTimerUi();
        postDraftState();
        return;
      }
      timerRunning = true;
      timerInterval = window.setInterval(() => {
        timerRemainingSec = Math.max(0, timerRemainingSec - 1);
        if (timerRemainingSec <= 0) {
          stopExamTimer();
          syncTimerUi();
          postDraftState();
          return;
        }
        syncTimerUi();
        if (timerRemainingSec % 5 === 0) {
          scheduleDraftSync();
        }
      }, 1000);
      syncTimerUi();
      scheduleDraftSync();
    }

    function resetExamTimer() {
      stopExamTimer();
      timerRemainingSec = timerInitialSec;
      syncTimerUi();
      postDraftState();
    }

    function isQuestionAnswered(qid) {
      const d = draft[qid] || {};
      const files = pendingFiles[qid] || [];
      return Boolean((d.choice || "").trim() || (d.text || "").trim() || files.length > 0);
    }

    function countFlagged() {
      let n = 0;
      for (const q of DATA.test?.questions || []) {
        if (flagged[q.id]) n += 1;
      }
      return n;
    }

    function updateQuestionNav() {
      if (DATA.status !== "ready") return;
      const questions = DATA.test?.questions || [];
      questions.forEach((q, idx) => {
        const pill = document.getElementById(`q-nav-${q.id}`);
        if (!pill) return;
        const answered = isQuestionAnswered(q.id);
        const isFlagged = Boolean(flagged[q.id]);
        pill.classList.toggle("is-answered", answered);
        pill.classList.toggle("is-flagged", isFlagged);
        const bits = [`Q${idx + 1}`];
        if (isFlagged) bits.push("⚑");
        else if (answered) bits.push("✓");
        pill.textContent = bits.join(" ");
        const statusParts = [];
        if (answered) statusParts.push("answered");
        if (isFlagged) statusParts.push("flagged for review");
        pill.setAttribute(
          "aria-label",
          statusParts.length
            ? `Jump to Question ${idx + 1} (${statusParts.join(", ")})`
            : `Jump to Question ${idx + 1} (unanswered)`,
        );
      });
      const summaryEl = document.getElementById("q-nav-summary");
      if (summaryEl) {
        const fCount = countFlagged();
        const aCount = countAnswered();
        summaryEl.textContent = fCount > 0
          ? `${aCount}/${questions.length} answered · ${fCount} flagged`
          : `${aCount}/${questions.length} answered`;
      }
    }

    function applyMissedFilter() {
      if (DATA.status !== "graded") return;
      const resultsById = new Map((DATA.results?.questions || []).map((r) => [r.id, r]));
      for (const q of DATA.test?.questions || []) {
        const res = resultsById.get(q.id);
        const isCorrect = res?.status === "correct";
        const card = document.getElementById(`q-card-${q.id}`);
        if (card) card.hidden = missedOnly && isCorrect;
        const navBtn = document.getElementById(`q-nav-${q.id}`);
        if (navBtn) navBtn.classList.toggle("is-filtered-out", missedOnly && isCorrect);
      }
      const toggleBtn = document.getElementById("missed-only-toggle");
      if (toggleBtn) {
        toggleBtn.setAttribute("aria-pressed", missedOnly ? "true" : "false");
      }
    }

    function jumpToQuestion(qid) {
      if (DATA.status === "graded" && missedOnly) {
        const cardCheck = document.getElementById(`q-card-${qid}`);
        if (cardCheck && cardCheck.hidden) {
          missedOnly = false;
          applyMissedFilter();
        }
      }
      const card = document.getElementById(`q-card-${qid}`);
      if (card) {
        card.scrollIntoView({ behavior: REDUCED_MOTION ? "auto" : "smooth", block: "start" });
      }
    }

    function hasNonDefaultTimer() {
      return Number.isFinite(timerRemainingSec) && timerRemainingSec >= 0 && timerRemainingSec < timerInitialSec;
    }

    function serializeFlagged() {
      const out = {};
      for (const q of DATA.test?.questions || []) {
        if (flagged[q.id]) out[q.id] = true;
      }
      return out;
    }

    function normalizeDraftPayload(raw) {
      if (!raw || typeof raw !== "object") return null;
      if (raw.answers && typeof raw.answers === "object") {
        const rawSec = raw.timerRemainingSec;
        const parsedSec = typeof rawSec === "number" && Number.isFinite(rawSec) ? Math.floor(rawSec) : null;
        return {
          answers: raw.answers,
          flagged: raw.flagged && typeof raw.flagged === "object" ? raw.flagged : {},
          timerRemainingSec: parsedSec,
        };
      }
      return {
        answers: raw,
        flagged: {},
        timerRemainingSec: null,
      };
    }

    function loadLocalDraft() {
      try {
        const raw = window.localStorage.getItem(DRAFT_STORAGE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return normalizeDraftPayload(parsed);
      } catch {
        return null;
      }
    }

    function saveLocalDraft(answers, flaggedMap = {}, remainingSec = null) {
      try {
        const hasAnswers = Object.values(answers || {}).some((a) => (a?.choice || "").trim() || (a?.text || "").trim());
        const cleanFlagged = {};
        for (const [k, v] of Object.entries(flaggedMap || {})) {
          if (v) cleanFlagged[k] = true;
        }
        const hasFlagged = Object.keys(cleanFlagged).length > 0;
        const validTimer = typeof remainingSec === "number"
          && Number.isFinite(remainingSec)
          && remainingSec >= 0
          && remainingSec < timerInitialSec;
        if (hasAnswers || hasFlagged || validTimer) {
          const payload = {
            answers: answers || {},
            flagged: cleanFlagged,
            timerRemainingSec: validTimer ? Math.floor(remainingSec) : timerInitialSec,
          };
          window.localStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(payload));
        } else {
          window.localStorage.removeItem(DRAFT_STORAGE_KEY);
        }
      } catch {
        // Sandboxed opaque iframes disallow direct localStorage; parent window persists via postMessage.
      }
    }

    function clearLocalDraft() {
      try {
        window.localStorage.removeItem(DRAFT_STORAGE_KEY);
      } catch { /* ignore */ }
    }

    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dlg of [confirmDialog, photoLightbox]) {
        if (!dlg) continue;
        let pressedOutside = false;
        dlg.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dlg); });
        dlg.addEventListener("pointerup", (e) => {
          if (pressedOutside && outside(e, dlg)) dlg.close("");
          pressedOutside = false;
        });
      }
    }

    function openPhotoLightbox(src, title) {
      if (!photoLightbox || !photoLightboxImg || !src) return;
      photoLightboxTitle.textContent = title || "Photo preview";
      photoLightboxImg.src = src;
      photoLightboxImg.alt = title || "Uploaded work photo";
      photoLightbox.showModal();
      document.getElementById("photo-lightbox-close")?.focus();
    }

    photoLightbox?.addEventListener("close", () => {
      photoLightbox.returnValue = "";
    });

    const localSavedDraft = DATA.status === "ready" ? loadLocalDraft() : null;
    if (DATA.status !== "ready") {
      clearLocalDraft();
    }
    for (const q of DATA.test?.questions || []) {
      const saved = DATA.submission?.answers?.[q.id] || {};
      const localAns = localSavedDraft?.answers?.[q.id] || {};
      draft[q.id] = {
        choice: saved.choice || localAns.choice || "",
        text: saved.text || localAns.text || "",
      };
      if (DATA.status === "ready" && localSavedDraft?.flagged?.[q.id]) {
        flagged[q.id] = true;
      }
      pendingFiles[q.id] = [];
    }
    if (
      DATA.status === "ready"
      && localSavedDraft
      && typeof localSavedDraft.timerRemainingSec === "number"
      && Number.isFinite(localSavedDraft.timerRemainingSec)
    ) {
      timerRemainingSec = Math.max(0, Math.min(timerInitialSec, Math.floor(localSavedDraft.timerRemainingSec)));
    }

    function renderMathNode(tex, displayMode) {
      const el = document.createElement(displayMode ? "div" : "span");
      el.className = displayMode ? "math-block" : "math-inline";
      if (window.katex && typeof window.katex.render === "function") {
        try {
          window.katex.render(tex, el, { displayMode, throwOnError: false, strict: false, trust: false });
          return el;
        } catch { /* fallback */ }
      }
      el.textContent = displayMode ? `$$${tex}$$` : `$${tex}$`;
      return el;
    }

    function appendInline(parent, text, depth = 0) {
      if (!text) return;
      if (depth > 4) {
        parent.append(document.createTextNode(text));
        return;
      }
      const pattern = /(`([^`\n]+)`|\\\$|\$\$([^$\n]+?)\$\$|\\\[([^\n]+?)\\\]|\\\(([^\n]+?)\\\)|(?<!\\)\$(?!\s)((?:\\.|[^$\\`\n])+?)(?<!\s)\$(?!\d)|\*\*([^*\n]+?(?:\*[^*\n]+?)*)\*\*|\*([^*\n]+?)\*)/g;
      let last = 0;
      let match;
      while ((match = pattern.exec(text)) !== null) {
        if (match[0].length === 0) { pattern.lastIndex += 1; continue; }
        if (match.index > last) parent.append(document.createTextNode(text.slice(last, match.index)));
        if (match[2] !== undefined) {
          const code = document.createElement("code");
          code.textContent = match[2];
          parent.append(code);
        } else if (match[1] === "\\$") {
          parent.append(document.createTextNode("$"));
        } else if (match[3] !== undefined) {
          parent.append(renderMathNode(match[3].trim(), true));
        } else if (match[4] !== undefined) {
          parent.append(renderMathNode(match[4].trim(), true));
        } else if (match[5] !== undefined) {
          parent.append(renderMathNode(match[5].trim(), false));
        } else if (match[6] !== undefined) {
          parent.append(renderMathNode(match[6].trim(), false));
        } else if (match[7] !== undefined) {
          const strong = document.createElement("strong");
          appendInline(strong, match[7], depth + 1);
          parent.append(strong);
        } else if (match[8] !== undefined) {
          const em = document.createElement("em");
          appendInline(em, match[8], depth + 1);
          parent.append(em);
        }
        last = pattern.lastIndex;
      }
      if (last < text.length) parent.append(document.createTextNode(text.slice(last)));
    }

    function isTableSeparator(line) {
      return /^\s*\|?[\s:-]+\|[\s|:-]+$/.test(line || "");
    }

    function nextNonEmptyIndex(lines, start) {
      let j = start;
      while (j < lines.length && !lines[j].trim()) j += 1;
      return j;
    }

    function renderRichText(container, source) {
      container.replaceChildren();
      const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
      let i = 0;
      while (i < lines.length) {
        const line = lines[i];
        const trimmed = line.trim();
        if (!trimmed) { i += 1; continue; }
        if (trimmed.startsWith("```")) {
          const codeLines = [];
          i += 1;
          while (i < lines.length && !lines[i].trim().startsWith("```")) {
            codeLines.push(lines[i]);
            i += 1;
          }
          if (i < lines.length) i += 1;
          const pre = document.createElement("pre");
          const code = document.createElement("code");
          code.textContent = codeLines.join("\n");
          pre.append(code);
          container.append(pre);
          continue;
        }
        if (trimmed === "$$" || trimmed === "\\[") {
          const closeTok = trimmed === "$$" ? "$$" : "\\]";
          const mathLines = [];
          i += 1;
          while (i < lines.length && lines[i].trim() !== closeTok) {
            mathLines.push(lines[i]);
            i += 1;
          }
          if (i < lines.length) i += 1;
          container.append(renderMathNode(mathLines.join("\n").trim(), true));
          continue;
        }
        const singleDollar = trimmed.match(/^\$\$(.+)\$\$$/);
        if (singleDollar) {
          container.append(renderMathNode(singleDollar[1].trim(), true));
          i += 1;
          continue;
        }
        const sepIdx = nextNonEmptyIndex(lines, i + 1);
        if (line.includes("|") && sepIdx < lines.length && isTableSeparator(lines[sepIdx])) {
          const parseRow = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
          const headers = parseRow(line);
          i = sepIdx + 1;
          const wrap = document.createElement("div");
          wrap.className = "table-wrapper";
          wrap.tabIndex = 0;
          wrap.setAttribute("role", "region");
          wrap.setAttribute("aria-label", "Data table");
          const table = document.createElement("table");
          const thead = document.createElement("thead");
          const trH = document.createElement("tr");
          for (const hText of headers) {
            const th = document.createElement("th");
            th.scope = "col";
            appendInline(th, hText);
            trH.append(th);
          }
          thead.append(trH);
          table.append(thead);
          const tbody = document.createElement("tbody");
          while (i < lines.length) {
            if (!lines[i].trim()) {
              const peek = nextNonEmptyIndex(lines, i + 1);
              if (peek < lines.length && lines[peek].includes("|") && !isTableSeparator(lines[peek])) {
                i = peek;
                continue;
              }
              break;
            }
            if (!lines[i].includes("|")) break;
            const tr = document.createElement("tr");
            for (const cell of parseRow(lines[i])) {
              const td = document.createElement("td");
              appendInline(td, cell);
              tr.append(td);
            }
            tbody.append(tr);
            i += 1;
          }
          table.append(tbody);
          wrap.append(table);
          container.append(wrap);
          continue;
        }
        if (/^\s*[-*]\s+/.test(line) || /^\s*\d+\.\s+/.test(line)) {
          const ordered = /^\s*\d+\.\s+/.test(line);
          const list = document.createElement(ordered ? "ol" : "ul");
          const itemRe = ordered ? /^\s*\d+\.\s+(.*)$/ : /^\s*[-*]\s+(.*)$/;
          while (i < lines.length && itemRe.test(lines[i])) {
            const li = document.createElement("li");
            appendInline(li, lines[i].match(itemRe)[1]);
            list.append(li);
            i += 1;
          }
          container.append(list);
          continue;
        }
        const p = document.createElement("p");
        appendInline(p, line);
        container.append(p);
        i += 1;
      }
    }

    function countAnswered() {
      let n = 0;
      for (const q of DATA.test?.questions || []) {
        const d = draft[q.id] || {};
        const files = pendingFiles[q.id] || [];
        if ((d.choice || "").trim() || (d.text || "").trim() || files.length > 0) n += 1;
      }
      return n;
    }

    function countPendingPhotos() {
      let total = 0;
      for (const q of DATA.test?.questions || []) {
        total += (pendingFiles[q.id] || []).length;
      }
      return total;
    }

    function serializeDraftAnswers() {
      const answers = {};
      for (const q of DATA.test?.questions || []) {
        answers[q.id] = {
          choice: (draft[q.id]?.choice || "").trim(),
          text: (draft[q.id]?.text || "").trim(),
        };
      }
      return answers;
    }

    function postDraftState() {
      const isReady = DATA.status === "ready";
      const answers = serializeDraftAnswers();
      const flaggedMap = isReady ? serializeFlagged() : {};
      const remainingSec = isReady
        ? Math.max(0, Math.min(timerInitialSec, Math.floor(timerRemainingSec)))
        : null;
      if (isReady) {
        saveLocalDraft(answers, flaggedMap, remainingSec);
      } else {
        clearLocalDraft();
      }
      const pendingPhotoCount = isReady ? countPendingPhotos() : 0;
      const answeredCount = isReady ? countAnswered() : 0;
      const hasUnsavedDraft = isReady && !submitting && (answeredCount > 0 || pendingPhotoCount > 0);
      window.parent.postMessage({
        type: "study-studio:draft-state",
        slug: DATA.slug,
        status: DATA.status,
        hasUnsavedDraft,
        pendingPhotoCount,
        answeredCount,
        answers: isReady ? answers : {},
        flagged: flaggedMap,
        timerRemainingSec: remainingSec,
      }, "*");
    }

    function scheduleDraftSync() {
      if (draftSaveTimer !== null) window.clearTimeout(draftSaveTimer);
      draftSaveTimer = window.setTimeout(() => {
        draftSaveTimer = null;
        postDraftState();
      }, 180);
    }

    function applyRestoredDraft(answersOrPayload, incomingFlagged = null, incomingTimerSec = null) {
      if (DATA.status !== "ready" || !answersOrPayload || typeof answersOrPayload !== "object") return;
      const normalized = (incomingFlagged === null && incomingTimerSec === null && answersOrPayload.answers && typeof answersOrPayload.answers === "object")
        ? normalizeDraftPayload(answersOrPayload)
        : {
            answers: answersOrPayload,
            flagged: incomingFlagged && typeof incomingFlagged === "object" ? incomingFlagged : {},
            timerRemainingSec: typeof incomingTimerSec === "number" && Number.isFinite(incomingTimerSec)
              ? Math.floor(incomingTimerSec)
              : null,
          };
      if (!normalized) return;
      const answers = normalized.answers || {};
      const restoredFlags = normalized.flagged || {};
      let changed = false;
      for (const q of DATA.test?.questions || []) {
        const incoming = answers[q.id];
        if (incoming && typeof incoming === "object") {
          if (!draft[q.id].choice && typeof incoming.choice === "string" && incoming.choice.trim()) {
            draft[q.id].choice = incoming.choice.trim();
            changed = true;
            const radio = document.getElementById(`q-${q.id}-opt-${draft[q.id].choice}`);
            if (radio) {
              radio.checked = true;
              const choicesWrap = radio.closest(".choices");
              if (choicesWrap) {
                for (const opt of choicesWrap.querySelectorAll(".choice-option")) {
                  opt.classList.toggle("selected", opt.querySelector("input")?.checked);
                }
              }
            }
          }
          if (!draft[q.id].text && typeof incoming.text === "string" && incoming.text.trim()) {
            draft[q.id].text = incoming.text;
            changed = true;
            const ta = document.getElementById(`answer-${q.id}`);
            if (ta) {
              ta.value = incoming.text;
              const growWrap = ta.closest(".growable-textarea");
              if (growWrap && !SUPPORTS_FIELD_SIZING) {
                growWrap.dataset.replicatedValue = incoming.text;
              }
            }
          }
        }
        if (restoredFlags[q.id] && !flagged[q.id]) {
          flagged[q.id] = true;
          changed = true;
          const card = document.getElementById(`q-card-${q.id}`);
          if (card) {
            card.classList.add("is-flagged");
            const flagBtn = card.querySelector(".flag-btn");
            if (flagBtn) {
              flagBtn.setAttribute("aria-pressed", "true");
              flagBtn.textContent = "⚑ Flagged";
            }
          }
        }
      }
      if (
        !timerRunning
        && timerRemainingSec === timerInitialSec
        && typeof normalized.timerRemainingSec === "number"
        && Number.isFinite(normalized.timerRemainingSec)
        && normalized.timerRemainingSec >= 0
        && normalized.timerRemainingSec < timerInitialSec
      ) {
        timerRemainingSec = Math.floor(normalized.timerRemainingSec);
        changed = true;
        syncTimerUi();
      }
      if (changed) {
        updateSubmitUi();
        postContext();
        postDraftState();
      }
    }

    function postContext() {
      const t = DATA.test || {};
      const r = DATA.results;
      let summary = `Viewing ${t.title || "Practice Test"} (${DATA.status})`;
      if (r) {
        summary += ` — Score ${r.percent}% (${r.earned_points}/${r.total_points})`;
      } else {
        summary += ` — ${countAnswered()}/${(t.questions || []).length} answered`;
      }
      window.parent.postMessage({ type: "study-studio:context", summary: summary.slice(0, 300) }, "*");
    }

    function requestNewTest(focusAreas = []) {
      const focus = Array.isArray(focusAreas) && focusAreas.length
        ? `Target missed concepts: ${focusAreas.join(", ")}`
        : "";
      window.parent.postMessage({
        type: "study-studio:new-test",
        fromSlug: DATA.slug,
        focus,
      }, "*");
    }

    async function doSubmit() {
      if (submitting) return;
      stopExamTimer();
      syncTimerUi();
      const errEl = document.getElementById("submit-error");
      if (errEl) errEl.textContent = "";
      submitting = true;
      updateSubmitUi();

      try {
        if (draftSaveTimer !== null) {
          window.clearTimeout(draftSaveTimer);
          draftSaveTimer = null;
        }
        const photos = [];
        for (const q of DATA.test?.questions || []) {
          for (const item of pendingFiles[q.id] || []) {
            const buffer = await item.file.arrayBuffer();
            photos.push({
              questionId: q.id,
              name: item.file.name || `${q.id}-work.jpg`,
              type: item.file.type || "image/jpeg",
              buffer,
            });
          }
        }
        const answers = {};
        for (const q of DATA.test?.questions || []) {
          answers[q.id] = {
            choice: (draft[q.id]?.choice || "").trim(),
            text: (draft[q.id]?.text || "").trim(),
          };
        }
        window.parent.postMessage(
          {
            type: "study-studio:submit-test",
            slug: DATA.slug,
            answers,
            photos,
          },
          "*",
          photos.map((p) => p.buffer),
        );
      } catch (err) {
        submitting = false;
        updateSubmitUi();
        if (errEl) errEl.textContent = err?.message || "Failed to prepare submission.";
      }
    }

    function handleSubmit(event) {
      if (event) event.preventDefault();
      if (submitting) return;
      const total = (DATA.test?.questions || []).length;
      const answered = countAnswered();
      const errEl = document.getElementById("submit-error");
      if (errEl) errEl.textContent = "";
      if (answered === 0) {
        if (errEl) errEl.textContent = "Answer at least one question (or attach a photo) before submitting.";
        return;
      }
      if (answered < total) {
        confirmMsg.textContent = `You have answered ${answered} of ${total} questions. Submit anyway?`;
        confirmDialog.showModal();
        document.getElementById("confirm-submit-cancel")?.focus();
        return;
      }
      doSubmit();
    }

    confirmDialog.addEventListener("close", () => {
      const action = confirmDialog.returnValue;
      confirmDialog.returnValue = "";
      if (action === "submit") {
        doSubmit();
      }
    });

    function updateSubmitUi() {
      const prog = document.getElementById("progress-text");
      if (prog) {
        const total = (DATA.test?.questions || []).length;
        prog.textContent = `${countAnswered()} of ${total} answered`;
      }
      const btn = document.getElementById("submit-btn");
      if (btn) {
        btn.disabled = submitting;
        btn.textContent = submitting ? "Submitting & Grading…" : "Submit for Grading";
      }
      updateQuestionNav();
    }

    window.addEventListener("message", (event) => {
      if (!event.data || typeof event.data !== "object") return;
      if (event.data.type === "study-studio:submit-rejected") {
        submitting = false;
        updateSubmitUi();
        postDraftState();
        const retry = document.getElementById("retry-grade-btn");
        if (retry) {
          retry.disabled = false;
          retry.textContent = "Retry Grading";
        }
        const errEl = document.getElementById("submit-error");
        if (errEl) errEl.textContent = event.data.reason || "Could not submit right now.";
      } else if (event.data.type === "study-studio:draft-restore" && event.data.slug === DATA.slug) {
        applyRestoredDraft(
          event.data.answers || {},
          event.data.flagged || {},
          typeof event.data.timerRemainingSec === "number" ? event.data.timerRemainingSec : null,
        );
      } else if (event.data.type === "study-studio:jump-question" && event.data.qid) {
        jumpToQuestion(String(event.data.qid));
      } else if (event.data.type === "study-studio:retake-failed") {
        if (retakeBtnRef) {
          retakeBtnRef.disabled = false;
          retakeBtnRef.textContent = retakeBtnLabel || "Retake Missed";
        }
      } else if (event.data.type === "study-studio:print") {
        const reqMode = typeof event.data.mode === "string" ? event.data.mode : "";
        const reqKey = event.data.answerKey && typeof event.data.answerKey === "object"
          ? event.data.answerKey
          : null;
        printPracticeTest(reqMode, reqKey);
      }
    });

    let activePrintCleanup = null;

    function buildAnswerKeyDataFromState() {
      const test = DATA.test || {};
      const resultsById = new Map((DATA.results?.questions || []).map((r) => [r.id, r]));
      const questions = (test.questions || []).map((q, idx) => {
        const res = resultsById.get(q.id) || null;
        const rawKey = String(q.answer_key || "").trim();
        let choiceText = "";
        if (q.type === "multiple_choice" && rawKey) {
          const hit = (q.choices || []).find(
            (ch) => String(ch.id || "").trim().toUpperCase() === rawKey.toUpperCase(),
          );
          if (hit) choiceText = String(hit.text || "").trim();
        }
        return {
          id: q.id,
          number: idx + 1,
          type: q.type,
          points: q.points,
          topic_tag: q.topic_tag || "",
          answer_key: rawKey,
          answer_choice_text: choiceText,
          rubric: String(q.rubric || "").trim(),
          solution: String(res?.solution || q.rubric || rawKey || "").trim(),
        };
      });
      return {
        slug: DATA.slug || "",
        title: test.title || "Practice Test",
        total_points: test.total_points || 0,
        estimated_minutes: test.estimated_minutes || 15,
        questions,
      };
    }

    function renderAnswerKeySheet(keyData) {
      const existing = document.getElementById("answer-key-sheet");
      if (existing) existing.remove();
      if (!keyData || !Array.isArray(keyData.questions) || keyData.questions.length === 0) {
        return null;
      }

      const section = document.createElement("section");
      section.id = "answer-key-sheet";
      section.className = "answer-key-sheet tb-print-sheet tb-print-only";
      section.setAttribute("aria-label", "Detachable answer key");

      const head = document.createElement("header");
      head.className = "answer-key-header tb-print-header";
      const h2 = document.createElement("h2");
      h2.className = "answer-key-title";
      h2.textContent = `Answer Key — ${keyData.title || DATA.test?.title || "Practice Test"}`;
      const sub = document.createElement("div");
      sub.className = "answer-key-sub num";
      sub.textContent = `Detach before taking exam · ${keyData.questions.length} questions · ${keyData.total_points || DATA.test?.total_points || 0} pts`;
      head.append(h2, sub);
      section.append(head);

      const list = document.createElement("div");
      list.className = "answer-key-list";
      keyData.questions.forEach((item, idx) => {
        const card = document.createElement("article");
        card.className = "answer-key-item tb-print-keep";

        const itemHead = document.createElement("div");
        itemHead.className = "answer-key-item-head";
        const label = document.createElement("strong");
        label.textContent = `Question ${item.number || idx + 1}`;
        const meta = document.createElement("span");
        meta.className = "num";
        meta.textContent = item.topic_tag
          ? `${item.topic_tag} · ${item.points || 0} pts`
          : `${item.points || 0} pts`;
        itemHead.append(label, meta);
        card.append(itemHead);

        const ansKey = String(item.answer_key || "").trim();
        if (ansKey) {
          const ansRow = document.createElement("div");
          ansRow.className = "answer-key-answer";
          const ansLbl = document.createElement("strong");
          ansLbl.textContent = "Answer: ";
          ansRow.append(ansLbl);
          if (item.type === "multiple_choice" && item.answer_choice_text) {
            appendInline(ansRow, `${ansKey}. ${item.answer_choice_text}`);
          } else {
            appendInline(ansRow, ansKey);
          }
          card.append(ansRow);
        }

        const solText = String(item.solution || item.rubric || "").trim();
        if (solText && solText !== ansKey) {
          const solWrap = document.createElement("div");
          solWrap.className = "answer-key-solution";
          renderRichText(solWrap, solText);
          card.append(solWrap);
        }
        list.append(card);
      });

      section.append(list);
      root.append(section);
      return section;
    }

    function printPracticeTest(requestedMode = "", externalAnswerKey = null) {
      if (activePrintCleanup) {
        activePrintCleanup();
      }
      const allowed = new Set(["worksheet", "worksheet-key", "graded"]);
      const defaultMode = DATA.status === "graded" ? "graded" : "worksheet";
      let mode = allowed.has(requestedMode) ? requestedMode : defaultMode;
      let injectedKeySheet = null;

      if (mode === "worksheet-key") {
        const keySource = externalAnswerKey || (DATA.status === "graded" ? buildAnswerKeyDataFromState() : null);
        if (keySource && Array.isArray(keySource.questions) && keySource.questions.length > 0) {
          injectedKeySheet = renderAnswerKeySheet(keySource);
        } else {
          mode = "worksheet";
        }
      }

      if (document.body) {
        document.body.dataset.printMode = mode;
      }

      let cleaned = false;
      let fallbackTimer = null;
      let mql = null;
      let sawPrintMedia = false;

      const cleanup = () => {
        if (cleaned) return;
        cleaned = true;
        if (activePrintCleanup === cleanup) activePrintCleanup = null;
        if (fallbackTimer !== null) {
          window.clearTimeout(fallbackTimer);
          fallbackTimer = null;
        }
        window.removeEventListener("afterprint", onAfterPrint);
        window.removeEventListener("pagehide", cleanup);
        if (mql) {
          if (typeof mql.removeEventListener === "function") {
            mql.removeEventListener("change", onMediaChange);
          } else if (typeof mql.removeListener === "function") {
            mql.removeListener(onMediaChange);
          }
          mql = null;
        }
        if (document.body) {
          delete document.body.dataset.printMode;
        }
        if (injectedKeySheet && injectedKeySheet.parentNode) {
          injectedKeySheet.remove();
        }
      };

      const onAfterPrint = () => cleanup();
      const onMediaChange = (ev) => {
        if (ev.matches) sawPrintMedia = true;
        else if (sawPrintMedia) cleanup();
      };

      activePrintCleanup = cleanup;
      window.addEventListener("afterprint", onAfterPrint, { once: true });
      window.addEventListener("pagehide", cleanup, { once: true });
      if (typeof window.matchMedia === "function") {
        try {
          mql = window.matchMedia("print");
          if (mql.matches) sawPrintMedia = true;
          if (typeof mql.addEventListener === "function") {
            mql.addEventListener("change", onMediaChange);
          } else if (typeof mql.addListener === "function") {
            mql.addListener(onMediaChange);
          }
        } catch {
          mql = null;
        }
      }
      fallbackTimer = window.setTimeout(cleanup, 60000);

      try {
        if (typeof window.print === "function") {
          window.print();
        } else {
          cleanup();
        }
      } catch {
        cleanup();
      }
    }

    function buildPhotoGallery(filenames) {
      const grid = document.createElement("div");
      grid.className = "photo-grid";
      for (const name of filenames || []) {
        const card = document.createElement("div");
        card.className = "photo-thumb";
        const src = `../../uploads/${encodeURIComponent(name)}`;
        const zoomBtn = document.createElement("button");
        zoomBtn.type = "button";
        zoomBtn.className = "photo-zoom-btn";
        zoomBtn.setAttribute("aria-label", `Zoom photo: ${name}`);
        zoomBtn.addEventListener("click", () => openPhotoLightbox(src, name));
        const img = document.createElement("img");
        img.src = src;
        img.alt = `Uploaded work: ${name}`;
        img.onerror = () => { img.alt = `${name} (unavailable)`; };
        zoomBtn.append(img);
        const cap = document.createElement("div");
        cap.className = "photo-caption";
        cap.textContent = name;
        card.append(zoomBtn, cap);
        grid.append(card);
      }
      return grid;
    }"""
