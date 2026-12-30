// Edge Public Item Share host & KV API for Mechadomo apps (public.<domain>/s/<slug>)
// Uses SHARE_KV when bound, falling back to PUSH_KV under a collision-free `share:v1:` key prefix.

import type { ShareActionItem, ShareCardV1, ShareFactItem } from "./share_html.ts";
import { renderShareCardHtml, renderShareHomeHtml, renderShareNotFoundHtml } from "./share_html.ts";

export interface ShareEnv {
	SHARE_HOST?: string;
	SHARE_KV?: KVNamespace;
	PUSH_KV?: KVNamespace;
	SHARE_API_TOKEN?: string;
}

interface RawAccentInput {
	light?: unknown;
	dark?: unknown;
	fg_light?: unknown;
	fg_dark?: unknown;
}

interface RawFactInput {
	label?: unknown;
	value?: unknown;
}

interface RawActionInput {
	label?: unknown;
	url?: unknown;
	primary?: unknown;
}

interface RawShareCardInput {
	title?: unknown;
	title_slug?: unknown;
	app_key?: unknown;
	app_name?: unknown;
	suite_name?: unknown;
	repo_url?: unknown;
	accent?: RawAccentInput;
	kind?: unknown;
	badge?: unknown;
	subtitle?: unknown;
	rating?: unknown;
	image_url?: unknown;
	image_alt?: unknown;
	meta_pills?: Array<unknown>;
	facts?: Array<RawFactInput>;
	description?: unknown;
	personal_note?: unknown;
	shared_by?: unknown;
	actions?: Array<RawActionInput>;
	created_at?: unknown;
	updated_at?: unknown;
	expires_at?: unknown;
}

const SLUG_RE = /^[a-z0-9]{8,24}$/;
const TITLE_SLUG_RE = /^[a-z0-9][a-z0-9-]{0,63}$/;
const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;
const MAX_PAYLOAD_BYTES = 32_768;
const MIN_KV_TTL_SECONDS = 60;
const MAX_KV_TTL_SECONDS = 365 * 86_400;
const SHARE_KEY_PREFIX = "share:v1:";

const PUBLIC_CSP =
	"default-src 'none'; style-src 'unsafe-inline'; img-src https: data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

function jsonResponse(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: {
			"Content-Type": "application/json; charset=utf-8",
			"Cache-Control": "no-store",
		},
	});
}

function htmlResponse(html: string, status = 200, cacheControl = "no-store"): Response {
	return new Response(html, {
		status,
		headers: {
			"Content-Type": "text/html; charset=utf-8",
			"Cache-Control": cacheControl,
			"Content-Security-Policy": PUBLIC_CSP,
			"X-Robots-Tag": "noindex, nofollow, noarchive",
			"X-Content-Type-Options": "nosniff",
			"X-Frame-Options": "DENY",
			"Referrer-Policy": "no-referrer",
		},
	});
}

function resolveKv(env: ShareEnv): KVNamespace | null {
	return env.SHARE_KV ?? env.PUSH_KV ?? null;
}

function shareKvKey(slug: string): string {
	return `${SHARE_KEY_PREFIX}${slug}`;
}

async function constantTimeEqual(a: string, b: string): Promise<boolean> {
	const enc = new TextEncoder();
	const [da, db] = await Promise.all([
		crypto.subtle.digest("SHA-256", enc.encode(a)),
		crypto.subtle.digest("SHA-256", enc.encode(b)),
	]);
	const ba = new Uint8Array(da);
	const bb = new Uint8Array(db);
	let diff = 0;
	for (let i = 0; i < ba.length; i += 1) {
		diff |= ba[i] ^ bb[i];
	}
	return diff === 0 && a.length === b.length;
}

async function authorizeShareApi(request: Request, env: ShareEnv): Promise<Response | null> {
	const expected = (env.SHARE_API_TOKEN || "").trim();
	if (!expected) {
		return jsonResponse({ error: "Public share API is not configured on this Worker." }, 503);
	}
	const auth = request.headers.get("Authorization") || "";
	if (!auth.startsWith("Bearer ")) {
		return jsonResponse({ error: "Unauthorized." }, 401);
	}
	const supplied = auth.slice("Bearer ".length).trim();
	if (!(await constantTimeEqual(supplied, expected))) {
		return jsonResponse({ error: "Unauthorized." }, 401);
	}
	return null;
}

function isSafeHttpsUrl(raw: unknown): string {
	const s = typeof raw === "string" ? raw.trim() : "";
	if (!s || s.length > 1000) {
		return "";
	}
	try {
		const u = new URL(s);
		if (u.protocol === "https:" && u.hostname) {
			return u.toString();
		}
	} catch {
		return "";
	}
	return "";
}

function cleanHex(raw: unknown, fallback: string): string {
	const s = typeof raw === "string" ? raw.trim() : "";
	return HEX_COLOR_RE.test(s) ? s : fallback;
}

function cleanLine(raw: unknown, maxLen: number): string {
	if (typeof raw !== "string") {
		return "";
	}
	return raw.trim().replaceAll(/\s+/g, " ").slice(0, maxLen);
}

function cleanShareName(raw: unknown): string {
	if (typeof raw !== "string") {
		return "";
	}
	let filtered = "";
	for (const ch of raw) {
		const code = ch.codePointAt(0) ?? 0;
		if (code < 0x20 || code === 0x7f || ch === "<" || ch === ">") {
			filtered += " ";
		} else {
			filtered += ch;
		}
	}
	return filtered.trim().replaceAll(/\s+/g, " ").slice(0, 40);
}

function normalizeKind(raw: unknown): ShareCardV1["kind"] {
	const v = typeof raw === "string" ? raw.trim().toLowerCase() : "";
	switch (v) {
		case "book":
		case "movie":
		case "place":
		case "event":
		case "item":
			return v;
		default:
			return "item";
	}
}

function isRawShareCardInput(val: unknown): val is RawShareCardInput {
	return Boolean(val && typeof val === "object" && !Array.isArray(val));
}

function validateCardPayload(
	slug: string,
	raw: unknown,
): { ok: true; card: ShareCardV1; ttlSeconds?: number } | { ok: false; error: string } {
	if (!isRawShareCardInput(raw)) {
		return { ok: false, error: "Share payload must be a JSON object." };
	}

	const title = cleanLine(raw.title, 180);
	if (!title) {
		return { ok: false, error: "Share card requires a non-empty title." };
	}
	const appKey =
		typeof raw.app_key === "string" && raw.app_key.trim()
			? raw.app_key.trim().toLowerCase().slice(0, 32)
			: "app";
	const appName = cleanLine(raw.app_name, 48) || appKey;
	const suiteName = cleanLine(raw.suite_name, 48) || "Mechadomo";
	const repoUrl = isSafeHttpsUrl(raw.repo_url) || "https://github.com/windmillionaire/mechadomo";
	const kind = normalizeKind(raw.kind);
	const badge = cleanLine(raw.badge, 48) || appName;

	const rawTitleSlug =
		typeof raw.title_slug === "string" ? raw.title_slug.trim().toLowerCase() : "";
	const titleSlug = TITLE_SLUG_RE.test(rawTitleSlug) ? rawTitleSlug : undefined;

	const rawAccent =
		raw.accent && typeof raw.accent === "object" && !Array.isArray(raw.accent)
			? raw.accent
			: undefined;
	const accent = {
		light: cleanHex(rawAccent?.light, "#1e663b"),
		dark: cleanHex(rawAccent?.dark, "#6ed494"),
		fg_light: cleanHex(rawAccent?.fg_light, "#ffffff"),
		fg_dark: cleanHex(rawAccent?.fg_dark, "#072413"),
	};

	const subtitle = cleanLine(raw.subtitle, 200);
	const rating = cleanLine(raw.rating, 24);
	const imageUrl = isSafeHttpsUrl(raw.image_url);
	const imageAlt = imageUrl ? cleanLine(raw.image_alt, 140) || title : "";

	const metaPills: Array<string> = [];
	if (Array.isArray(raw.meta_pills)) {
		for (const item of raw.meta_pills) {
			const clean = cleanLine(item, 48);
			if (clean) {
				metaPills.push(clean);
			}
			if (metaPills.length >= 8) {
				break;
			}
		}
	}

	const facts: Array<ShareFactItem> = [];
	if (Array.isArray(raw.facts)) {
		for (const item of raw.facts) {
			if (!item || typeof item !== "object" || Array.isArray(item)) {
				continue;
			}
			const label = cleanLine(item.label, 40);
			const value = cleanLine(item.value, 180);
			if (label && value) {
				facts.push({ label, value });
			}
			if (facts.length >= 8) {
				break;
			}
		}
	}

	const actions: Array<ShareActionItem> = [];
	if (Array.isArray(raw.actions)) {
		for (const item of raw.actions) {
			if (!item || typeof item !== "object" || Array.isArray(item)) {
				continue;
			}
			const label = cleanLine(item.label, 48);
			const safeUrl = isSafeHttpsUrl(item.url);
			if (label && safeUrl) {
				actions.push({
					label,
					url: safeUrl,
					...(item.primary ? { primary: true } : null),
				});
			}
			if (actions.length >= 4) {
				break;
			}
		}
	}

	const description =
		typeof raw.description === "string" ? raw.description.trim().slice(0, 1200) : "";
	const personalNote =
		typeof raw.personal_note === "string" ? raw.personal_note.trim().slice(0, 600) : "";
	const sharedBy = cleanShareName(raw.shared_by);

	const nowIso = new Date().toISOString();
	const createdAt =
		typeof raw.created_at === "string" && raw.created_at.trim() ? raw.created_at.trim() : nowIso;
	const updatedAt =
		typeof raw.updated_at === "string" && raw.updated_at.trim() ? raw.updated_at.trim() : nowIso;

	let expiresAt: string | undefined;
	let ttlSeconds: number | undefined;
	if (typeof raw.expires_at === "string" && raw.expires_at.trim()) {
		const parsedMs = Date.parse(raw.expires_at.trim());
		if (!Number.isFinite(parsedMs)) {
			return { ok: false, error: "Invalid expires_at timestamp." };
		}
		const diffSec = Math.floor((parsedMs - Date.now()) / 1000);
		if (diffSec < MIN_KV_TTL_SECONDS) {
			return { ok: false, error: "expires_at must be at least 60 seconds in the future." };
		}
		ttlSeconds = Math.min(diffSec, MAX_KV_TTL_SECONDS);
		expiresAt = new Date(parsedMs).toISOString();
	}

	const card: ShareCardV1 = {
		schema_version: 1,
		slug,
		...(titleSlug ? { title_slug: titleSlug } : null),
		app_key: appKey,
		app_name: appName,
		suite_name: suiteName,
		repo_url: repoUrl,
		accent,
		kind,
		badge,
		title,
		...(subtitle ? { subtitle } : null),
		...(rating ? { rating } : null),
		...(imageUrl ? { image_url: imageUrl, image_alt: imageAlt } : null),
		...(metaPills.length > 0 ? { meta_pills: metaPills } : null),
		...(facts.length > 0 ? { facts } : null),
		...(description ? { description } : null),
		...(personalNote ? { personal_note: personalNote } : null),
		...(sharedBy ? { shared_by: sharedBy } : null),
		...(actions.length > 0 ? { actions } : null),
		created_at: createdAt,
		updated_at: updatedAt,
		...(expiresAt ? { expires_at: expiresAt } : null),
	};
	return { ok: true, card, ...(ttlSeconds ? { ttlSeconds } : null) };
}

function extractSlugFromPublicSegment(segment: string): string | null {
	const cleaned = segment.trim().toLowerCase();
	if (!cleaned || cleaned.includes(".")) {
		return null;
	}
	const token = cleaned.includes("-") ? cleaned.slice(0, cleaned.indexOf("-")) : cleaned;
	return SLUG_RE.test(token) ? token : null;
}

export async function handleShareApiRequest(request: Request, env: ShareEnv): Promise<Response> {
	const authErr = await authorizeShareApi(request, env);
	if (authErr) {
		return authErr;
	}

	const kv = resolveKv(env);
	if (!kv) {
		return jsonResponse({ error: "No KV namespace bound for public shares." }, 503);
	}

	const url = new URL(request.url);
	const suffix = url.pathname.slice("/_toolbox/shares/".length).replaceAll(/^\/+|\/+$/g, "");
	if (!suffix || suffix.includes("/")) {
		return jsonResponse({ error: "Expected /_toolbox/shares/<slug>." }, 400);
	}
	const slug = suffix.toLowerCase();
	if (!SLUG_RE.test(slug)) {
		return jsonResponse({ error: "Invalid share slug." }, 400);
	}

	if (request.method === "GET") {
		const stored = await kv.get<ShareCardV1>(shareKvKey(slug), "json");
		if (!stored) {
			return jsonResponse({ ok: true, slug, exists: false }, 200);
		}
		return jsonResponse({
			ok: true,
			slug,
			exists: true,
			updated_at: stored.updated_at,
			expires_at: stored.expires_at || "",
		});
	}

	if (request.method === "DELETE") {
		await kv.delete(shareKvKey(slug));
		return jsonResponse({ ok: true, slug, deleted: true });
	}

	if (request.method === "PUT") {
		const rawText = await request.text();
		if (new TextEncoder().encode(rawText).byteLength > MAX_PAYLOAD_BYTES) {
			return jsonResponse({ error: "Share payload exceeds maximum size (32 KB)." }, 413);
		}
		let parsed: unknown;
		try {
			parsed = JSON.parse(rawText);
		} catch {
			return jsonResponse({ error: "Invalid JSON payload." }, 400);
		}

		const validated = validateCardPayload(slug, parsed);
		if (!validated.ok) {
			return jsonResponse({ error: validated.error }, 400);
		}

		const putOpts = validated.ttlSeconds ? { expirationTtl: validated.ttlSeconds } : undefined;
		await kv.put(shareKvKey(slug), JSON.stringify(validated.card), putOpts);

		const shareHost = (env.SHARE_HOST || url.hostname).trim().toLowerCase();
		const pathSuffix = validated.card.title_slug ? `${slug}-${validated.card.title_slug}` : slug;
		const publicUrl = `https://${shareHost}/s/${pathSuffix}`;
		return jsonResponse({
			ok: true,
			slug,
			public_url: publicUrl,
		});
	}

	return jsonResponse({ error: "Method not allowed." }, 405);
}

export async function handlePublicShareRequest(request: Request, env: ShareEnv): Promise<Response> {
	const url = new URL(request.url);
	if (url.pathname.startsWith("/_toolbox/shares/")) {
		return handleShareApiRequest(request, env);
	}

	if (request.method !== "GET" && request.method !== "HEAD") {
		return new Response("Method Not Allowed", {
			status: 405,
			headers: { Allow: "GET, HEAD", "X-Robots-Tag": "noindex, nofollow" },
		});
	}

	const kv = resolveKv(env);
	if (url.pathname === "/healthz") {
		return jsonResponse({
			ok: true,
			service: "mechadomo-shares",
			kv_bound: Boolean(kv),
		});
	}

	if (url.pathname === "/robots.txt") {
		return new Response("User-agent: *\nDisallow: /\n", {
			status: 200,
			headers: {
				"Content-Type": "text/plain; charset=utf-8",
				"Cache-Control": "public, max-age=86400",
			},
		});
	}

	if (url.pathname === "/" || url.pathname === "") {
		return htmlResponse(renderShareHomeHtml(), 200, "public, max-age=300");
	}

	if (!url.pathname.startsWith("/s/")) {
		return htmlResponse(renderShareNotFoundHtml(), 404, "no-store");
	}

	if (!kv) {
		return htmlResponse(renderShareNotFoundHtml(), 503, "no-store");
	}

	const rawPath = url.pathname.slice("/s/".length).replaceAll(/\/+$/g, "");
	if (!rawPath || rawPath.includes("/")) {
		return htmlResponse(renderShareNotFoundHtml(), 404, "no-store");
	}

	const slug = extractSlugFromPublicSegment(rawPath);
	if (!slug) {
		return htmlResponse(renderShareNotFoundHtml(), 404, "no-store");
	}

	const card = await kv.get<ShareCardV1>(shareKvKey(slug), "json");
	if (!card || card.schema_version !== 1) {
		return htmlResponse(renderShareNotFoundHtml(), 404, "no-store");
	}

	if (card.expires_at) {
		const expMs = Date.parse(card.expires_at);
		if (Number.isFinite(expMs) && expMs <= Date.now()) {
			return htmlResponse(renderShareNotFoundHtml(card.suite_name, card.repo_url), 404, "no-store");
		}
	}

	const shareHost = (env.SHARE_HOST || url.hostname).trim().toLowerCase();
	const canonicalSuffix = card.title_slug ? `${slug}-${card.title_slug}` : slug;
	const canonicalUrl = `https://${shareHost}/s/${canonicalSuffix}`;
	const html = renderShareCardHtml(card, canonicalUrl);
	return htmlResponse(html, 200, "public, max-age=60, stale-while-revalidate=300");
}
