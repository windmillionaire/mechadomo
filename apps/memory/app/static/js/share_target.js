/* PWA Web Share Target payload consumer (memory-share-v1 CacheStorage). */

const SHARE_CACHE = "memory-share-v1";

/**
 * Consume and clear a pending share_id from CacheStorage if present in the URL query.
 * @returns {Promise<{ text: string, file: File | null, error: string } | null>}
 */
export async function consumePendingShareTarget() {
  if (typeof window === "undefined") return null;
  const params = new URLSearchParams(window.location.search);
  const shareId = params.get("share_id") || "";
  const shareError = params.get("share_error") || "";
  if (!shareId && !shareError) return null;

  // Clean query string immediately so refresh doesn't re-trigger
  const cleanUrl = `${window.location.pathname}${window.location.hash || ""}`;
  window.history.replaceState(null, "", cleanUrl);

  if (shareError) {
    return { text: "", file: null, error: shareError };
  }
  if (typeof caches === "undefined") return null;

  try {
    const cache = await caches.open(SHARE_CACHE);
    const metaKey = `/_share-cache/${shareId}/meta`;
    const metaResp = await cache.match(metaKey);
    if (!metaResp) return null;
    const meta = await metaResp.json();
    await cache.delete(metaKey);

    let file = null;
    if (meta?.file?.key) {
      const fileResp = await cache.match(meta.file.key);
      if (fileResp) {
        const blob = await fileResp.blob();
        file = new File([blob], String(meta.file.name || "shared.png"), {
          type: String(meta.file.type || blob.type || "image/png"),
        });
      }
      await cache.delete(meta.file.key);
    }

    const parts = [meta?.title, meta?.text, meta?.url]
      .map((s) => String(s || "").trim())
      .filter(Boolean);
    return { text: parts.join("\n"), file, error: "" };
  } catch {
    return { text: "", file: null, error: "read_failed" };
  }
}
