import {
  closeActionMenu,
  createOverflowButton,
  focusIfFinePointer,
  showToast,
  showUndoToast,
  tbIcon,
} from "toolbox-ui";
import { api } from "./api.js";
import { openPreview, renderArtifacts, syncUploadPreviewActions } from "./artifacts.js";
import {
  els,
  previewUrl,
  setCountBadge,
  setDrawerOpen,
  setMobileView,
} from "./dom.js";
import { isImageFilename, state, syncUrlHash } from "./state.js";

const uploadsHandlers = {
  onUploadCountChanged: () => {},
};

export function configureUploadsHandlers(handlers = {}) {
  Object.assign(uploadsHandlers, handlers);
}

function syncTopicUploadCount(topicId) {
  if (!topicId || state.activeTopicId !== topicId) return;
  const listed = state.topics.find((t) => t.id === topicId);
  if (listed) {
    listed.upload_count = state.uploads.length;
    uploadsHandlers.onUploadCountChanged();
  }
}

export function clearStagedFiles() {
  for (const item of state.stagedFiles) {
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
  }
  state.stagedFiles = [];
}

export function normalizeIncomingFiles(fileList) {
  const out = [];
  const rawList = Array.from(fileList || []);
  for (let i = 0; i < rawList.length; i += 1) {
    const file = rawList[i];
    if (!file) continue;
    const rawName = String(file.name || "").trim();
    const isGeneric = !rawName || /^image\.(?:png|jpe?g|webp)$/i.test(rawName);
    if (isGeneric) {
      const sub = (file.type || "image/png").split("/")[1] || "png";
      const ext = sub.replace(/[^a-z0-9]/gi, "").toLowerCase() || "png";
      const uniqueName = `pasted-image-${Date.now()}${i > 0 ? `-${i}` : ""}.${ext}`;
      try {
        out.push(new File([file], uniqueName, { type: file.type || "image/png" }));
        continue;
      } catch {
        // fallback to original File
      }
    }
    out.push(file);
  }
  return out;
}

export function renderPendingAttachments() {
  els.pendingAttachments.replaceChildren();
  const totalCount = state.stagedFiles.length + state.pendingAttachments.length;
  els.pendingAttachments.hidden = totalCount === 0;
  if (els.attachmentQuickActions) {
    els.attachmentQuickActions.hidden = totalCount === 0;
  }

  for (const staged of state.stagedFiles) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    if (staged.previewUrl) {
      const thumb = document.createElement("img");
      thumb.className = "file-chip-thumb";
      thumb.src = staged.previewUrl;
      thumb.alt = "";
      chip.append(thumb);
    }
    const label = document.createElement("span");
    label.className = "file-chip-name";
    label.textContent = staged.name;
    label.title = staged.name;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "btn-chip-close btn-icon-danger";
    rm.setAttribute("aria-label", `Remove ${staged.name}`);
    rm.append(tbIcon("close", "sm"));
    rm.addEventListener("click", () => {
      if (staged.previewUrl) URL.revokeObjectURL(staged.previewUrl);
      state.stagedFiles = state.stagedFiles.filter((s) => s.id !== staged.id);
      renderPendingAttachments();
    });
    chip.append(label, rm);
    els.pendingAttachments.append(chip);
  }

  for (const name of state.pendingAttachments) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    if (isImageFilename(name)) {
      const url = previewUrl(`uploads/${name}`);
      if (url) {
        const thumb = document.createElement("img");
        thumb.className = "file-chip-thumb";
        thumb.src = url;
        thumb.alt = "";
        chip.append(thumb);
      }
    }
    const label = document.createElement("span");
    label.className = "file-chip-name";
    label.textContent = name;
    label.title = name;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "btn-chip-close btn-icon-danger";
    rm.setAttribute("aria-label", `Remove ${name}`);
    rm.append(tbIcon("close", "sm"));
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((n) => n !== name);
      renderPendingAttachments();
    });
    chip.append(label, rm);
    els.pendingAttachments.append(chip);
  }
  syncUploadPreviewActions();
}

function deleteUploadWithUndo(u) {
  const topicId = state.activeTopicId;
  const origIdx = state.uploads.findIndex((x) => x.id === u.id);
  if (origIdx < 0 || !topicId) return;
  const wasAttached = state.pendingAttachments.includes(u.filename);
  const removedUpload = state.uploads[origIdx];

  state.uploads = state.uploads.filter((x) => x.id !== u.id);
  state.pendingAttachments = state.pendingAttachments.filter((n) => n !== u.filename);
  syncTopicUploadCount(topicId);
  renderUploads();
  renderPendingAttachments();

  const restoreFile = () => {
    if (state.activeTopicId !== topicId) return;
    if (!state.uploads.some((x) => x.id === removedUpload.id)) {
      const insertAt = Math.min(origIdx, state.uploads.length);
      state.uploads.splice(insertAt, 0, removedUpload);
    }
    if (wasAttached && !state.pendingAttachments.includes(removedUpload.filename)) {
      state.pendingAttachments.push(removedUpload.filename);
    }
    syncTopicUploadCount(topicId);
    renderUploads();
    renderPendingAttachments();
  };

  showUndoToast(`Deleted "${removedUpload.filename}"`, {
    undoLabel: "Undo",
    durationMs: 5000,
    tone: "warm",
    onUndo: () => {
      restoreFile();
      showToast(`Restored "${removedUpload.filename}"`, { tone: "ok", durationMs: 2600 });
    },
    onCommit: async () => {
      try {
        await api(`/api/topics/${topicId}/uploads/${removedUpload.id}`, {
          method: "DELETE",
          keepalive: true,
        });
        if (state.activeTopicId === topicId && state.activePreviewPath === `uploads/${removedUpload.filename}`) {
          state.activePreviewPath = "";
          state.artifactContext = "";
          syncUrlHash({ replace: true });
          renderArtifacts();
        }
      } catch (err) {
        restoreFile();
        showToast(err.message || "Failed to delete file.", { tone: "danger" });
      }
    },
  });
}

export function renderUploads() {
  closeActionMenu();
  els.sidebarActiveTopicGroup.hidden = !state.activeTopicId;
  els.uploadList.replaceChildren();
  setCountBadge(els.mobileFilesCount, state.uploads.length);

  if (state.uploads.length === 0) {
    const emptyLi = document.createElement("li");
    emptyLi.className = "sidebar-empty-hint";
    emptyLi.textContent = "None yet";
    els.uploadList.append(emptyLi);
    return;
  }

  for (const u of state.uploads) {
    const li = document.createElement("li");
    li.className = "upload-row";
    const nameBtn = document.createElement("button");
    nameBtn.type = "button";
    nameBtn.className = "upload-name";
    nameBtn.textContent = u.filename;
    nameBtn.title = `${u.original_name} (${Math.round(u.size_bytes / 1024)} KB)`;
    nameBtn.addEventListener("click", async () => {
      const opened = await openPreview(`uploads/${u.filename}`, u.filename);
      if (opened) {
        setDrawerOpen(false);
        setMobileView("artifact");
      }
    });

    const moreBtn = createOverflowButton({
      ariaLabel: `Actions for ${u.filename}`,
      title: "File actions",
      items: () => {
        const isAttached = state.pendingAttachments.includes(u.filename);
        const dlUrl = state.activeTopicId
          ? `/api/topics/${encodeURIComponent(state.activeTopicId)}/uploads/${encodeURIComponent(u.id)}/download`
          : "";
        /** @type {import("toolbox-ui").ActionMenuItem[]} */
        const menuItems = [
          {
            label: isAttached ? "Remove from Chat" : "Attach to Chat",
            icon: isAttached ? "check" : "plus",
            onSelect: () => {
              if (state.pendingAttachments.includes(u.filename)) {
                state.pendingAttachments = state.pendingAttachments.filter((n) => n !== u.filename);
                renderPendingAttachments();
                showToast(`Removed "${u.filename}" from chat`, { durationMs: 2200 });
              } else {
                state.pendingAttachments.push(u.filename);
                renderPendingAttachments();
                showToast(`Attached "${u.filename}" to chat`, { tone: "ok", durationMs: 2400 });
              }
            },
          },
        ];
        if (dlUrl) {
          menuItems.push({
            label: "Download",
            icon: "download",
            href: dlUrl,
          });
        }
        menuItems.push(
          { divider: true },
          {
            label: "Delete",
            icon: "trash",
            tone: "danger",
            onSelect: () => deleteUploadWithUndo(u),
          },
        );
        return menuItems;
      },
    });

    li.append(nameBtn, moreBtn);
    els.uploadList.append(li);
  }
}

export async function uploadFileList(fileList, { throwOnError = false } = {}) {
  const files = normalizeIncomingFiles(fileList);
  if (files.length === 0) return true;

  if (!state.activeTopicId) {
    for (const file of files) {
      const isImg = (file.type || "").startsWith("image/") || isImageFilename(file.name);
      state.stagedFiles.push({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        name: file.name || "photo.jpg",
        previewUrl: isImg ? URL.createObjectURL(file) : "",
      });
    }
    renderPendingAttachments();
    els.uploadStatus.textContent = `${files.length} file(s) ready.`;
    setTimeout(() => { els.uploadStatus.textContent = ""; }, 4000);
    focusIfFinePointer(els.promptInput);
    return true;
  }

  const fd = new FormData();
  for (const file of files) {
    fd.append("files", file, file.name || "photo.jpg");
  }
  els.uploadStatus.textContent = `Uploading ${files.length} file(s)…`;
  try {
    const res = await api(`/api/topics/${state.activeTopicId}/uploads`, { method: "POST", body: fd });
    const uploaded = Array.isArray(res.uploads) ? res.uploads : [];
    if (throwOnError && uploaded.length === 0) {
      throw new Error("Failed to upload attached file(s).");
    }
    for (const u of uploaded) {
      state.uploads.unshift(u);
      if (!state.pendingAttachments.includes(u.filename)) {
        state.pendingAttachments.push(u.filename);
      }
    }
    syncTopicUploadCount(state.activeTopicId);
    renderUploads();
    renderPendingAttachments();
    els.uploadStatus.textContent = `Attached ${uploaded.length} file(s).`;
    setTimeout(() => { els.uploadStatus.textContent = ""; }, 3000);
    return true;
  } catch (err) {
    els.uploadStatus.textContent = err.message || "Failed to upload file(s).";
    if (throwOnError) throw err;
    return false;
  }
}
