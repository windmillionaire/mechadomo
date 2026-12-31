// Multi-app Web Push subscription registry & cron scheduler for Personal Toolbox apps
// Works seamlessly across health, habits, and any future Toolbox app even while the VM sleeps.

import type { WebPushSendResult } from "./webpush.ts";
import { base64UrlDecode, sendWebPush } from "./webpush.ts";

export interface PushEnv {
	PUSH_KV?: KVNamespace;
	PUSH_API_TOKEN?: string;
	VAPID_PUBLIC_KEY?: string;
	VAPID_PRIVATE_KEY?: string;
	VAPID_SUBJECT?: string;
	PUSH_ALLOWED_HOSTS?: string;
}

export interface PushReminderRule {
	id: string;
	enabled: boolean;
	time: string; // "HH:MM" in 24-hour local time
	title: string;
	body: string;
	url: string;
	tag?: string;
	icon?: string;
	badge?: string;
	skip_if_done?: boolean;
	done_slot?: string;
	days_of_week?: Array<number>; // optional 0=Sun..6=Sat
}

export interface StoredPushSubscription {
	sub_id: string;
	app_key: string;
	user_key: string;
	origin: string;
	endpoint: string;
	p256dh: string;
	auth: string;
	device_label: string;
	timezone: string;
	enabled: boolean;
	reminders: Array<PushReminderRule>;
	quiet_hours_start?: string;
	quiet_hours_end?: string;
	updated_at: string;
}

interface RawReminderInput {
	id?: string;
	enabled?: boolean;
	time?: string;
	title?: string;
	body?: string;
	url?: string;
	tag?: string;
	icon?: string;
	badge?: string;
	skip_if_done?: boolean;
	done_slot?: string;
	days_of_week?: Array<number>;
}

interface UpsertSubscriptionBody {
	app_key?: string;
	user_key?: string;
	origin?: string;
	endpoint?: string;
	p256dh?: string;
	auth?: string;
	device_label?: string;
	timezone?: string;
	enabled?: boolean;
	reminders?: Array<RawReminderInput>;
	quiet_hours_start?: string;
	quiet_hours_end?: string;
}

interface MarkDoneBody {
	app_key?: string;
	user_key?: string;
	slot?: string;
	local_date?: string;
}

interface DailySummaryBody {
	app_key?: string;
	user_key?: string;
	slot?: string;
	local_date?: string;
	title?: string;
	body?: string;
}

interface StoredDailySummary {
	title?: string;
	body: string;
	updated_at?: string;
}

interface TestPushBody {
	app_key?: string;
	user_key?: string;
	sub_id?: string;
	title?: string;
	body?: string;
	url?: string;
	tag?: string;
	icon?: string;
	badge?: string;
}

interface VapidConfig {
	publicKey: string;
	privateKey: string;
	subject: string;
}

const APP_KEY_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
const SUB_ID_RE = /^[a-zA-Z0-9_-]{8,96}$/;
const USER_KEY_RE = /^[a-zA-Z0-9_-]{4,96}$/;
const SLOT_RE = /^[a-z0-9_-]{1,40}$/;
const TIME_RE = /^([01]\d|2[0-3]):([0-5]\d)$/;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const EPHEMERAL_TTL_SECONDS = 48 * 3600;
const DUE_WINDOW_MINUTES = 30;
const MAX_DST_WINDOW_MINUTES = 180;

const DEFAULT_ALLOWED_PUSH_EXACT_HOSTS = new Set([
	"fcm.googleapis.com",
	"android.googleapis.com",
	"web.push.apple.com",
	"updates.push.services.mozilla.com",
]);
const DEFAULT_ALLOWED_PUSH_SUFFIXES = [
	".push.apple.com",
	".push.services.mozilla.com",
	".notify.windows.com",
];

function matchesAllowedHostPattern(hostname: string, pattern: string): boolean {
	const clean = pattern.trim().toLowerCase();
	if (!clean) {
		return false;
	}
	if (clean.startsWith("*.")) {
		const suffix = clean.slice(1);
		return (
			suffix.length > 2 &&
			!suffix.startsWith("..") &&
			hostname.endsWith(suffix) &&
			hostname.length > suffix.length
		);
	}
	return hostname === clean;
}

export function isAllowedPushEndpoint(endpoint: string, extraAllowedHosts?: string): boolean {
	if (!endpoint || endpoint.length > 2048) {
		return false;
	}
	let parsed: URL;
	try {
		parsed = new URL(endpoint);
	} catch {
		return false;
	}
	if (parsed.protocol !== "https:") {
		return false;
	}
	if (parsed.username || parsed.password || parsed.port) {
		return false;
	}
	const hostname = parsed.hostname.toLowerCase();
	if (!hostname || hostname.endsWith(".")) {
		return false;
	}
	if (DEFAULT_ALLOWED_PUSH_EXACT_HOSTS.has(hostname)) {
		return true;
	}
	for (const suffix of DEFAULT_ALLOWED_PUSH_SUFFIXES) {
		if (hostname.endsWith(suffix) && hostname.length > suffix.length) {
			return true;
		}
	}
	if (extraAllowedHosts) {
		for (const rawPattern of extraAllowedHosts.split(",")) {
			if (matchesAllowedHostPattern(hostname, rawPattern)) {
				return true;
			}
		}
	}
	return false;
}

function validatePushKeys(p256dh: string, auth: string): string | null {
	if (!p256dh || !auth) {
		return "Missing p256dh or auth encryption keys.";
	}
	try {
		const pub = base64UrlDecode(p256dh);
		if (pub.length !== 65 || pub[0] !== 0x04) {
			return "Invalid p256dh key (expected 65-byte uncompressed P-256 point).";
		}
	} catch {
		return "Invalid p256dh key encoding.";
	}
	try {
		const authBytes = base64UrlDecode(auth);
		if (authBytes.length !== 16) {
			return "Invalid auth secret (expected 16 bytes).";
		}
	} catch {
		return "Invalid auth secret encoding.";
	}
	return null;
}

function resolveScopedAppKey(
	suppliedRaw: unknown,
	appKeyFromHost: string | null,
): { appKey: string; error?: undefined } | { appKey?: undefined; error: Response } {
	const hostKey = appKeyFromHost ? appKeyFromHost.trim().toLowerCase() : "";
	const supplied = typeof suppliedRaw === "string" ? suppliedRaw.trim().toLowerCase() : "";
	if (hostKey && supplied && supplied !== hostKey) {
		return { error: jsonResponse({ error: "app_key does not match request host." }, 403) };
	}
	const appKey = hostKey || supplied;
	if (!APP_KEY_RE.test(appKey)) {
		return { error: jsonResponse({ error: "Valid app_key is required." }, 400) };
	}
	return { appKey };
}

const WEEKDAY_MAP: Record<string, number> = {
	Sun: 0,
	Mon: 1,
	Tue: 2,
	Wed: 3,
	Thu: 4,
	Fri: 5,
	Sat: 6,
};

function jsonResponse(payload: unknown, status = 200): Response {
	return new Response(JSON.stringify(payload), {
		status,
		headers: {
			"Content-Type": "application/json; charset=utf-8",
			"Cache-Control": "no-store",
		},
	});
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

async function authorizePushRequest(request: Request, env: PushEnv): Promise<Response | null> {
	const expected = (env.PUSH_API_TOKEN || "").trim();
	if (!expected) {
		return jsonResponse({ error: "Push API is not configured on this Worker." }, 503);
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

function validateTimeZone(raw: string): string {
	const tz = (raw || "").trim();
	if (!tz) {
		return "UTC";
	}
	try {
		new Intl.DateTimeFormat("en-US", { timeZone: tz }).format(new Date());
		return tz;
	} catch {
		return "UTC";
	}
}

export interface LocalClockInfo {
	localDate: string; // YYYY-MM-DD
	prevLocalDate: string; // YYYY-MM-DD
	minutesOfDay: number; // 0..1439
	weekday: number; // 0=Sun..6=Sat
	prevWeekday: number; // 0=Sun..6=Sat
	dueWindowMinutes?: number; // normally 30; expanded across spring-forward DST gaps
}

function extractWallParts(
	d: Date,
	fmt: Intl.DateTimeFormat,
): { year: number; month: number; day: number; minutesOfDay: number; weekday: number } {
	const parts = Object.fromEntries(fmt.formatToParts(d).map((p) => [p.type, p.value]));
	const year = Number(parts.year);
	const month = Number(parts.month);
	const day = Number(parts.day);
	const hour = Number(parts.hour) % 24;
	const minute = Number(parts.minute);
	const weekday = WEEKDAY_MAP[parts.weekday || "Sun"] ?? 0;
	return { year, month, day, minutesOfDay: hour * 60 + minute, weekday };
}

export function getLocalClock(now: Date, timeZone: string): LocalClockInfo {
	const safeTz = validateTimeZone(timeZone);
	const fmt = new Intl.DateTimeFormat("en-US", {
		timeZone: safeTz,
		year: "numeric",
		month: "2-digit",
		day: "2-digit",
		hour: "2-digit",
		minute: "2-digit",
		weekday: "short",
		hourCycle: "h23",
	});
	const cur = extractWallParts(now, fmt);
	const localDate = `${String(cur.year).padStart(4, "0")}-${String(cur.month).padStart(2, "0")}-${String(cur.day).padStart(2, "0")}`;

	const prevUtc = new Date(Date.UTC(cur.year, cur.month - 1, cur.day - 1));
	const prevLocalDate = `${prevUtc.getUTCFullYear()}-${String(prevUtc.getUTCMonth() + 1).padStart(2, "0")}-${String(prevUtc.getUTCDate()).padStart(2, "0")}`;
	const prevWeekday = (cur.weekday + 6) % 7;

	// Detect spring-forward DST jumps inside the last DUE_WINDOW_MINUTES of real time
	// so reminders scheduled in a skipped local hour (e.g. 02:15 when 02:00->03:00) still fire cleanly.
	const windowStart = new Date(now.getTime() - DUE_WINDOW_MINUTES * 60_000);
	const start = extractWallParts(windowStart, fmt);
	const dayDiff = Math.round(
		(Date.UTC(cur.year, cur.month - 1, cur.day) -
			Date.UTC(start.year, start.month - 1, start.day)) /
			86_400_000,
	);
	const wallElapsed = dayDiff * 1440 + (cur.minutesOfDay - start.minutesOfDay);
	const dueWindowMinutes =
		wallElapsed > DUE_WINDOW_MINUTES && wallElapsed <= MAX_DST_WINDOW_MINUTES
			? wallElapsed
			: DUE_WINDOW_MINUTES;

	return {
		localDate,
		prevLocalDate,
		minutesOfDay: cur.minutesOfDay,
		weekday: cur.weekday,
		prevWeekday,
		dueWindowMinutes,
	};
}

/**
 * Evaluates whether a reminder rule is currently inside its firing window.
 * Returns the effective local date (YYYY-MM-DD) for deduplication / mark-done checks, or null.
 */
export function matchReminderDueDate(rule: PushReminderRule, clock: LocalClockInfo): string | null {
	if (!rule.enabled) {
		return null;
	}
	const m = TIME_RE.exec((rule.time || "").trim());
	if (!m) {
		return null;
	}
	const targetMin = Number(m[1]) * 60 + Number(m[2]);
	const windowMinutes = Math.max(DUE_WINDOW_MINUTES, clock.dueWindowMinutes ?? DUE_WINDOW_MINUTES);

	// Normal same-day window: [targetMin, targetMin + windowMinutes)
	const sameDayElapsed = clock.minutesOfDay - targetMin;
	if (sameDayElapsed >= 0 && sameDayElapsed < windowMinutes) {
		if (
			Array.isArray(rule.days_of_week) &&
			rule.days_of_week.length > 0 &&
			!rule.days_of_week.includes(clock.weekday)
		) {
			return null;
		}
		return clock.localDate;
	}

	// Midnight wraparound window (e.g., scheduled for 23:50, cron ticks at 00:00)
	const wrapElapsed = clock.minutesOfDay + 1440 - targetMin;
	if (wrapElapsed >= 0 && wrapElapsed < windowMinutes) {
		if (
			Array.isArray(rule.days_of_week) &&
			rule.days_of_week.length > 0 &&
			!rule.days_of_week.includes(clock.prevWeekday)
		) {
			return null;
		}
		return clock.prevLocalDate;
	}

	return null;
}

function parseMinutesOfDay(raw: unknown): number | null {
	if (typeof raw !== "string") {
		return null;
	}
	const m = TIME_RE.exec(raw.trim());
	if (!m) {
		return null;
	}
	return Number(m[1]) * 60 + Number(m[2]);
}

function sanitizeQuietTime(raw: unknown): string | undefined {
	if (typeof raw !== "string") {
		return undefined;
	}
	const val = raw.trim();
	return val && TIME_RE.test(val) ? val : undefined;
}

/**
 * Returns true if `minutesOfDay` (0..1439) falls within `[quiet_start, quiet_end)`.
 * Handles daytime ranges (e.g. 09:00 -> 17:00) and overnight wrap ranges (e.g. 22:00 -> 07:00).
 * Missing, malformed, or identical start/end values disable quiet hours.
 */
export function isInQuietHours(
	minutesOfDay: number,
	quietHoursStart?: string,
	quietHoursEnd?: string,
): boolean {
	const start = parseMinutesOfDay(quietHoursStart);
	const end = parseMinutesOfDay(quietHoursEnd);
	if (start === null || end === null || start === end) {
		return false;
	}
	if (start < end) {
		return minutesOfDay >= start && minutesOfDay < end;
	}
	return minutesOfDay >= start || minutesOfDay < end;
}

export function sanitizeSafePathOrUrl(raw: unknown): string | undefined {
	if (typeof raw !== "string") {
		return undefined;
	}
	const val = raw.trim().slice(0, 260);
	if (!val) {
		return undefined;
	}
	if (val.startsWith("/")) {
		if (val.startsWith("//") || val.startsWith("/\\")) {
			return undefined;
		}
		return val;
	}
	if (val.startsWith("https://")) {
		try {
			const parsed = new URL(val);
			if (parsed.protocol === "https:" && parsed.hostname) {
				return val;
			}
		} catch {
			return undefined;
		}
	}
	return undefined;
}

function sanitizeReminders(raw: Array<RawReminderInput> | undefined): Array<PushReminderRule> {
	if (!Array.isArray(raw)) {
		return [];
	}
	const out: Array<PushReminderRule> = [];
	for (const r of raw.slice(0, 8)) {
		if (!r || typeof r !== "object") {
			continue;
		}
		const id = String(r.id || "")
			.trim()
			.toLowerCase();
		const time = String(r.time || "").trim();
		if (!SLOT_RE.test(id) || !TIME_RE.test(time)) {
			continue;
		}
		const title = String(r.title || "Reminder")
			.trim()
			.slice(0, 120);
		const body = String(r.body || "")
			.trim()
			.slice(0, 260);
		const url = sanitizeSafePathOrUrl(r.url) ?? "/";
		const icon = sanitizeSafePathOrUrl(r.icon);
		const badge = sanitizeSafePathOrUrl(r.badge);
		const doneSlot = String(r.done_slot || id)
			.trim()
			.toLowerCase();
		const days = Array.isArray(r.days_of_week)
			? r.days_of_week.map(Number).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6)
			: undefined;
		out.push({
			id,
			enabled: Boolean(r.enabled),
			time,
			title: title || "Reminder",
			body,
			url,
			tag: typeof r.tag === "string" && r.tag.trim() ? r.tag.trim().slice(0, 64) : undefined,
			...(icon ? { icon } : null),
			...(badge ? { badge } : null),
			skip_if_done: r.skip_if_done !== false,
			done_slot: SLOT_RE.test(doneSlot) ? doneSlot : id,
			...(days && days.length ? { days_of_week: days } : null),
		});
	}
	return out;
}

function validateStoredSubscription(
	parsed: StoredPushSubscription | null,
): StoredPushSubscription | null {
	if (!parsed || typeof parsed !== "object") {
		return null;
	}
	if (
		typeof parsed.sub_id !== "string" ||
		typeof parsed.app_key !== "string" ||
		typeof parsed.user_key !== "string" ||
		typeof parsed.endpoint !== "string" ||
		typeof parsed.p256dh !== "string" ||
		typeof parsed.auth !== "string" ||
		!parsed.sub_id ||
		!parsed.app_key ||
		!parsed.user_key ||
		!parsed.endpoint ||
		!parsed.p256dh ||
		!parsed.auth
	) {
		return null;
	}
	const quietHoursStart = sanitizeQuietTime(parsed.quiet_hours_start);
	const quietHoursEnd = sanitizeQuietTime(parsed.quiet_hours_end);
	return {
		sub_id: parsed.sub_id,
		app_key: parsed.app_key,
		user_key: parsed.user_key,
		origin: typeof parsed.origin === "string" ? parsed.origin : "",
		endpoint: parsed.endpoint,
		p256dh: parsed.p256dh,
		auth: parsed.auth,
		device_label: typeof parsed.device_label === "string" ? parsed.device_label : "",
		timezone: validateTimeZone(typeof parsed.timezone === "string" ? parsed.timezone : "UTC"),
		enabled: parsed.enabled !== false,
		reminders: sanitizeReminders(parsed.reminders),
		...(quietHoursStart ? { quiet_hours_start: quietHoursStart } : null),
		...(quietHoursEnd ? { quiet_hours_end: quietHoursEnd } : null),
		updated_at: typeof parsed.updated_at === "string" ? parsed.updated_at : "",
	};
}

function subKvKey(appKey: string, subId: string): string {
	return `sub:${appKey}:${subId}`;
}

function doneKvKey(appKey: string, userKey: string, slot: string, localDate: string): string {
	return `done:${appKey}:${userKey}:${slot}:${localDate}`;
}

function sentKvKey(subId: string, ruleId: string, localDate: string): string {
	return `sent:${subId}:${ruleId}:${localDate}`;
}

function summaryKvKey(appKey: string, userKey: string, slot: string, localDate: string): string {
	return `summary:${appKey}:${userKey}:${slot}:${localDate}`;
}

function getVapidConfig(env: PushEnv): VapidConfig | null {
	const publicKey = (env.VAPID_PUBLIC_KEY || "").trim();
	const privateKey = (env.VAPID_PRIVATE_KEY || "").trim();
	const subject = (env.VAPID_SUBJECT || "").trim();
	if (!publicKey || !privateKey || !subject) {
		return null;
	}
	return { publicKey, privateKey, subject };
}

async function listAllSubscriptions(
	kv: KVNamespace,
	prefix = "sub:",
): Promise<Array<{ key: string; sub: StoredPushSubscription }>> {
	const results: Array<{ key: string; sub: StoredPushSubscription }> = [];
	let cursor: string | undefined;
	for (let page = 0; page < 25; page += 1) {
		const listed = await kv.list({ prefix, cursor, limit: 1000 });
		for (const k of listed.keys) {
			const parsed = validateStoredSubscription(
				await kv.get<StoredPushSubscription>(k.name, "json"),
			);
			if (parsed) {
				results.push({ key: k.name, sub: parsed });
			}
		}
		if (listed.list_complete) {
			break;
		}
		cursor = listed.cursor;
	}
	return results;
}

export async function handlePushRequest(
	request: Request,
	env: PushEnv,
	appKeyFromHost: string | null,
): Promise<Response> {
	const authErr = await authorizePushRequest(request, env);
	if (authErr) {
		return authErr;
	}

	const url = new URL(request.url);
	const subPath = url.pathname.replace(/^\/_toolbox\/push\/?/, "");
	const vapid = getVapidConfig(env);

	if (request.method === "GET" && subPath === "status") {
		return jsonResponse({
			ok: true,
			configured: Boolean(env.PUSH_KV && vapid),
			has_kv: Boolean(env.PUSH_KV),
			has_vapid: Boolean(vapid),
			vapid_public_key: vapid ? vapid.publicKey : "",
		});
	}

	if (!env.PUSH_KV) {
		return jsonResponse({ error: "PUSH_KV namespace binding is missing on Worker." }, 503);
	}

	// GET /_toolbox/push/subscriptions?app_key=...&user_key=...
	if (request.method === "GET" && subPath === "subscriptions") {
		const scoped = resolveScopedAppKey(url.searchParams.get("app_key"), appKeyFromHost);
		if (scoped.error) {
			return scoped.error;
		}
		const appKey = scoped.appKey;
		const userKey = (url.searchParams.get("user_key") || "").trim();
		if (!USER_KEY_RE.test(userKey)) {
			return jsonResponse({ error: "Valid app_key and user_key are required." }, 400);
		}
		const all = await listAllSubscriptions(env.PUSH_KV, `sub:${appKey}:`);
		const subIds = all.filter((e) => e.sub.user_key === userKey).map((e) => e.sub.sub_id);
		return jsonResponse({ ok: true, sub_ids: subIds, count: subIds.length });
	}

	// PUT/DELETE /_toolbox/push/subscriptions/:subId
	const subMatch = /^subscriptions\/([a-zA-Z0-9_-]{8,96})$/.exec(subPath);
	if (subMatch) {
		const subId = subMatch[1];
		if (!SUB_ID_RE.test(subId)) {
			return jsonResponse({ error: "Invalid subscription ID." }, 400);
		}

		if (request.method === "DELETE") {
			const scoped = resolveScopedAppKey(url.searchParams.get("app_key"), appKeyFromHost);
			if (scoped.error) {
				return scoped.error;
			}
			const appKey = scoped.appKey;
			const userKey = (url.searchParams.get("user_key") || "").trim();
			const key = subKvKey(appKey, subId);
			if (userKey) {
				const stored = validateStoredSubscription(
					await env.PUSH_KV.get<StoredPushSubscription>(key, "json"),
				);
				if (stored && stored.user_key !== userKey) {
					return jsonResponse({ error: "Subscription does not belong to user_key." }, 403);
				}
			}
			await env.PUSH_KV.delete(key);
			return jsonResponse({ ok: true, deleted: true, sub_id: subId });
		}

		if (request.method === "PUT") {
			let body: UpsertSubscriptionBody;
			try {
				body = await request.json<UpsertSubscriptionBody>();
			} catch {
				return jsonResponse({ error: "Invalid JSON body." }, 400);
			}
			const scoped = resolveScopedAppKey(body.app_key, appKeyFromHost);
			if (scoped.error) {
				return scoped.error;
			}
			const appKey = scoped.appKey;
			const userKey = String(body.user_key || "").trim();
			const endpoint = String(body.endpoint || "").trim();
			const p256dh = String(body.p256dh || "").trim();
			const auth = String(body.auth || "").trim();

			if (!USER_KEY_RE.test(userKey)) {
				return jsonResponse({ error: "Invalid user_key." }, 400);
			}
			if (!isAllowedPushEndpoint(endpoint, env.PUSH_ALLOWED_HOSTS)) {
				return jsonResponse({ error: "Invalid or disallowed push endpoint URL." }, 400);
			}
			const keyErr = validatePushKeys(p256dh, auth);
			if (keyErr) {
				return jsonResponse({ error: keyErr }, 400);
			}

			const quietHoursStart = sanitizeQuietTime(body.quiet_hours_start);
			const quietHoursEnd = sanitizeQuietTime(body.quiet_hours_end);

			const record: StoredPushSubscription = {
				sub_id: subId,
				app_key: appKey,
				user_key: userKey,
				origin: String(body.origin || url.origin)
					.trim()
					.slice(0, 200),
				endpoint,
				p256dh,
				auth,
				device_label: String(body.device_label || "")
					.trim()
					.slice(0, 80),
				timezone: validateTimeZone(String(body.timezone || "UTC")),
				enabled: body.enabled !== false,
				reminders: sanitizeReminders(body.reminders),
				...(quietHoursStart ? { quiet_hours_start: quietHoursStart } : null),
				...(quietHoursEnd ? { quiet_hours_end: quietHoursEnd } : null),
				updated_at: new Date().toISOString(),
			};

			await env.PUSH_KV.put(subKvKey(appKey, subId), JSON.stringify(record));
			return jsonResponse({ ok: true, sub_id: subId, app_key: appKey });
		}

		return jsonResponse({ error: "Method not allowed." }, 405);
	}

	// POST /_toolbox/push/mark-done
	if (request.method === "POST" && subPath === "mark-done") {
		let body: MarkDoneBody;
		try {
			body = await request.json<MarkDoneBody>();
		} catch {
			return jsonResponse({ error: "Invalid JSON body." }, 400);
		}
		const scoped = resolveScopedAppKey(body.app_key, appKeyFromHost);
		if (scoped.error) {
			return scoped.error;
		}
		const appKey = scoped.appKey;
		const userKey = String(body.user_key || "").trim();
		const slot = String(body.slot || "")
			.trim()
			.toLowerCase();
		const localDate = String(body.local_date || "").trim();
		if (!USER_KEY_RE.test(userKey) || !SLOT_RE.test(slot) || !ISO_DATE_RE.test(localDate)) {
			return jsonResponse({ error: "Invalid mark-done payload." }, 400);
		}
		await env.PUSH_KV.put(doneKvKey(appKey, userKey, slot, localDate), "1", {
			expirationTtl: EPHEMERAL_TTL_SECONDS,
		});
		return jsonResponse({ ok: true, marked: true });
	}

	// POST /_toolbox/push/daily-summary
	if (request.method === "POST" && subPath === "daily-summary") {
		let body: DailySummaryBody;
		try {
			body = await request.json<DailySummaryBody>();
		} catch {
			return jsonResponse({ error: "Invalid JSON body." }, 400);
		}
		const scoped = resolveScopedAppKey(body.app_key, appKeyFromHost);
		if (scoped.error) {
			return scoped.error;
		}
		const appKey = scoped.appKey;
		const userKey = String(body.user_key || "").trim();
		const slot = String(body.slot || "")
			.trim()
			.toLowerCase();
		const localDate = String(body.local_date || "").trim();
		const msgBody = String(body.body || "")
			.trim()
			.slice(0, 260);
		const title = String(body.title || "")
			.trim()
			.slice(0, 120);
		if (
			!USER_KEY_RE.test(userKey) ||
			!SLOT_RE.test(slot) ||
			!ISO_DATE_RE.test(localDate) ||
			!msgBody
		) {
			return jsonResponse({ error: "Invalid daily-summary payload." }, 400);
		}
		const record: StoredDailySummary = {
			...(title ? { title } : null),
			body: msgBody,
			updated_at: new Date().toISOString(),
		};
		await env.PUSH_KV.put(summaryKvKey(appKey, userKey, slot, localDate), JSON.stringify(record), {
			expirationTtl: EPHEMERAL_TTL_SECONDS,
		});
		return jsonResponse({ ok: true, saved: true });
	}

	// POST /_toolbox/push/test
	if (request.method === "POST" && subPath === "test") {
		if (!vapid) {
			return jsonResponse({ error: "VAPID keys are not configured on this Worker." }, 503);
		}
		let body: TestPushBody;
		try {
			body = await request.json<TestPushBody>();
		} catch {
			return jsonResponse({ error: "Invalid JSON body." }, 400);
		}
		const scoped = resolveScopedAppKey(body.app_key, appKeyFromHost);
		if (scoped.error) {
			return scoped.error;
		}
		const appKey = scoped.appKey;
		const userKey = String(body.user_key || "").trim();
		const subId = String(body.sub_id || "").trim();
		const title = String(body.title || "Test Notification")
			.trim()
			.slice(0, 120);
		const msgBody = String(body.body || "Push notifications are working!")
			.trim()
			.slice(0, 260);
		const targetUrl = sanitizeSafePathOrUrl(body.url) ?? "/";
		const tag =
			typeof body.tag === "string" && body.tag.trim()
				? body.tag.trim().slice(0, 64)
				: `${appKey}-test`;
		const icon = sanitizeSafePathOrUrl(body.icon);
		const badge = sanitizeSafePathOrUrl(body.badge);

		const targets: Array<{ key: string; sub: StoredPushSubscription }> = [];
		if (subId && SUB_ID_RE.test(subId)) {
			const key = subKvKey(appKey, subId);
			const parsed = validateStoredSubscription(
				await env.PUSH_KV.get<StoredPushSubscription>(key, "json"),
			);
			if (parsed) {
				if (userKey && parsed.user_key !== userKey) {
					return jsonResponse({ error: "Subscription does not belong to user_key." }, 403);
				}
				targets.push({ key, sub: parsed });
			}
		} else if (USER_KEY_RE.test(userKey)) {
			const all = await listAllSubscriptions(env.PUSH_KV, `sub:${appKey}:`);
			for (const entry of all) {
				if (entry.sub.user_key === userKey) {
					targets.push(entry);
				}
			}
		} else {
			return jsonResponse({ error: "Provide sub_id or user_key." }, 400);
		}

		if (targets.length === 0) {
			return jsonResponse(
				{ ok: false, sent: 0, results: [], error: "No subscribed devices found." },
				404,
			);
		}

		const results: Array<{
			sub_id: string;
			ok: boolean;
			status: number;
			expired: boolean;
			error?: string;
		}> = [];
		let sent = 0;

		for (const { key, sub } of targets) {
			let res: WebPushSendResult;
			if (!isAllowedPushEndpoint(sub.endpoint, env.PUSH_ALLOWED_HOSTS)) {
				res = { ok: false, status: 0, expired: false, error: "Disallowed push endpoint." };
			} else {
				try {
					res = await sendWebPush({
						endpoint: sub.endpoint,
						p256dh: sub.p256dh,
						auth: sub.auth,
						payload: {
							title,
							body: msgBody,
							url: targetUrl,
							tag,
							app_key: appKey,
							rule_id: "test",
							...(icon ? { icon } : null),
							...(badge ? { badge } : null),
						},
						vapidPublicKey: vapid.publicKey,
						vapidPrivateKey: vapid.privateKey,
						vapidSubject: vapid.subject,
						ttlSeconds: 300,
						urgency: "high",
					});
				} catch (error) {
					const message = error instanceof Error ? error.message : String(error);
					res = {
						ok: false,
						status: 0,
						expired: false,
						error: (message || "Web Push delivery failed.").slice(0, 200),
					};
				}
			}
			if (res.expired) {
				await env.PUSH_KV.delete(key);
			}
			if (res.ok) {
				sent += 1;
			}
			results.push({ sub_id: sub.sub_id, ...res });
		}

		return jsonResponse({ ok: sent > 0, sent, total: targets.length, results });
	}

	return jsonResponse({ error: "Not found." }, 404);
}

export interface ScheduledPushSummary {
	checked: number;
	sent: number;
	skipped_done: number;
	skipped_sent: number;
	skipped_quiet: number;
	expired_removed: number;
	failed: number;
}

export async function runScheduledPushCheck(
	env: PushEnv,
	now = new Date(),
): Promise<ScheduledPushSummary> {
	const summary: ScheduledPushSummary = {
		checked: 0,
		sent: 0,
		skipped_done: 0,
		skipped_sent: 0,
		skipped_quiet: 0,
		expired_removed: 0,
		failed: 0,
	};
	const vapid = getVapidConfig(env);
	if (!env.PUSH_KV || !vapid) {
		return summary;
	}

	const entries = await listAllSubscriptions(env.PUSH_KV, "sub:");
	for (const { key, sub } of entries) {
		if (!sub.enabled || !Array.isArray(sub.reminders) || sub.reminders.length === 0) {
			continue;
		}
		summary.checked += 1;
		const clock = getLocalClock(now, sub.timezone);
		let subExpired = false;

		for (const rule of sub.reminders) {
			if (subExpired) {
				break;
			}
			const dueDate = matchReminderDueDate(rule, clock);
			if (!dueDate) {
				continue;
			}
			if (isInQuietHours(clock.minutesOfDay, sub.quiet_hours_start, sub.quiet_hours_end)) {
				summary.skipped_quiet += 1;
				continue;
			}

			const sentKey = sentKvKey(sub.sub_id, rule.id, dueDate);
			if ((await env.PUSH_KV.get(sentKey)) === "1") {
				summary.skipped_sent += 1;
				continue;
			}

			if (rule.skip_if_done !== false) {
				const slot = rule.done_slot || rule.id;
				const doneKey = doneKvKey(sub.app_key, sub.user_key, slot, dueDate);
				if ((await env.PUSH_KV.get(doneKey)) === "1") {
					summary.skipped_done += 1;
					continue;
				}
			}

			let effectiveTitle = rule.title;
			let effectiveBody = rule.body;
			const dailySummary = await env.PUSH_KV.get<StoredDailySummary>(
				summaryKvKey(sub.app_key, sub.user_key, rule.id, dueDate),
				"json",
			);
			if (dailySummary && typeof dailySummary.body === "string" && dailySummary.body.trim()) {
				effectiveBody = dailySummary.body.trim().slice(0, 260);
				if (typeof dailySummary.title === "string" && dailySummary.title.trim()) {
					effectiveTitle = dailySummary.title.trim().slice(0, 120);
				}
			}

			let res: WebPushSendResult;
			if (!isAllowedPushEndpoint(sub.endpoint, env.PUSH_ALLOWED_HOSTS)) {
				res = { ok: false, status: 0, expired: false, error: "Disallowed push endpoint." };
			} else {
				try {
					res = await sendWebPush({
						endpoint: sub.endpoint,
						p256dh: sub.p256dh,
						auth: sub.auth,
						payload: {
							title: effectiveTitle,
							body: effectiveBody,
							url: rule.url || "/",
							tag: rule.tag || `${sub.app_key}-${rule.id}`,
							app_key: sub.app_key,
							rule_id: rule.id,
							...(rule.icon ? { icon: rule.icon } : null),
							...(rule.badge ? { badge: rule.badge } : null),
						},
						vapidPublicKey: vapid.publicKey,
						vapidPrivateKey: vapid.privateKey,
						vapidSubject: vapid.subject,
						ttlSeconds: 3600,
						urgency: "high",
						topic: `${sub.app_key}-${rule.id}`,
					});
				} catch (error) {
					const message = error instanceof Error ? error.message : String(error);
					res = {
						ok: false,
						status: 0,
						expired: false,
						error: (message || "Web Push delivery failed.").slice(0, 200),
					};
				}
			}

			if (res.expired) {
				await env.PUSH_KV.delete(key);
				summary.expired_removed += 1;
				subExpired = true;
				console.warn(
					JSON.stringify({
						event: "push_subscription_expired",
						app_key: sub.app_key,
						rule_id: rule.id,
						sub_id: sub.sub_id,
						status: res.status,
						error: res.error,
					}),
				);
			} else if (res.ok) {
				await env.PUSH_KV.put(sentKey, "1", { expirationTtl: EPHEMERAL_TTL_SECONDS });
				summary.sent += 1;
			} else {
				summary.failed += 1;
				console.error(
					JSON.stringify({
						event: "push_send_failed",
						app_key: sub.app_key,
						rule_id: rule.id,
						status: res.status,
						error: res.error,
					}),
				);
			}
		}
	}

	if (summary.sent > 0 || summary.failed > 0 || summary.expired_removed > 0) {
		console.log(JSON.stringify({ event: "push_cron_summary", ...summary }));
	}
	return summary;
}
