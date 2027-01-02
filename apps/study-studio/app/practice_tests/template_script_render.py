"""Embedded practice test DOM renderer and bootstrap script."""

from __future__ import annotations

PRACTICE_TEST_SCRIPT_RENDER = r"""    function render() {
      stopExamTimer();
      root.replaceChildren();
      const test = DATA.test || { title: "Practice Test", questions: [] };
      const status = DATA.status || "ready";
      const results = DATA.results || null;
      const resultsById = new Map((results?.questions || []).map((r) => [r.id, r]));
      if (document.body) {
        document.body.dataset.testStatus = status;
      }
      root.className = "container tb-print-sheet";
      timerInitialSec = Math.max(60, Math.round(Number(test.estimated_minutes || 15) * 60));
      timerRemainingSec = Math.max(
        0,
        Math.min(
          timerInitialSec,
          Number.isFinite(timerRemainingSec) ? Math.floor(timerRemainingSec) : timerInitialSec,
        ),
      );
      retakeBtnRef = null;
      retakeBtnLabel = "";

      const header = document.createElement("header");
      header.className = "test-header tb-print-header";
      const top = document.createElement("div");
      top.className = "header-top";
      const titleWrap = document.createElement("div");
      titleWrap.className = "title-wrap";
      const h1 = document.createElement("h1");
      h1.className = "test-title";
      h1.textContent = test.title || "Practice Test";
      const metaRow = document.createElement("div");
      metaRow.className = "meta-row";
      const statusBadge = document.createElement("span");
      if (status === "graded" && results) {
        statusBadge.className = "badge status-badge " + (results.percent >= 80 ? "correct" : results.percent >= 60 ? "partial" : "incorrect");
        statusBadge.textContent = `Graded · ${results.percent}%`;
      } else if (status === "grading") {
        statusBadge.className = "badge status-badge accent";
        statusBadge.textContent = "Grading…";
      } else if (status === "grading_failed") {
        statusBadge.className = "badge status-badge partial";
        statusBadge.textContent = "Grading Interrupted";
      } else {
        statusBadge.className = "badge status-badge accent";
        statusBadge.textContent = "Ready";
      }
      metaRow.append(statusBadge);
      const qSpan = document.createElement("span");
      qSpan.className = "num";
      qSpan.textContent = `${(test.questions || []).length} questions · ${test.total_points || 0} pts · ~${test.estimated_minutes || 15} min`;
      metaRow.append(qSpan);

      if (status === "ready") {
        const timerWrap = document.createElement("div");
        timerWrap.id = "exam-timer";
        timerWrap.className = "exam-timer tb-no-print";
        timerWrap.setAttribute("role", "group");
        timerWrap.setAttribute("aria-label", "Exam countdown timer");

        const readout = document.createElement("span");
        readout.id = "timer-readout";
        readout.className = "timer-readout num";
        readout.textContent = formatTimer(timerRemainingSec);

        const toggleBtn = document.createElement("button");
        toggleBtn.id = "timer-toggle-btn";
        toggleBtn.type = "button";
        toggleBtn.className = "timer-ctrl-btn";
        toggleBtn.textContent = "Start";
        toggleBtn.setAttribute("aria-pressed", "false");
        toggleBtn.setAttribute("aria-label", "Start or pause exam countdown timer");
        toggleBtn.addEventListener("click", toggleExamTimer);

        const resetBtn = document.createElement("button");
        resetBtn.id = "timer-reset-btn";
        resetBtn.type = "button";
        resetBtn.className = "timer-ctrl-btn";
        resetBtn.textContent = "Reset";
        resetBtn.setAttribute("aria-label", "Reset exam countdown timer");
        resetBtn.addEventListener("click", resetExamTimer);

        timerWrap.append(readout, toggleBtn, resetBtn);
        metaRow.append(timerWrap);
      }
      titleWrap.append(h1, metaRow);

      const headerActions = document.createElement("div");
      headerActions.className = "header-actions tb-no-print";
      let isEmbedded = false;
      try { isEmbedded = window.self !== window.top; } catch { isEmbedded = true; }
      if (!isEmbedded) {
        const printWsBtn = document.createElement("button");
        printWsBtn.type = "button";
        printWsBtn.className = "ghost-btn";
        printWsBtn.textContent = "Print Worksheet";
        printWsBtn.addEventListener("click", () => printPracticeTest("worksheet"));
        headerActions.append(printWsBtn);
        if (status === "graded" && results) {
          const printKeyBtn = document.createElement("button");
          printKeyBtn.type = "button";
          printKeyBtn.className = "ghost-btn";
          printKeyBtn.textContent = "Worksheet + Key";
          printKeyBtn.addEventListener("click", () => printPracticeTest("worksheet-key"));
          headerActions.append(printKeyBtn);

          const printRepBtn = document.createElement("button");
          printRepBtn.type = "button";
          printRepBtn.className = "ghost-btn";
          printRepBtn.textContent = "Print Report";
          printRepBtn.addEventListener("click", () => printPracticeTest("graded"));
          headerActions.append(printRepBtn);
        }
      }
      const newBtn = document.createElement("button");
      newBtn.type = "button";
      newBtn.className = "ghost-btn";
      newBtn.textContent = "+ New Test";
      newBtn.addEventListener("click", () => requestNewTest(results?.focus_areas || []));
      headerActions.append(newBtn);

      top.append(titleWrap, headerActions);
      header.append(top);
      const wsFields = document.createElement("div");
      wsFields.className = "worksheet-header-fields tb-print-only";
      for (const [labelText, suffix] of [
        ["Name:", ""],
        ["Date:", ""],
        ["Score:", `/ ${test.total_points || 0} pts`],
      ]) {
        const field = document.createElement("span");
        field.className = "worksheet-field";
        const lbl = document.createElement("strong");
        lbl.textContent = labelText;
        const line = document.createElement("span");
        line.className = "worksheet-field-line";
        field.append(lbl, line);
        if (suffix) {
          const sfx = document.createElement("span");
          sfx.className = "num";
          sfx.textContent = suffix;
          field.append(sfx);
        }
        wsFields.append(field);
      }
      header.append(wsFields);
      if (test.instructions) {
        const inst = document.createElement("p");
        inst.className = "instructions";
        inst.textContent = test.instructions;
        header.append(inst);
      }
      root.append(header);

      if (status === "grading") {
        const banner = document.createElement("section");
        banner.className = "banner";
        banner.innerHTML = "<strong>Grading your submission…</strong><span>Answers saved. Follow grading progress in Chat.</span>";
        root.append(banner);
      } else if (status === "grading_failed") {
        const banner = document.createElement("section");
        banner.className = "banner warn";
        const msg = document.createElement("div");
        msg.textContent = "Grading stopped. Your answers and photos are saved.";
        const retryBtn = document.createElement("button");
        retryBtn.id = "retry-grade-btn";
        retryBtn.type = "button";
        retryBtn.className = "primary-btn";
        retryBtn.textContent = "Retry Grading";
        retryBtn.addEventListener("click", () => {
          retryBtn.disabled = true;
          retryBtn.textContent = "Retrying…";
          window.parent.postMessage({ type: "study-studio:retry-grade", slug: DATA.slug }, "*");
        });
        const actions = document.createElement("div");
        actions.append(retryBtn);
        banner.append(msg, actions);
        root.append(banner);
      } else if (status === "graded" && results) {
        const banner = document.createElement("section");
        banner.className = "banner graded";
        const hero = document.createElement("div");
        hero.className = "score-hero";
        const pct = document.createElement("span");
        pct.className = "score-pct";
        pct.textContent = `${results.percent}%`;
        const pts = document.createElement("span");
        pts.className = "score-pts";
        pts.textContent = `${results.earned_points} / ${results.total_points} points`;
        hero.append(pct, pts);
        banner.append(hero);

        if (results.summary) {
          const sumDiv = document.createElement("div");
          renderRichText(sumDiv, results.summary);
          banner.append(sumDiv);
        }
        if ((results.strengths || []).length) {
          const row = document.createElement("div");
          row.className = "pill-group";
          const lbl = document.createElement("span");
          lbl.className = "pill-label";
          lbl.textContent = "Strengths:";
          row.append(lbl);
          for (const s of results.strengths) {
            const b = document.createElement("span");
            b.className = "badge correct";
            b.textContent = s;
            row.append(b);
          }
          banner.append(row);
        }
        if ((results.focus_areas || []).length) {
          const row = document.createElement("div");
          row.className = "pill-group";
          const lbl = document.createElement("span");
          lbl.className = "pill-label";
          lbl.textContent = "Focus next:";
          row.append(lbl);
          for (const f of results.focus_areas) {
            const b = document.createElement("span");
            b.className = "badge partial";
            b.textContent = f;
            row.append(b);
          }
          banner.append(row);
        }
        const actions = document.createElement("div");
        actions.className = "header-actions";
        const missedCount = (results.questions || []).filter((r) => r.status !== "correct").length;

        const retakeBtn = document.createElement("button");
        retakeBtn.type = "button";
        if (missedCount > 0) {
          retakeBtn.className = "primary-btn";
          retakeBtn.textContent = `Retake Missed (${missedCount})`;
          retakeBtn.title = "Create an instant retake test with only the questions you missed or got partial credit on";
        } else {
          retakeBtn.className = "ghost-btn";
          retakeBtn.textContent = "Retake Full Test";
          retakeBtn.title = "Create a fresh clean copy of this test to re-solve cold";
        }
        retakeBtnLabel = retakeBtn.textContent;
        retakeBtnRef = retakeBtn;
        retakeBtn.addEventListener("click", () => {
          retakeBtn.disabled = true;
          retakeBtn.textContent = "Creating retake…";
          window.parent.postMessage({
            type: "study-studio:retake-test",
            slug: DATA.slug,
            mode: missedCount > 0 ? "missed" : "all",
          }, "*");
        });

        const targetBtn = document.createElement("button");
        targetBtn.type = "button";
        targetBtn.className = missedCount > 0 ? "ghost-btn" : "primary-btn";
        targetBtn.textContent = (results.focus_areas || []).length
          ? "Target Weak Areas"
          : "Generate New Test";
        targetBtn.title = "Generate a new practice test targeting weak areas";
        targetBtn.addEventListener("click", () => requestNewTest(results.focus_areas || []));

        const reviewBtn = document.createElement("button");
        reviewBtn.type = "button";
        reviewBtn.className = "ghost-btn";
        reviewBtn.textContent = "Walk through mistakes in Chat";
        reviewBtn.addEventListener("click", () => {
          window.parent.postMessage({
            type: "study-studio:prompt",
            prompt: `Walk me through the questions I missed or lost partial credit on in ${test.title}, one question at a time.`,
          }, "*");
        });
        actions.append(retakeBtn, targetBtn, reviewBtn);
        banner.append(actions);
        root.append(banner);
      }

      if ((test.questions || []).length > 0 && (status === "ready" || (status === "graded" && results))) {
        const nav = document.createElement("nav");
        nav.id = "question-navigator";
        nav.className = "q-nav tb-no-print";
        nav.setAttribute("aria-label", "Question navigator");

        const pillsWrap = document.createElement("div");
        pillsWrap.className = "q-nav-pills";

        (test.questions || []).forEach((q, idx) => {
          const pill = document.createElement("button");
          pill.id = `q-nav-${q.id}`;
          pill.type = "button";
          pill.className = "q-nav-btn num";
          if (status === "graded" && results) {
            const qRes = resultsById.get(q.id);
            const st = qRes?.status || "incorrect";
            const icon = st === "correct" ? "✓" : st === "partial" ? "◐" : "✗";
            const stLabel = st === "correct" ? "Correct" : st === "partial" ? "Partial" : "Missed";
            pill.classList.add(st);
            pill.textContent = `Q${idx + 1} ${icon}`;
            pill.setAttribute("aria-label", `Jump to Question ${idx + 1} (${stLabel})`);
          } else {
            pill.textContent = `Q${idx + 1}`;
            pill.setAttribute("aria-label", `Jump to Question ${idx + 1}`);
          }
          pill.addEventListener("click", () => jumpToQuestion(q.id));
          pillsWrap.append(pill);
        });

        const navMeta = document.createElement("div");
        navMeta.className = "q-nav-meta";
        if (status === "ready") {
          const summaryEl = document.createElement("span");
          summaryEl.id = "q-nav-summary";
          summaryEl.className = "num";
          navMeta.append(summaryEl);
        } else if (status === "graded" && results) {
          const missedTotal = (results.questions || []).filter((r) => r.status !== "correct").length;
          if (missedTotal > 0) {
            const filterBtn = document.createElement("button");
            filterBtn.id = "missed-only-toggle";
            filterBtn.type = "button";
            filterBtn.className = "filter-toggle-btn";
            filterBtn.textContent = `Missed only (${missedTotal})`;
            filterBtn.setAttribute("aria-pressed", missedOnly ? "true" : "false");
            filterBtn.addEventListener("click", () => {
              missedOnly = !missedOnly;
              applyMissedFilter();
            });
            navMeta.append(filterBtn);
          }
        }
        nav.append(pillsWrap, navMeta);
        root.append(nav);
      }

      const readonly = status !== "ready";
      const containerEl = readonly ? root : document.createElement("form");
      if (!readonly) {
        containerEl.className = "test-form";
        disableAutofill(containerEl);
        containerEl.noValidate = true;
        containerEl.addEventListener("submit", handleSubmit);
        root.append(containerEl);
      }

      (test.questions || []).forEach((q, idx) => {
        const res = resultsById.get(q.id) || null;
        const saved = DATA.submission?.answers?.[q.id] || {};
        const card = document.createElement("article");
        card.id = `q-card-${q.id}`;
        const keepWholeCard = q.type !== "free_response" ? " tb-print-keep" : "";
        card.className = "q-card" + keepWholeCard + (res ? ` ${res.status}` : "") + (!readonly && flagged[q.id] ? " is-flagged" : "");

        const stemWrap = document.createElement("div");
        stemWrap.className = "q-stem tb-print-keep";

        const qHead = document.createElement("div");
        qHead.className = "q-head";
        const qMeta = document.createElement("div");
        qMeta.className = "q-meta";
        const qNum = document.createElement("h2");
        qNum.className = "q-num";
        qNum.textContent = `Question ${idx + 1}`;
        qMeta.append(qNum);
        qHead.append(qMeta);

        const headRight = document.createElement("div");
        headRight.className = "q-head-right";
        if (!readonly) {
          const flagBtn = document.createElement("button");
          flagBtn.type = "button";
          flagBtn.className = "flag-btn tb-no-print";
          flagBtn.setAttribute("aria-pressed", flagged[q.id] ? "true" : "false");
          flagBtn.textContent = flagged[q.id] ? "⚑ Flagged" : "⚑ Flag";
          flagBtn.setAttribute("aria-label", `Flag Question ${idx + 1} for review`);
          flagBtn.addEventListener("click", () => {
            flagged[q.id] = !flagged[q.id];
            const isF = Boolean(flagged[q.id]);
            flagBtn.setAttribute("aria-pressed", isF ? "true" : "false");
            flagBtn.textContent = isF ? "⚑ Flagged" : "⚑ Flag";
            card.classList.toggle("is-flagged", isF);
            updateQuestionNav();
            postDraftState();
          });
          headRight.append(flagBtn);
        }

        const scoreBadge = document.createElement("span");
        if (res) {
          scoreBadge.className = `badge num graded-score-badge ${res.status}`;
          const icon = res.status === "correct" ? "✓" : res.status === "partial" ? "◐" : "✗";
          const statusLabel = res.status === "correct" ? "Correct" : res.status === "partial" ? "Partial" : "Missed";
          scoreBadge.textContent = `${icon} ${statusLabel} · ${res.earned_points}/${res.max_points} pts`;
          headRight.append(scoreBadge);

          const wsPtsBadge = document.createElement("span");
          wsPtsBadge.className = "badge num tb-print-only worksheet-pts-badge";
          wsPtsBadge.textContent = `${q.points} pts`;
          headRight.append(wsPtsBadge);
        } else {
          scoreBadge.className = "badge num";
          scoreBadge.textContent = `${q.points} pts`;
          headRight.append(scoreBadge);
        }
        qHead.append(headRight);
        stemWrap.append(qHead);

        const tagsRow = document.createElement("div");
        tagsRow.className = "q-tags-row";
        const typeBadge = document.createElement("span");
        typeBadge.className = "badge";
        typeBadge.textContent = q.type === "multiple_choice"
          ? "Multiple Choice"
          : q.type === "short_answer"
            ? "Short Answer"
            : "Free Response";
        tagsRow.append(typeBadge);
        if (q.topic_tag) {
          const tag = document.createElement("span");
          tag.className = "badge";
          tag.textContent = q.topic_tag;
          tagsRow.append(tag);
        }
        stemWrap.append(tagsRow);

        const promptEl = document.createElement("div");
        promptEl.className = "q-prompt";
        renderRichText(promptEl, q.prompt);
        stemWrap.append(promptEl);
        card.append(stemWrap);

        if (q.type === "multiple_choice") {
          const fieldset = document.createElement("fieldset");
          fieldset.className = "choices-fieldset";
          const legend = document.createElement("legend");
          legend.className = "visually-hidden";
          legend.textContent = `Answer choices for Question ${idx + 1}`;
          fieldset.append(legend);

          const choicesWrap = document.createElement("div");
          choicesWrap.className = "choices";
          for (const ch of q.choices || []) {
            const radioId = `q-${q.id}-opt-${ch.id}`;
            const label = document.createElement("label");
            label.htmlFor = radioId;
            const isSelected = (readonly ? saved.choice : draft[q.id].choice) === ch.id;
            const isKey = status === "graded" && q.answer_key && ch.id.toUpperCase() === q.answer_key.toUpperCase();
            let cls = "choice-option";
            if (readonly) cls += " readonly";
            if (isKey) cls += " is-key";
            else if (status === "graded" && isSelected && !isKey) cls += " is-wrong";
            else if (isSelected) cls += " selected";
            label.className = cls;

            const radio = document.createElement("input");
            radio.type = "radio";
            radio.id = radioId;
            radio.name = `q-${q.id}`;
            radio.value = ch.id;
            radio.checked = isSelected;
            radio.disabled = readonly;
            radio.addEventListener("change", () => {
              draft[q.id].choice = ch.id;
              for (const opt of choicesWrap.querySelectorAll(".choice-option")) {
                opt.classList.toggle("selected", opt.querySelector("input")?.checked);
              }
              updateSubmitUi();
              postContext();
              postDraftState();
            });

            const bubble = document.createElement("span");
            bubble.className = "mc-print-bubble tb-print-only";
            bubble.setAttribute("aria-hidden", "true");
            const cid = document.createElement("span");
            cid.className = "choice-id";
            cid.textContent = `${ch.id}.`;
            const ctext = document.createElement("div");
            appendInline(ctext, ch.text);
            label.append(radio, bubble, cid, ctext);
            choicesWrap.append(label);
          }
          fieldset.append(choicesWrap);
          card.append(fieldset);
        } else if (!readonly) {
          const isShort = q.type === "short_answer";
          const taId = `answer-${q.id}`;
          const taLabel = document.createElement("label");
          taLabel.htmlFor = taId;
          taLabel.className = "visually-hidden";
          taLabel.textContent = `Answer for Question ${idx + 1}`;
          card.append(taLabel);

          const growWrap = document.createElement("div");
          growWrap.className = "growable-textarea" + (isShort ? " short" : "");
          growWrap.dataset.replicatedValue = draft[q.id].text;

          const ta = document.createElement("textarea");
          ta.id = taId;
          ta.name = `q-${q.id}`;
          ta.className = "answer-textarea" + (isShort ? " short" : "");
          ta.rows = isShort ? 2 : 4;
          ta.placeholder = isShort
            ? "Type your answer…"
            : "Show your work or write your explanation…";
          disableAutofill(ta);
          ta.value = draft[q.id].text;
          ta.addEventListener("input", () => {
            draft[q.id].text = ta.value;
            if (!SUPPORTS_FIELD_SIZING) {
              growWrap.dataset.replicatedValue = ta.value;
            }
            const errEl = document.getElementById("submit-error");
            if (errEl) errEl.textContent = "";
            updateSubmitUi();
            scheduleDraftSync();
          });
          ta.addEventListener("blur", () => {
            postDraftState();
          });
          growWrap.append(ta);
          card.append(growWrap);

          const photoRow = document.createElement("div");
          photoRow.className = "photo-row";
          const controls = document.createElement("div");
          controls.className = "photo-controls";
          const photoInput = document.createElement("input");
          photoInput.type = "file";
          photoInput.accept = "image/*,.heic,.heif";
          photoInput.multiple = true;
          photoInput.hidden = true;
          const photoBtn = document.createElement("button");
          photoBtn.type = "button";
          photoBtn.className = "ghost-btn";
          photoBtn.innerHTML = `<span aria-hidden="true">📷</span> Attach photo of handwritten work`;
          photoBtn.setAttribute("aria-label", `Attach photo of handwritten work for Question ${idx + 1}`);
          photoBtn.addEventListener("click", () => photoInput.click());
          const hint = document.createElement("span");
          hint.className = "photo-hint";
          hint.textContent = "Optional";
          controls.append(photoBtn, photoInput, hint);

          const previewGrid = document.createElement("div");
          previewGrid.className = "photo-grid";
          const renderPreviews = () => {
            previewGrid.replaceChildren();
            (pendingFiles[q.id] || []).forEach((item, fIdx) => {
              const box = document.createElement("div");
              box.className = "photo-thumb";
              const zoomBtn = document.createElement("button");
              zoomBtn.type = "button";
              zoomBtn.className = "photo-zoom-btn";
              zoomBtn.setAttribute("aria-label", `Zoom photo: ${item.file.name}`);
              zoomBtn.addEventListener("click", () => openPhotoLightbox(item.url, item.file.name));
              const img = document.createElement("img");
              img.src = item.url;
              img.alt = `Attached photo: ${item.file.name}`;
              zoomBtn.append(img);
              const cap = document.createElement("div");
              cap.className = "photo-caption";
              cap.textContent = item.file.name;
              const rm = document.createElement("button");
              rm.type = "button";
              rm.className = "photo-rm";
              rm.textContent = "✕";
              rm.setAttribute("aria-label", `Remove ${item.file.name}`);
              rm.addEventListener("click", () => {
                URL.revokeObjectURL(item.url);
                pendingFiles[q.id].splice(fIdx, 1);
                renderPreviews();
                updateSubmitUi();
                postDraftState();
              });
              box.append(zoomBtn, cap, rm);
              previewGrid.append(box);
            });
          };
          photoInput.addEventListener("change", () => {
            for (const file of photoInput.files || []) {
              pendingFiles[q.id].push({ file, url: URL.createObjectURL(file) });
            }
            photoInput.value = "";
            renderPreviews();
            updateSubmitUi();
            postDraftState();
          });
          photoRow.append(controls, previewGrid);
          card.append(photoRow);
        } else {
          const ansDiv = document.createElement("div");
          const hasText = Boolean((saved.text || "").trim());
          ansDiv.className = "readonly-answer" + (hasText ? "" : " empty");
          ansDiv.textContent = hasText
            ? saved.text
            : (saved.photos && saved.photos.length ? "(Handwritten work attached below)" : "No typed answer submitted.");
          card.append(ansDiv);
          if (saved.photos && saved.photos.length) {
            card.append(buildPhotoGallery(saved.photos));
          }
        }

        if (q.type !== "multiple_choice") {
          const workArea = document.createElement("div");
          workArea.setAttribute("aria-hidden", "true");
          if (q.type === "short_answer") {
            workArea.className = "worksheet-work-area short-answer tb-print-only";
            for (let lineIdx = 0; lineIdx < 3; lineIdx += 1) {
              const line = document.createElement("div");
              line.className = "worksheet-ruled-line";
              workArea.append(line);
            }
          } else {
            const isLarge = Number(q.points || 0) >= 15;
            workArea.className = "worksheet-work-area free-response tb-print-only" + (isLarge ? " is-large" : "");
            const workLbl = document.createElement("span");
            workLbl.className = "worksheet-work-label";
            workLbl.textContent = "Show your work";
            workArea.append(workLbl);
          }
          card.append(workArea);
        }

        if (res) {
          if (res.feedback) {
            const fb = document.createElement("div");
            fb.className = "feedback-box";
            const h3 = document.createElement("h3");
            h3.textContent = "Tutor Feedback";
            const body = document.createElement("div");
            renderRichText(body, res.feedback);
            fb.append(h3, body);
            card.append(fb);
          }
          if (res.solution) {
            const det = document.createElement("details");
            det.className = "solution-details";
            if (res.status !== "correct") det.open = true;
            const sum = document.createElement("summary");
            sum.textContent = "Worked Solution";
            const body = document.createElement("div");
            body.className = "solution-body";
            renderRichText(body, res.solution);
            det.append(sum, body);
            card.append(det);
          }
          const qFooter = document.createElement("div");
          qFooter.className = "q-footer";
          const askBtn = document.createElement("button");
          askBtn.type = "button";
          askBtn.className = "ghost-btn";
          askBtn.textContent = `Ask tutor about Q${idx + 1}`;
          askBtn.addEventListener("click", () => {
            window.parent.postMessage({
              type: "study-studio:prompt",
              prompt: `Can you help me understand Question ${idx + 1} (${q.topic_tag || q.id}) from ${test.title}? Walk me through it step by step.`,
            }, "*");
          });
          qFooter.append(askBtn);
          const remBtn = document.createElement("button");
          remBtn.type = "button";
          remBtn.className = "ghost-btn remember-btn";
          remBtn.textContent = "Remember";
          remBtn.title = "Save a flashcard from this question to Memory";
          remBtn.addEventListener("click", () => {
            window.parent.postMessage({
              type: "study-studio:remember",
              payload: {
                slug: test.slug || "",
                testTitle: test.title || "",
                questionId: q.id || "",
                questionNumber: idx + 1,
                topicTag: q.topic_tag || "",
                prompt: q.prompt || "",
                feedback: res.feedback || "",
                solution: res.solution || "",
              },
            }, "*");
          });
          qFooter.append(remBtn);
          card.append(qFooter);
        } else if (!readonly) {
          const qFooter = document.createElement("div");
          qFooter.className = "q-footer";
          const hintBtn = document.createElement("button");
          hintBtn.type = "button";
          hintBtn.className = "ghost-btn hint-btn";
          hintBtn.textContent = "Hint";
          hintBtn.title = "Get a no-spoiler hint from the tutor in Chat";
          hintBtn.setAttribute("aria-label", `Get a no-spoiler hint for Question ${idx + 1}`);
          hintBtn.addEventListener("click", () => {
            window.parent.postMessage({
              type: "study-studio:prompt",
              prompt: `Give me a short, no-spoiler Socratic hint for Question ${idx + 1} (${q.topic_tag || q.id}) on ${test.title}. Do NOT reveal the final answer—just nudge me toward the right first step.`,
            }, "*");
          });
          qFooter.append(hintBtn);
          card.append(qFooter);
        }

        containerEl.append(card);
      });

      if (!readonly) {
        const bar = document.createElement("div");
        bar.className = "submit-bar tb-no-print";
        const left = document.createElement("div");
        const prog = document.createElement("div");
        prog.id = "progress-text";
        prog.className = "progress-text";
        const errP = document.createElement("p");
        errP.id = "submit-error";
        errP.className = "error-msg";
        errP.setAttribute("role", "alert");
        left.append(prog, errP);

        const submitBtn = document.createElement("button");
        submitBtn.id = "submit-btn";
        submitBtn.type = "submit";
        submitBtn.className = "primary-btn";
        submitBtn.textContent = "Submit for Grading";

        bar.append(left, submitBtn);
        containerEl.append(bar);
        updateSubmitUi();
        syncTimerUi();
      } else if (status === "graded" && results) {
        applyMissedFilter();
      }
      postContext();
      if (status === "ready") {
        if (countAnswered() > 0) {
          postDraftState();
        }
        window.parent.postMessage({ type: "study-studio:draft-request", slug: DATA.slug }, "*");
      } else {
        postDraftState();
      }
    }

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", render);
    } else {
      render();
    }"""
