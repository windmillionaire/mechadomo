import {
  attachAutofillPane,
  closeDialog,
  disableAutofill,
  focusIfFinePointer,
  openDialog,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, setBtnLoading, setSelectValueWithFallback } from "../dom.js";
import { actions, getActiveProfile, refs, state } from "../state.js";
import { renderPlacementReport } from "../views/profile.js";

// ── Shared attachAutofillPane Modals (Cards + Drills) ────────────────────────

function defaultDeckName() {
  return (
    $("cards-deck-filter")?.value ||
    state.reviewQueue?.decks?.[0]?.deck ||
    state.allCardDecks?.[0] ||
    "Everyday Phrases"
  );
}

function populateCardFormFields(item) {
  const defaultVoice = getActiveProfile()?.spoken_dialect || "es-MX";
  const filled = [];
  const setVal = (id, val) => {
    const el = $(id);
    const clean = val === null || val === undefined ? "" : String(val).trim();
    el.value = clean;
    if (clean) filled.push(el);
  };
  setVal("card-deck-input", item.deck || defaultDeckName());
  const validTypes = new Set(["speak", "recall", "listen", "cloze", "sign"]);
  $("card-type-input").value = validTypes.has(item.card_type) ? item.card_type : "speak";
  setVal("card-front-input", item.front || "");
  setVal("card-back-input", item.back || "");
  setVal("card-example-input", item.example || "");
  setSelectValueWithFallback($("card-voice-input"), item.tts_dialect || item.voice_dialect || defaultVoice);
  setVal("card-notes-input", item.notes || "");
  return filled;
}

function renderCardBatchPreview() {
  const host = $("card-batch-host");
  host.replaceChildren();
  if (refs.extractedBatchCards.length <= 1) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const head = document.createElement("div");
  head.className = "row-between";
  const title = document.createElement("strong");
  title.textContent = `Extracted ${refs.extractedBatchCards.length} flashcards`;
  const hint = document.createElement("span");
  hint.className = "muted tiny";
  hint.textContent = "Import all at once or edit the 1st below";
  head.append(title, hint);

  const list = document.createElement("div");
  list.className = "autofill-batch-list";
  refs.extractedBatchCards.forEach((c, idx) => {
    const row = document.createElement("div");
    row.className = "autofill-batch-row";

    const txt = document.createElement("div");
    txt.className = "autofill-batch-text";
    const front = document.createElement("strong");
    front.textContent = c.front;
    const back = document.createElement("span");
    back.className = "muted";
    back.textContent = `${c.back} · ${c.deck} (${c.card_type})`;
    txt.append(front, back);

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-chip-close btn-icon-danger";
    rmBtn.setAttribute("aria-label", `Remove extracted card ${c.front}`);
    rmBtn.append(tbIcon("close", "sm"));
    rmBtn.addEventListener("click", () => {
      refs.extractedBatchCards.splice(idx, 1);
      if (refs.extractedBatchCards.length === 1) {
        populateCardFormFields(refs.extractedBatchCards[0]);
        refs.extractedBatchCards = [];
        renderCardBatchPreview();
        refs.cardAutofillCtrl?.setMode("manual");
        focusIfFinePointer($("card-front-input"));
      } else {
        renderCardBatchPreview();
      }
    });

    row.append(txt, rmBtn);
    list.append(row);
  });

  const batchActions = document.createElement("div");
  batchActions.className = "autofill-batch-actions";

  const editOneBtn = document.createElement("button");
  editOneBtn.type = "button";
  editOneBtn.className = "btn btn-secondary btn-sm";
  const eoSpan = document.createElement("span");
  eoSpan.textContent = "Edit 1st in Manual";
  editOneBtn.append(eoSpan);
  editOneBtn.addEventListener("click", () => {
    if (refs.extractedBatchCards[0]) populateCardFormFields(refs.extractedBatchCards[0]);
    refs.extractedBatchCards = [];
    renderCardBatchPreview();
    refs.cardAutofillCtrl?.setMode("manual");
    focusIfFinePointer($("card-front-input"));
  });

  const importBtn = document.createElement("button");
  importBtn.type = "button";
  importBtn.className = "btn btn-primary btn-sm";
  const impSpan = document.createElement("span");
  impSpan.textContent = `Import all ${refs.extractedBatchCards.length} cards`;
  importBtn.append(impSpan);
  importBtn.addEventListener("click", async () => {
    importBtn.disabled = true;
    impSpan.textContent = "Importing...";
    try {
      const activeProf = getActiveProfile();
      const payloadCards = refs.extractedBatchCards.map((c) => ({
        deck: c.deck,
        card_type: c.card_type,
        front: c.front,
        back: c.back,
        example: c.example || "",
        notes: c.notes || "",
        voice_dialect: c.tts_dialect || c.voice_dialect || activeProf?.spoken_dialect || "es-MX",
      }));
      const res = await apiJson("/api/cards/import", {
        method: "POST",
        body: JSON.stringify({
          profile_id: activeProf?.id || "",
          cards: payloadCards,
        }),
      });
      closeDialog($("card-dialog"));
      await Promise.all([
        actions.loadAllCards?.(),
        actions.loadReviewQueue?.(),
        actions.loadProfiles?.(),
      ]);
      const count = Number(res.imported ?? payloadCards.length);
      showToast(
        count > 0 ? `Imported ${count} flashcard${count === 1 ? "" : "s"}.` : "Those cards already exist in your deck.",
        { tone: "ok" },
      );
    } catch (err) {
      refs.cardAutofillCtrl?.setStatus(err.message || "Could not import cards.", { tone: "danger" });
      importBtn.disabled = false;
      impSpan.textContent = `Import all ${refs.extractedBatchCards.length} cards`;
    }
  });

  batchActions.append(editOneBtn, importBtn);
  host.append(head, list, batchActions);
}

export function parseFocusSoundsInput(raw) {
  const parts = String(raw || "")
    .split(/[,;\n]+/)
    .map((s) =>
      s
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9_]+/g, "_")
        .replace(/^_+|_+$/g, "")
        .slice(0, 60),
    )
    .filter(Boolean);
  const seen = new Set();
  const out = [];
  for (const tag of parts) {
    if (seen.has(tag)) continue;
    seen.add(tag);
    out.push(tag);
    if (out.length >= 10) break;
  }
  return out;
}

function renderDrillTroubleTagChips() {
  const wrap = $("drill-trouble-tags-wrap");
  const host = $("drill-trouble-tags");
  const input = $("drill-focus-sounds-input");
  if (!wrap || !host || !input) return;

  const spots = Array.isArray(state.troubleSpots) ? state.troubleSpots : [];
  const tags = [];
  const seen = new Set();
  for (const ts of spots) {
    const clean = parseFocusSoundsInput(ts?.tag || "")[0];
    if (!clean || seen.has(clean)) continue;
    seen.add(clean);
    tags.push({ tag: clean, label: String(ts?.label || clean.replace(/_/g, " ")).trim() });
  }
  if (!tags.length) {
    wrap.hidden = true;
    host.replaceChildren();
    return;
  }

  wrap.hidden = false;
  const activeSet = new Set(parseFocusSoundsInput(input.value));
  host.replaceChildren();
  for (const item of tags) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const pressed = activeSet.has(item.tag);
    btn.setAttribute("aria-pressed", String(pressed));
    const span = document.createElement("span");
    span.textContent = item.label;
    btn.append(span);
    btn.addEventListener("click", () => {
      const current = parseFocusSoundsInput(input.value);
      const next = current.includes(item.tag)
        ? current.filter((t) => t !== item.tag)
        : [...current, item.tag];
      input.value = next.join(", ");
      renderDrillTroubleTagChips();
    });
    host.append(btn);
  }
}

export function initAutofillDialogs() {
  const cardDlg = $("card-dialog");
  refs.cardAutofillCtrl = attachAutofillPane(cardDlg, {
    endpoint: "/api/cards/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      const activeProf = getActiveProfile();
      if (text) fd.append("text", text);
      if (activeProf?.id) fd.append("profile_id", activeProf.id);
      if (file) fd.append("file", file, file.name || "capture.png");
      return {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal,
      };
    },
    onExtracted: (data, { setStatus }) => {
      const list = Array.isArray(data.cards) && data.cards.length ? data.cards : [data];
      const filled = populateCardFormFields(list[0]);
      if (list.length > 1) {
        refs.extractedBatchCards = list.slice();
        renderCardBatchPreview();
        setStatus(`Found ${list.length} cards — import all above or edit the 1st below.`, { tone: "ok" });
      } else {
        refs.extractedBatchCards = [];
        renderCardBatchPreview();
        setStatus("Autofilled — review & save.", { tone: "ok" });
      }
      return filled;
    },
  });

  $("card-autofill-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      refs.cardAutofillCtrl.runExtract();
    }
  });

  cardDlg.addEventListener("close", () => {
    refs.extractedBatchCards = [];
    renderCardBatchPreview();
    refs.cardAutofillCtrl.reset();
  });

  const drillDlg = $("drill-dialog");
  refs.drillAutofillCtrl = attachAutofillPane(drillDlg, {
    endpoint: "/api/drills/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      const activeProf = getActiveProfile();
      if (text) fd.append("text", text);
      if (activeProf?.id) fd.append("profile_id", activeProf.id);
      if (file) fd.append("file", file, file.name || "capture.png");
      return {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal,
      };
    },
    onExtracted: (res, { setStatus }) => {
      const filled = [];
      const setVal = (id, val) => {
        const el = $(id);
        const clean = val === null || val === undefined ? "" : String(val).trim();
        el.value = clean;
        if (clean) filled.push(el);
      };
      setVal("drill-title-input", res.title || "");
      const validCats = new Set(["scenario", "minimal_pairs", "shadowing"]);
      $("drill-category-input").value = validCats.has(res.category) ? res.category : "scenario";
      setVal("drill-diff-input", res.cefr_level || res.difficulty || getActiveProfile()?.cefr_level || "A2");
      setVal("drill-prompt-input", res.instructions || res.prompt || "");
      setVal("drill-target-input", res.reference_phrase || res.target_phrase || "");
      const extractedSounds = Array.isArray(res.focus_sounds)
        ? parseFocusSoundsInput(res.focus_sounds.join(", "))
        : [];
      setVal("drill-focus-sounds-input", extractedSounds.join(", "));
      renderDrillTroubleTagChips();
      setStatus("Autofilled — review & save.", { tone: "ok" });
      return filled;
    },
  });

  $("drill-autofill-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      refs.drillAutofillCtrl.runExtract();
    }
  });

  drillDlg.addEventListener("close", () => {
    refs.drillAutofillCtrl.reset();
  });
}

export function openCardDialog(card = null) {
  const isEdit = Boolean(card);
  const activeProf = getActiveProfile();
  refs.extractedBatchCards = [];
  renderCardBatchPreview();
  refs.cardAutofillCtrl.reset();
  $("card-dialog-title").textContent = isEdit ? "Edit Flashcard" : "Add Flashcard";
  $("card-edit-id").value = card ? card.id : "";
  $("card-deck-input").value = card ? card.deck : defaultDeckName();
  $("card-type-input").value = card ? card.card_type : "speak";
  $("card-front-input").value = card ? card.front : "";
  $("card-back-input").value = card ? card.back : "";
  $("card-example-input").value = card ? card.example : "";
  setSelectValueWithFallback($("card-voice-input"), card ? card.voice_dialect : activeProf?.spoken_dialect || "es-MX");
  $("card-notes-input").value = card ? card.notes : "";
  $("card-mode-toggle").hidden = isEdit;
  setBtnLoading($("card-save-btn"), false);
  refs.cardAutofillCtrl.open({ mode: isEdit ? "manual" : "autofill" });
  window.requestAnimationFrame(() => {
    focusIfFinePointer(isEdit ? $("card-front-input") : $("card-autofill-text"));
  });
}

export function openDrillDialog() {
  $("drill-form").reset();
  $("drill-diff-input").value = getActiveProfile()?.cefr_level || "A2";
  $("drill-focus-sounds-input").value = "";
  renderDrillTroubleTagChips();
  refs.drillAutofillCtrl.reset();
  setBtnLoading($("drill-save-btn"), false);
  refs.drillAutofillCtrl.open({ mode: "autofill" });
  window.requestAnimationFrame(() => {
    focusIfFinePointer($("drill-autofill-text"));
  });
}

// ── Profile Dialog ───────────────────────────────────────────────────────────

export function parseInterestsInput(raw) {
  const parts = String(raw || "")
    .split(/[,;\n]+/)
    .map((s) => s.trim().slice(0, 80))
    .filter(Boolean);
  const seen = new Set();
  const out = [];
  for (const item of parts) {
    const key = item.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
    if (out.length >= 15) break;
  }
  return out;
}

export function fillProfileFieldsFromPreset(presetKey) {
  const found = state.presets.find((p) => p.key === presetKey);
  const p = found?.profile || {
    name: "",
    spoken_dialect: "",
    listening_dialect: "",
    secondary_lang: "",
    cefr_level: "A2",
    goal_title: "",
    goal_date: "",
    daily_new_limit: 12,
    interests: [],
    notes: "",
  };
  $("profile-name-input").value = p.name || "";
  $("profile-spoken-input").value = p.spoken_dialect || "";
  $("profile-listening-input").value = p.listening_dialect || "";
  $("profile-secondary-input").value = p.secondary_lang || "";
  $("profile-cefr-input").value = p.cefr_level || "A2";
  $("profile-goal-title-input").value = p.goal_title || "";
  $("profile-goal-date-input").value = p.goal_date || "";
  $("profile-daily-limit-input").value = String(p.daily_new_limit || 12);
  $("profile-interests-input").value = Array.isArray(p.interests) ? p.interests.join(", ") : "";
  $("profile-notes-input").value = p.notes || "";
}

export function openProfileDialog(mode = "edit", targetProfile = null, { focusField = "" } = {}) {
  $("profile-mode-input").value = mode;
  const presetWrap = $("profile-preset-wrap");
  setBtnLoading($("profile-save-btn"), false);
  if (mode === "new") {
    $("profile-edit-id").value = "";
    $("profile-dialog-title").textContent = "Add Language Profile";
    $("profile-save-label").textContent = "Add Profile";
    presetWrap.hidden = false;
    const sel = $("profile-preset-select");
    sel.replaceChildren();
    for (const pr of state.presets) {
      const opt = document.createElement("option");
      opt.value = pr.key;
      opt.textContent = pr.title;
      sel.append(opt);
    }
    const cust = document.createElement("option");
    cust.value = "custom";
    cust.textContent = "Blank Custom Profile";
    sel.append(cust);
    fillProfileFieldsFromPreset(sel.value);
  } else {
    const p = targetProfile || state.profile || {};
    $("profile-edit-id").value = p.id || "";
    $("profile-dialog-title").textContent = "Edit Language Profile";
    $("profile-save-label").textContent = "Save Profile";
    presetWrap.hidden = true;
    $("profile-name-input").value = p.name || "";
    $("profile-spoken-input").value = p.spoken_dialect || "es-MX";
    $("profile-listening-input").value = p.listening_dialect || p.spoken_dialect || "es-MX";
    $("profile-secondary-input").value = p.secondary_lang || "";
    $("profile-cefr-input").value = p.cefr_level || "A2";
    $("profile-goal-title-input").value = p.goal_title || "";
    $("profile-goal-date-input").value = p.goal_date || "";
    $("profile-daily-limit-input").value = String(p.daily_new_limit || 12);
    $("profile-interests-input").value = Array.isArray(p.interests) ? p.interests.join(", ") : "";
    $("profile-notes-input").value = p.notes || "";
  }
  const initialFocus = focusField === "interests" ? $("profile-interests-input") : $("profile-name-input");
  openDialog($("profile-dialog"), { initialFocus });
}

// ── 3-Minute Placement Check Dialog ──────────────────────────────────────────

export async function openPlacementDialog(profileId = "") {
  const pid = profileId || state.profile?.id || "";
  $("placement-profile-id").value = pid;
  $("placement-result-host").hidden = true;
  $("placement-result-host").replaceChildren();
  const host = $("placement-items-host");
  host.replaceChildren();
  try {
    const qs = pid ? `?profile_id=${encodeURIComponent(pid)}` : "";
    const data = await apiJson(`/api/placement/items${qs}`);
    $("placement-dialog-title").textContent = data.profile_name
      ? `3-Minute Placement Check · ${data.profile_name}`
      : "3-Minute Placement Check";
    for (const item of data.items || []) {
      const box = document.createElement("div");
      box.className = "list-item-card";
      const lbl = document.createElement("label");
      lbl.htmlFor = `place_${item.id}`;
      lbl.style.fontWeight = "600";
      lbl.textContent = `[${item.level}] ${item.prompt}`;
      const ta = disableAutofill(document.createElement("textarea"));
      ta.id = `place_${item.id}`;
      ta.className = "tb-textarea";
      ta.rows = 2;
      ta.dataset.itemId = item.id;
      ta.dataset.prompt = item.prompt;
      ta.placeholder = "Your response (optional)...";
      box.append(lbl, ta);
      host.append(box);
    }
    openDialog($("placement-dialog"));
  } catch (err) {
    showToast(err.message || "Could not load placement check.", { tone: "danger" });
  }
}

export function openDialogById(id, opts) {
  const dlg = $(id);
  if (dlg) openDialog(dlg, opts);
}

export function closeDialogById(id) {
  const dlg = $(id);
  if (dlg) closeDialog(dlg);
}

export function wireModalEvents() {
  $("drill-focus-sounds-input")?.addEventListener("input", () => {
    renderDrillTroubleTagChips();
  });

  $("drill-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!$("drill-autofill-pane").hidden) {
      refs.drillAutofillCtrl.runExtract();
      return;
    }
    setBtnLoading($("drill-save-btn"), true);
    try {
      await apiJson("/api/speak/drills", {
        method: "POST",
        body: JSON.stringify({
          profile_id: getActiveProfile()?.id || "",
          title: $("drill-title-input").value.trim(),
          category: $("drill-category-input").value,
          difficulty: $("drill-diff-input").value.trim(),
          prompt: $("drill-prompt-input").value.trim(),
          target_phrase: $("drill-target-input").value.trim(),
          focus_sounds: parseFocusSoundsInput($("drill-focus-sounds-input").value),
        }),
      });
      $("drill-form").reset();
      closeDialog($("drill-dialog"));
      await actions.loadSpeakData?.();
      showToast("Created new speaking drill.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not create drill.", { tone: "danger" });
    } finally {
      setBtnLoading($("drill-save-btn"), false);
    }
  });

  $("card-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!$("card-autofill-pane").hidden) {
      refs.cardAutofillCtrl.runExtract();
      return;
    }
    const editId = $("card-edit-id").value;
    const activeProf = getActiveProfile();
    const payload = {
      profile_id: activeProf?.id || "",
      deck: $("card-deck-input").value.trim(),
      card_type: $("card-type-input").value,
      front: $("card-front-input").value.trim(),
      back: $("card-back-input").value.trim(),
      example: $("card-example-input").value.trim(),
      voice_dialect: $("card-voice-input").value,
      notes: $("card-notes-input").value.trim(),
    };
    setBtnLoading($("card-save-btn"), true);
    try {
      if (editId) {
        await apiJson(`/api/cards/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      } else {
        await apiJson("/api/cards", { method: "POST", body: JSON.stringify(payload) });
      }
      closeDialog($("card-dialog"));
      await Promise.all([
        actions.loadAllCards?.(),
        actions.loadReviewQueue?.(),
        actions.loadProfiles?.(),
      ]);
      showToast(editId ? "Updated flashcard." : "Added flashcard.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not save flashcard.", { tone: "danger" });
    } finally {
      setBtnLoading($("card-save-btn"), false);
    }
  });

  $("profile-preset-select").addEventListener("change", (e) => fillProfileFieldsFromPreset(e.target.value));

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const mode = $("profile-mode-input").value;
    const editId = $("profile-edit-id").value || state.profile?.id || "";
    const spoken = $("profile-spoken-input").value.trim();
    const listening = $("profile-listening-input").value.trim() || spoken;
    const payload = {
      name: $("profile-name-input").value.trim(),
      spoken_dialect: spoken,
      listening_dialect: listening,
      secondary_lang: $("profile-secondary-input").value.trim(),
      cefr_level: $("profile-cefr-input").value,
      goal_title: $("profile-goal-title-input").value.trim(),
      goal_date: $("profile-goal-date-input").value.trim(),
      daily_new_limit: Number($("profile-daily-limit-input").value || 12),
      interests: parseInterestsInput($("profile-interests-input").value),
      notes: $("profile-notes-input").value.trim(),
    };
    setBtnLoading($("profile-save-btn"), true);
    try {
      let res;
      if (mode === "new") {
        const presetKey = $("profile-preset-select").value;
        payload.preset_key = presetKey;
        payload.activate = state.profiles.length === 0;
        if (presetKey === "custom" && spoken) {
          payload.target_lang = spoken.replace("_", "-").split("-")[0].toLowerCase();
        }
        res = await apiJson("/api/profiles", { method: "POST", body: JSON.stringify(payload) });
      } else {
        res = await apiJson(`/api/profiles/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      }
      if (res.profiles) state.profiles = res.profiles;
      if (res.active_profile) state.profile = res.active_profile;
      else if (res.profile && res.profile.id === state.profile?.id) state.profile = res.profile;
      closeDialog($("profile-dialog"));
      actions.syncProfileChrome?.();
      actions.renderProfilesTab?.();
      if (mode === "edit" && editId === getActiveProfile()?.id) {
        await actions.loadReviewQueue?.();
      }
      showToast(
        mode === "new" ? `Added profile “${res.profile?.name || payload.name}”.` : "Saved profile.",
        { tone: "ok" },
      );
    } catch (err) {
      showToast(err.message || "Could not save profile.", { tone: "danger" });
    } finally {
      setBtnLoading($("profile-save-btn"), false);
    }
  });

  $("placement-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("placement-submit-btn");
    const pid = $("placement-profile-id").value || state.profile?.id || "";
    const responses = [];
    $("placement-items-host")
      .querySelectorAll("textarea")
      .forEach((ta) => {
        responses.push({ id: ta.dataset.itemId, prompt: ta.dataset.prompt, answer: ta.value.trim() });
      });
    setBtnLoading(btn, true);
    try {
      const res = await apiJson("/api/placement/evaluate", {
        method: "POST",
        body: JSON.stringify({ profile_id: pid, responses }),
      });
      if (res.profiles) state.profiles = res.profiles;
      if (res.active_profile) state.profile = res.active_profile;
      else if (res.profile) state.profile = res.profile;
      actions.syncProfileChrome?.();
      actions.renderProfilesTab?.();
      const host = $("placement-result-host");
      host.replaceChildren();
      host.hidden = false;
      const box = document.createElement("div");
      box.className = "feedback-card";
      renderPlacementReport(box, res.placement);
      host.append(box);
      showToast(`Profile calibrated to ${res.placement.cefr_level}.`, { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Placement evaluation failed.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });
}
