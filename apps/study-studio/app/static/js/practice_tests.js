import { openDialog, showToast } from "toolbox-ui";
import { api } from "./api.js";
import { openPreview, postToArtifactFrame, renderArtifacts } from "./artifacts.js";
import { els, setArtifactExpanded, setDrawerOpen, setMobileView } from "./dom.js";
import { streamTurnRequest } from "./chat.js";
import {
  clearSavedTestDraft,
  getActivePracticeTestSlug,
  saveTestDraft,
  state,
} from "./state.js";
import { renderUploads } from "./uploads.js";

export function openPracticeTestDialog(prefillFocus = "") {
  if (!state.activeTopicId) return;
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    return;
  }
  const title = state.activeTopic?.title || "this topic";
  els.practiceTestDialogTopic.textContent = `Uses the conversation and files in "${title}".`;
  els.testFocusInput.value = prefillFocus || "";
  openDialog(els.practiceTestDialog, { initialFocus: "#test-count-select" });
}

export async function generatePracticeTest({ questionCount, difficulty, questionMix, focus }) {
  if (!state.activeTopicId) return;
  setDrawerOpen(false);
  setArtifactExpanded(false);
  setMobileView("chat");
  await streamTurnRequest({
    url: `/api/topics/${state.activeTopicId}/tests/generate`,
    body: {
      question_count: questionCount,
      difficulty,
      question_mix: questionMix,
      focus,
      model: els.modelSelect.value,
      effort: els.effortSelect.value,
    },
    initialPrompt: `Generate Practice Test (${questionCount} questions · ${difficulty})`,
    badgeLabel: "Practice Test",
    doneToast: "Practice test ready in Study Tool pane",
  });
}

export async function retakePracticeTest({ slug, mode = "missed" }) {
  if (!state.activeTopicId || !slug) return;
  try {
    const res = await api(`/api/topics/${state.activeTopicId}/tests/${encodeURIComponent(slug)}/retake`, {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
    state.artifacts = Array.isArray(res.artifacts) ? res.artifacts : state.artifacts;
    state.artifactToken = res.artifact_token || state.artifactToken;
    await openPreview(res.path, res.title || res.slug, Date.now(), { force: true });
    renderArtifacts();
    setMobileView("artifact");
    const qCount = Number(res.question_count || 0);
    showToast(
      `Ready: instant retake (${qCount} question${qCount === 1 ? "" : "s"})`,
      { tone: "ok" },
    );
  } catch (err) {
    const msg = err?.message || "Could not create retake test.";
    showToast(msg, { tone: "danger" });
    postToArtifactFrame({ type: "study-studio:retake-failed", reason: msg });
  }
}

export async function submitPracticeTestFromIframe({ slug, answers = {}, photos = [], retry = false }) {
  const topicId = state.activeTopicId;
  if (!topicId || !slug) return;
  // Persist even the last keystroke if the frame's debounced save hasn't fired yet.
  if (!retry) saveTestDraft(topicId, slug, answers);
  if (state.streaming || state.bgRunning) {
    showToast("Wait for the current response to finish first.");
    postToArtifactFrame({
      type: "study-studio:submit-rejected",
      reason: "Wait for the current response to finish first.",
    });
    return;
  }

  const priorDraftState = state.activeTestDraft;
  const normalizedAnswers = {};
  for (const [qid, val] of Object.entries(answers || {})) {
    normalizedAnswers[qid] = {
      choice: String(val?.choice || ""),
      text: String(val?.text || ""),
      photos: [],
    };
  }

  const uploadedFilenames = [];
  if (!retry && Array.isArray(photos) && photos.length > 0) {
    showToast(`Uploading ${photos.length} photo(s)…`);
    try {
      for (const item of photos) {
        const qid = String(item?.questionId || "");
        const blob = new Blob([item.buffer], { type: item.type || "image/jpeg" });
        const fd = new FormData();
        fd.append("files", blob, item.name || `${qid || "work"}.jpg`);
        const res = await api(`/api/topics/${topicId}/uploads`, { method: "POST", body: fd });
        for (const u of res.uploads || []) {
          state.uploads.unshift(u);
          uploadedFilenames.push(u.filename);
          if (qid) {
            if (!normalizedAnswers[qid]) {
              normalizedAnswers[qid] = { choice: "", text: "", photos: [] };
            }
            normalizedAnswers[qid].photos.push(u.filename);
          }
        }
      }
      renderUploads();
    } catch (err) {
      const msg = err?.message || "Failed to upload photo.";
      showToast(msg);
      state.activeTestDraft = priorDraftState;
      postToArtifactFrame({ type: "study-studio:submit-rejected", reason: msg });
      return;
    }
  }

  if (state.activeTopicId !== topicId || getActivePracticeTestSlug() !== slug) return;
  let accepted = false;
  await streamTurnRequest({
    url: `/api/topics/${topicId}/tests/${encodeURIComponent(slug)}/submit`,
    onStarted: () => {
      // The server saves submission.json before emitting turn_started.
      accepted = true;
      clearSavedTestDraft(topicId, slug);
      if (state.activeTopicId !== topicId || getActivePracticeTestSlug() !== slug) return;
      state.activeTestDraft = null;
      setArtifactExpanded(false);
      setMobileView("chat");
      showToast(retry ? "Retrying grading in Chat" : "Submitted test for grading in Chat");
    },
    body: {
      answers: normalizedAnswers,
      retry: Boolean(retry),
      model: els.modelSelect.value,
      effort: els.effortSelect.value,
    },
    initialPrompt: retry ? `Retry grading for ${slug}` : `Submitted ${slug} for grading`,
    attachments: uploadedFilenames,
    badgeLabel: "Practice Test",
    doneToast: "Practice test graded — results updated",
  });
  if (!accepted && state.activeTopicId === topicId && getActivePracticeTestSlug() === slug) {
    state.activeTestDraft = priorDraftState;
    postToArtifactFrame({
      type: "study-studio:submit-rejected",
      reason: "Could not confirm submission. Your answers are saved. Check Chat for details and try again.",
    });
  }
}
