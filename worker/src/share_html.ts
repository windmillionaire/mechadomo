// Editorial Jewel HTML renderer for Mechadomo public share cards (public.<domain>/s/<slug>)
// Zero external dependencies, zero inline scripts, 100% HTML-escaped, OS light/dark via light-dark() + fallback.

export interface ShareAccent {
	light: string;
	dark: string;
	fg_light: string;
	fg_dark: string;
}

export interface ShareFactItem {
	label: string;
	value: string;
}

export interface ShareActionItem {
	label: string;
	url: string;
	primary?: boolean;
}

export interface ShareCardV1 {
	schema_version: 1;
	slug: string;
	title_slug?: string;
	app_key: string;
	app_name: string;
	suite_name: string;
	repo_url: string;
	accent: ShareAccent;
	kind: "book" | "movie" | "place" | "event" | "item";
	badge: string;
	title: string;
	subtitle?: string;
	rating?: string;
	image_url?: string;
	image_alt?: string;
	meta_pills?: Array<string>;
	facts?: Array<ShareFactItem>;
	description?: string;
	personal_note?: string;
	shared_by?: string;
	actions?: Array<ShareActionItem>;
	created_at: string;
	updated_at: string;
	expires_at?: string;
}

const DEFAULT_SUITE = "Mechadomo";
const DEFAULT_REPO = "https://github.com/windmillionaire/mechadomo";
const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

export function escapeHtml(raw: string): string {
	return String(raw || "")
		.replaceAll("&", "&amp;")
		.replaceAll("<", "&lt;")
		.replaceAll(">", "&gt;")
		.replaceAll('"', "&quot;")
		.replaceAll("'", "&#39;");
}

function safeHex(raw: string | undefined, fallback: string): string {
	const v = String(raw || "").trim();
	return HEX_COLOR_RE.test(v) ? v : fallback;
}

function safeExternalUrl(raw: string | undefined): string {
	const s = String(raw || "").trim();
	if (!s) {
		return "";
	}
	try {
		const parsed = new URL(s);
		if (parsed.protocol === "https:") {
			return parsed.toString();
		}
	} catch {
		return "";
	}
	return "";
}

function baseStyles(accent: ShareAccent): string {
	const aLight = safeHex(accent.light, "#1e663b");
	const aDark = safeHex(accent.dark, "#6ed494");
	const fgLight = safeHex(accent.fg_light, "#ffffff");
	const fgDark = safeHex(accent.fg_dark, "#072413");

	return `:root {
  color-scheme: light dark;
  --bg-light: #f8f7f4;
  --bg-dark: #131518;
  --surface-light: #ffffff;
  --surface-dark: #1b1e23;
  --surface-2-light: #f0eee9;
  --surface-2-dark: #232830;
  --border-light: #dedad1;
  --border-dark: #303640;
  --text-light: #1a1c1e;
  --text-dark: #eceff4;
  --muted-light: #5c626b;
  --muted-dark: #9aa3b2;
  --accent-light: ${aLight};
  --accent-dark: ${aDark};
  --accent-fg-light: ${fgLight};
  --accent-fg-dark: ${fgDark};
  --ok-light: #1b6e3c;
  --ok-dark: #5fd08c;
  --danger-light: #a62626;
  --danger-dark: #f08080;

  --bg: var(--bg-light);
  --surface: var(--surface-light);
  --surface-2: var(--surface-2-light);
  --border: var(--border-light);
  --text: var(--text-light);
  --muted: var(--muted-light);
  --accent: var(--accent-light);
  --accent-fg: var(--accent-fg-light);
  --ok: var(--ok-light);
  --danger: var(--danger-light);

  --accent-tint: color-mix(in oklab, var(--accent) 11%, var(--surface));
  --accent-border: color-mix(in oklab, var(--accent) 34%, var(--border));
  --ok-tint: color-mix(in oklab, var(--ok) 12%, var(--surface));
  --ok-border: color-mix(in oklab, var(--ok) 32%, var(--border));
  --danger-tint: color-mix(in oklab, var(--danger) 12%, var(--surface));
  --danger-border: color-mix(in oklab, var(--danger) 32%, var(--border));
  --font-sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, "Helvetica Neue", Arial, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: var(--bg-dark);
    --surface: var(--surface-dark);
    --surface-2: var(--surface-2-dark);
    --border: var(--border-dark);
    --text: var(--text-dark);
    --muted: var(--muted-dark);
    --accent: var(--accent-dark);
    --accent-fg: var(--accent-fg-dark);
    --ok: var(--ok-dark);
    --danger: var(--danger-dark);
  }
}
@supports (color: light-dark(white, black)) {
  :root {
    --bg: light-dark(var(--bg-light), var(--bg-dark));
    --surface: light-dark(var(--surface-light), var(--surface-dark));
    --surface-2: light-dark(var(--surface-2-light), var(--surface-2-dark));
    --border: light-dark(var(--border-light), var(--border-dark));
    --text: light-dark(var(--text-light), var(--text-dark));
    --muted: light-dark(var(--muted-light), var(--muted-dark));
    --accent: light-dark(var(--accent-light), var(--accent-dark));
    --accent-fg: light-dark(var(--accent-fg-light), var(--accent-fg-dark));
    --ok: light-dark(var(--ok-light), var(--ok-dark));
    --danger: light-dark(var(--danger-light), var(--danger-dark));
  }
}
*, *::before, *::after { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  min-block-size: 100svh;
  background: var(--bg);
  color: var(--text);
  font-family: var(--font-sans);
  font-size: 16px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: max(1.25rem, env(safe-area-inset-top)) max(1rem, env(safe-area-inset-right)) max(1.5rem, env(safe-area-inset-bottom)) max(1rem, env(safe-area-inset-left));
}
.shell {
  width: 100%;
  max-width: 640px;
  display: flex;
  flex-direction: column;
  gap: 0.9rem;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 1.4rem;
  display: flex;
  flex-direction: column;
  gap: 1.05rem;
}
.hero {
  display: flex;
  gap: 1.15rem;
  align-items: flex-start;
}
.cover {
  width: 124px;
  flex: none;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  object-fit: cover;
  aspect-ratio: 2 / 3;
  display: block;
}
.head-col {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}
.badges {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  align-items: center;
}
.badge {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.18rem 0.55rem;
  border-radius: 6px;
  font-size: 0.78rem;
  font-weight: 600;
  line-height: 1.35;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
}
.badge-accent {
  background: var(--accent-tint);
  border-color: var(--accent-border);
  color: var(--accent);
}
.badge-ok {
  background: var(--ok-tint);
  border-color: var(--ok-border);
  color: var(--ok);
}
.badge-danger {
  background: var(--danger-tint);
  border-color: var(--danger-border);
  color: var(--danger);
}
.dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex: none;
}
h1 {
  margin: 0;
  font-size: clamp(1.35rem, 3vw, 1.65rem);
  font-weight: 700;
  line-height: 1.22;
  letter-spacing: -0.015em;
  overflow-wrap: anywhere;
}
.subtitle {
  margin: 0;
  color: var(--muted);
  font-size: 0.96rem;
  overflow-wrap: anywhere;
}
.pills {
  display: flex;
  flex-wrap: wrap;
  gap: 0.38rem;
}
.pill {
  display: inline-flex;
  align-items: center;
  padding: 0.16rem 0.52rem;
  border-radius: 6px;
  font-size: 0.78rem;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--muted);
}
.facts {
  margin: 0;
  padding: 0.75rem 0.9rem;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 0.65rem 1rem;
}
.fact dt {
  font-size: 0.74rem;
  font-weight: 600;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.fact dd {
  margin: 0.1rem 0 0;
  font-size: 0.92rem;
  color: var(--text);
  overflow-wrap: anywhere;
}
.description {
  margin: 0;
  font-size: 0.96rem;
  color: var(--text);
  white-space: pre-line;
  overflow-wrap: anywhere;
}
.note {
  margin: 0;
  padding: 0.8rem 0.95rem;
  border-radius: 10px;
  border: 1px solid var(--accent-border);
  border-inline-start: 3px solid var(--accent);
  background: var(--accent-tint);
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}
.note-text {
  margin: 0;
  font-size: 0.95rem;
  color: var(--text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.byline {
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--muted);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  padding-top: 0.15rem;
}
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.4rem;
  min-height: 40px;
  padding: 0.48rem 0.92rem;
  border-radius: 8px;
  font-size: 0.9rem;
  font-weight: 600;
  text-decoration: none;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  transition: background-color 120ms ease, border-color 120ms ease;
}
.btn:hover {
  background: var(--surface-2);
  border-color: var(--accent-border);
}
.btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-fg);
}
.btn-primary:hover {
  background: color-mix(in oklab, var(--accent) 88%, var(--text));
  border-color: var(--accent);
}
.btn:focus-visible,
.foot a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.foot {
  text-align: center;
  font-size: 0.82rem;
  color: var(--muted);
}
.foot a {
  color: var(--text);
  font-weight: 600;
  text-decoration: none;
  border-bottom: 1px solid var(--border);
}
.foot a:hover {
  color: var(--accent);
  border-bottom-color: var(--accent);
}
.center-card {
  text-align: center;
  align-items: center;
  padding: 2rem 1.4rem;
}
.center-card p {
  margin: 0;
  color: var(--muted);
  max-width: 38ch;
}
@media (max-width: 560px) {
  .card { padding: 1.15rem; }
  .hero { flex-direction: column; }
  .cover { width: 112px; }
  .btn { flex: 1 1 auto; min-height: 44px; }
}`;
}

function renderFooter(suiteName: string, repoUrl: string): string {
	const safeSuite = escapeHtml(suiteName || DEFAULT_SUITE);
	const safeRepo = safeExternalUrl(repoUrl) || DEFAULT_REPO;
	return `<footer class="foot">Shared with <a href="${escapeHtml(safeRepo)}" target="_blank" rel="noopener noreferrer">${safeSuite}</a></footer>`;
}

function buildOgDescription(card: ShareCardV1): string {
	const parts: Array<string> = [];
	if (card.subtitle) {
		parts.push(card.subtitle);
	}
	if (card.personal_note) {
		parts.push(card.personal_note);
	} else if (card.description) {
		parts.push(card.description);
	}
	const joined = parts.join(" — ").replaceAll(/\s+/g, " ").trim();
	if (joined.length <= 220) {
		return joined;
	}
	return `${joined.slice(0, 217).trimEnd()}...`;
}

export function renderShareCardHtml(card: ShareCardV1, canonicalUrl: string): string {
	const suiteName = card.suite_name || DEFAULT_SUITE;
	const repoUrl = safeExternalUrl(card.repo_url) || DEFAULT_REPO;
	const safeCanonical = safeExternalUrl(canonicalUrl);
	const safeImage = safeExternalUrl(card.image_url);
	const ogTitle = card.subtitle ? `${card.title} — ${card.subtitle}` : card.title;
	const ogDesc = buildOgDescription(card);
	const pageTitle = `${card.title} | ${suiteName}`;

	const ogTags: Array<string> = [
		`<meta property="og:type" content="website">`,
		`<meta property="og:site_name" content="${escapeHtml(suiteName)}">`,
		`<meta property="og:title" content="${escapeHtml(ogTitle)}">`,
		`<meta name="twitter:card" content="${safeImage ? "summary_large_image" : "summary"}">`,
		`<meta name="twitter:title" content="${escapeHtml(ogTitle)}">`,
	];
	if (ogDesc) {
		ogTags.push(
			`<meta name="description" content="${escapeHtml(ogDesc)}">`,
			`<meta property="og:description" content="${escapeHtml(ogDesc)}">`,
			`<meta name="twitter:description" content="${escapeHtml(ogDesc)}">`,
		);
	}
	if (safeCanonical) {
		ogTags.push(`<meta property="og:url" content="${escapeHtml(safeCanonical)}">`);
	}
	if (safeImage) {
		ogTags.push(
			`<meta property="og:image" content="${escapeHtml(safeImage)}">`,
			`<meta name="twitter:image" content="${escapeHtml(safeImage)}">`,
		);
	}

	const badgesHtml: Array<string> = [];
	if (card.badge) {
		badgesHtml.push(
			`<span class="badge badge-accent"><span class="dot" aria-hidden="true"></span>${escapeHtml(card.badge)}</span>`,
		);
	}
	if (card.rating) {
		const ratingClass =
			card.rating === "Great"
				? "badge badge-ok"
				: card.rating === "Bad"
					? "badge badge-danger"
					: "badge";
		badgesHtml.push(`<span class="${ratingClass}">${escapeHtml(card.rating)}</span>`);
	}

	const pillsHtml =
		card.meta_pills && card.meta_pills.length > 0
			? `<div class="pills">${card.meta_pills
					.map((p) => `<span class="pill">${escapeHtml(p)}</span>`)
					.join("")}</div>`
			: "";

	const badgesRowHtml =
		badgesHtml.length > 0 ? `<div class="badges">${badgesHtml.join("")}</div>` : "";

	const headColHtml = `<div class="head-col">
  ${badgesRowHtml}
  <h1>${escapeHtml(card.title)}</h1>
  ${card.subtitle ? `<p class="subtitle">${escapeHtml(card.subtitle)}</p>` : ""}
  ${pillsHtml}
</div>`;

	const heroHtml = safeImage
		? `<div class="hero">
  <img class="cover" src="${escapeHtml(safeImage)}" alt="${escapeHtml(card.image_alt || card.title)}" loading="eager" decoding="async" referrerpolicy="no-referrer">
  ${headColHtml}
</div>`
		: headColHtml;

	const factsHtml =
		card.facts && card.facts.length > 0
			? `<dl class="facts">${card.facts
					.map(
						(f) =>
							`<div class="fact"><dt>${escapeHtml(f.label)}</dt><dd>${escapeHtml(f.value)}</dd></div>`,
					)
					.join("")}</dl>`
			: "";

	const descHtml = card.description
		? `<p class="description">${escapeHtml(card.description)}</p>`
		: "";

	let noteOrBylineHtml = "";
	if (card.personal_note) {
		noteOrBylineHtml = `<blockquote class="note">
  <p class="note-text">${escapeHtml(card.personal_note)}</p>
  ${card.shared_by ? `<div class="byline">Shared by ${escapeHtml(card.shared_by)}</div>` : ""}
</blockquote>`;
	} else if (card.shared_by) {
		noteOrBylineHtml = `<div class="byline">Shared by ${escapeHtml(card.shared_by)}</div>`;
	}

	const extIconSvg = `<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.5 2.5h4v4"/><path d="M13.5 2.5L7 9"/><path d="M12 9.2v3.3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1H6.8"/></svg>`;
	const renderedActions: Array<string> = [];
	for (const act of card.actions || []) {
		const href = safeExternalUrl(act.url);
		if (!href) {
			continue;
		}
		const cls = act.primary ? "btn btn-primary" : "btn";
		renderedActions.push(
			`<a class="${cls}" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer"><span>${escapeHtml(act.label)}</span>${extIconSvg}</a>`,
		);
	}
	const actionsHtml =
		renderedActions.length > 0 ? `<div class="actions">${renderedActions.join("")}</div>` : "";

	return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="robots" content="noindex, nofollow, noarchive">
  <title>${escapeHtml(pageTitle)}</title>
  ${ogTags.join("\n  ")}
  <style>${baseStyles(card.accent)}</style>
</head>
<body>
  <div class="shell">
    <main class="card">
      ${heroHtml}
      ${factsHtml}
      ${descHtml}
      ${noteOrBylineHtml}
      ${actionsHtml}
    </main>
    ${renderFooter(suiteName, repoUrl)}
  </div>
</body>
</html>`;
}

export function renderShareNotFoundHtml(
	suiteName: string = DEFAULT_SUITE,
	repoUrl: string = DEFAULT_REPO,
): string {
	const safeSuite = escapeHtml(suiteName);
	return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="robots" content="noindex, nofollow, noarchive">
  <title>Link unavailable | ${safeSuite}</title>
  <style>${baseStyles({ light: "#1e663b", dark: "#6ed494", fg_light: "#ffffff", fg_dark: "#072413" })}</style>
</head>
<body>
  <div class="shell">
    <main class="card center-card">
      <h1>Link unavailable</h1>
      <p>This shared page was removed or has expired.</p>
    </main>
    ${renderFooter(suiteName, repoUrl)}
  </div>
</body>
</html>`;
}

export function renderShareHomeHtml(
	suiteName: string = DEFAULT_SUITE,
	repoUrl: string = DEFAULT_REPO,
): string {
	const safeSuite = escapeHtml(suiteName);
	return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="robots" content="noindex, nofollow, noarchive">
  <title>Shared Links | ${safeSuite}</title>
  <style>${baseStyles({ light: "#1e663b", dark: "#6ed494", fg_light: "#ffffff", fg_dark: "#072413" })}</style>
</head>
<body>
  <div class="shell">
    <main class="card center-card">
      <h1>Shared Links</h1>
      <p>Open a direct share link to view an item.</p>
    </main>
    ${renderFooter(suiteName, repoUrl)}
  </div>
</body>
</html>`;
}
