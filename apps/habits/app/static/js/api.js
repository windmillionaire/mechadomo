import { showToast } from "./dom.js";
import { localDateIso, tzHeaders } from "./format.js";

function formatApiErrorDetail(detail) {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const msg = item.msg || item.message || "";
          const loc = Array.isArray(item.loc)
            ? item.loc.filter((p) => p !== "body").join(".")
            : "";
          return loc && msg ? `${loc}: ${msg}` : msg;
        }
        return "";
      })
      .filter(Boolean)
      .join("; ");
  }
  if (typeof detail === "object") {
    return String(detail.message || detail.msg || "");
  }
  return String(detail);
}

export async function apiJson(url, options = {}) {
  /** @type {RequestInit} */
  const opts = {
    credentials: "same-origin",
    ...options,
    headers: tzHeaders({ "Content-Type": "application/json", ...options.headers }),
  };
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const msg =
      formatApiErrorDetail(data.detail) ||
      formatApiErrorDetail(data.error) ||
      `Request failed (${resp.status})`;
    /** @type {any} */
    const err = new Error(msg);
    err.status = resp.status;
    throw err;
  }
  return data;
}

/** @returns {RequestInit} */
export function buildTzMultipart({ text, file, signal, extra = null }) {
  const fd = new FormData();
  if (text) fd.append("text", text);
  if (file) fd.append("file", file, file.name || "attachment.png");
  if (extra) {
    for (const [k, v] of Object.entries(extra)) {
      if (v !== undefined && v !== null) fd.append(k, String(v));
    }
  }
  return {
    method: "POST",
    credentials: "same-origin",
    headers: tzHeaders(),
    body: fd,
    signal,
  };
}

export async function downloadExport(format) {
  try {
    const resp = await fetch(`/api/export?format=${encodeURIComponent(format)}`, {
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || `Export failed (${resp.status})`);
    }
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : `habits-export-${localDateIso()}.${format}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`Downloaded ${filename}`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Export failed", { tone: "danger" });
  }
}
