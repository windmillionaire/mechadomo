import { env as testEnv } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index.ts";
import { getLocalClock, matchReminderDueDate, runScheduledPushCheck } from "../src/push.ts";
import {
	base64UrlDecode,
	base64UrlEncode,
	createVapidAuthHeader,
	encryptWebPushPayload,
	exportRawKeyBytes,
} from "../src/webpush.ts";

function assertKeyPair(val: CryptoKey | CryptoKeyPair): CryptoKeyPair {
	if (!("privateKey" in val) || !("publicKey" in val)) {
		throw new Error("Expected CryptoKeyPair");
	}
	return val;
}

async function generateVapidKeyPair(): Promise<{ publicKey: string; privateKey: string }> {
	const kp = assertKeyPair(
		await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, [
			"sign",
			"verify",
		]),
	);
	const rawPub = await exportRawKeyBytes(kp.publicKey);
	const jwkPriv = await crypto.subtle.exportKey("jwk", kp.privateKey);
	if ("byteLength" in jwkPriv || !jwkPriv.d) {
		throw new Error("Expected JWK private key");
	}
	return {
		publicKey: base64UrlEncode(rawPub),
		privateKey: jwkPriv.d,
	};
}

async function generateBrowserSubscriptionKeys(): Promise<{ p256dh: string; auth: string }> {
	const kp = assertKeyPair(
		await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]),
	);
	const rawPub = await exportRawKeyBytes(kp.publicKey);
	const auth = crypto.getRandomValues(new Uint8Array(16));
	return {
		p256dh: base64UrlEncode(rawPub),
		auth: base64UrlEncode(auth),
	};
}

async function clearKv(kv: KVNamespace): Promise<void> {
	const list = await kv.list();
	for (const k of list.keys) {
		await kv.delete(k.name);
	}
}

async function makePushTestEnv() {
	const vapid = await generateVapidKeyPair();
	return {
		WAKE_URL: "https://wake.example.com/",
		APP_ROUTES: JSON.stringify({
			"health.example.com": "health",
			"focus.example.com": "focus",
		}),
		PUSH_KV: testEnv.PUSH_KV,
		PUSH_API_TOKEN: "test-push-secret-token",
		VAPID_PUBLIC_KEY: vapid.publicKey,
		VAPID_PRIVATE_KEY: vapid.privateKey,
		VAPID_SUBJECT: "mailto:admin@example.com",
	};
}

describe("Web Push crypto (RFC 8291 & RFC 8292)", () => {
	it("matches the official RFC 8291 Section 5 encryption test vector byte-for-byte", async () => {
		const uaPublicB64 =
			"BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4";
		const authSecretB64 = "BTBZMqHH6r4Tts7J_aSIgg";
		const salt = base64UrlDecode("DGv6ra1nlYgDCS1FRnbzlw");

		const asPublic = base64UrlDecode(
			"BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8",
		);
		const asPrivD = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw";
		const asPrivateKey = await crypto.subtle.importKey(
			"jwk",
			{
				kty: "EC",
				crv: "P-256",
				x: base64UrlEncode(asPublic.slice(1, 33)),
				y: base64UrlEncode(asPublic.slice(33, 65)),
				d: asPrivD,
				ext: true,
			},
			{ name: "ECDH", namedCurve: "P-256" },
			true,
			["deriveBits"],
		);
		const asPublicKey = await crypto.subtle.importKey(
			"raw",
			asPublic,
			{ name: "ECDH", namedCurve: "P-256" },
			true,
			[],
		);

		const plaintext = new TextEncoder().encode("When I grow up, I want to be a watermelon");
		const encrypted = await encryptWebPushPayload(plaintext, uaPublicB64, authSecretB64, {
			salt,
			asKeyPair: { privateKey: asPrivateKey, publicKey: asPublicKey },
			recordSize: 4096,
		});

		const expectedB64 =
			"DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN";
		expect(base64UrlEncode(encrypted)).toBe(expectedB64);
	});

	it("signs a valid RFC 8292 VAPID ES256 JWT verifiable with the public key", async () => {
		const vapid = await generateVapidKeyPair();
		const nowSec = 1_700_000_000;
		const header = await createVapidAuthHeader({
			endpoint: "https://fcm.googleapis.com/fcm/send/example-token-123",
			subject: "mailto:admin@example.com",
			vapidPublicKey: vapid.publicKey,
			vapidPrivateKey: vapid.privateKey,
			nowSec,
		});

		const match = /^vapid t=([^,]+), k=([^\s]+)$/.exec(header);
		expect(match).not.toBeNull();
		if (!match) {
			return;
		}
		const [, jwt, k] = match;
		expect(k).toBe(vapid.publicKey);

		const [hB64, cB64, sB64] = jwt.split(".");
		const claims = await new Response(base64UrlDecode(cB64)).json<{
			aud: string;
			sub: string;
			exp: number;
		}>();
		expect(claims.aud).toBe("https://fcm.googleapis.com");
		expect(claims.sub).toBe("mailto:admin@example.com");
		expect(claims.exp).toBe(nowSec + 12 * 3600);

		const verifyKey = await crypto.subtle.importKey(
			"raw",
			base64UrlDecode(vapid.publicKey),
			{ name: "ECDSA", namedCurve: "P-256" },
			false,
			["verify"],
		);
		const valid = await crypto.subtle.verify(
			{ name: "ECDSA", hash: "SHA-256" },
			verifyKey,
			base64UrlDecode(sB64),
			new TextEncoder().encode(`${hB64}.${cB64}`),
		);
		expect(valid).toBe(true);
	});
});

describe("Local timezone reminder matching", () => {
	it("matches within 30-min window and handles midnight wraparound", () => {
		const eveningClock = getLocalClock(new Date("2026-06-15T03:35:00Z"), "America/Los_Angeles");
		expect(eveningClock.localDate).toBe("2026-06-14");
		expect(eveningClock.minutesOfDay).toBe(20 * 60 + 35);

		expect(
			matchReminderDueDate(
				{
					id: "evening",
					enabled: true,
					time: "20:30",
					title: "Check-in",
					body: "Wrap up",
					url: "/#checkin=1",
				},
				eveningClock,
			),
		).toBe("2026-06-14");

		expect(
			matchReminderDueDate(
				{
					id: "evening",
					enabled: true,
					time: "21:00",
					title: "Check-in",
					body: "Wrap up",
					url: "/#checkin=1",
				},
				eveningClock,
			),
		).toBeNull();

		const afterMidnight = getLocalClock(new Date("2026-06-15T00:05:00Z"), "UTC");
		expect(
			matchReminderDueDate(
				{
					id: "late",
					enabled: true,
					time: "23:50",
					title: "Late",
					body: "Check-in",
					url: "/",
				},
				afterMidnight,
			),
		).toBe("2026-06-14");
	});
});

describe("Worker /_toolbox/push/* API & Cron scheduler", () => {
	afterEach(async () => {
		vi.restoreAllMocks();
		if (testEnv.PUSH_KV) {
			await clearKv(testEnv.PUSH_KV);
		}
	});

	it("rejects unauthorized push API requests", async () => {
		const env = await makePushTestEnv();
		const req = new Request("https://health.example.com/_toolbox/push/status");
		const resp = await worker.fetch(req, env);
		expect(resp.status).toBe(401);

		const bad = new Request("https://health.example.com/_toolbox/push/status", {
			headers: { Authorization: "Bearer wrong-token" },
		});
		const resp2 = await worker.fetch(bad, env);
		expect(resp2.status).toBe(401);
	});

	it("stores subscriptions, sends due reminders once, respects mark-done, and cleans up 410", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();

		const putResp = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_device_001", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_hash_abc",
					endpoint: "https://fcm.googleapis.com/fcm/send/dev-1",
					p256dh: keys.p256dh,
					auth: keys.auth,
					device_label: "Android Pixel",
					timezone: "UTC",
					enabled: true,
					reminders: [
						{
							id: "evening",
							enabled: true,
							time: "20:30",
							title: "Evening Health Check-In",
							body: "Quick wrap-up for today.",
							url: "/#tab=today&checkin=1",
							skip_if_done: true,
							done_slot: "evening",
						},
					],
				}),
			}),
			env,
		);
		expect(putResp.status).toBe(200);

		const fetchSpy = vi
			.spyOn(globalThis, "fetch")
			.mockResolvedValue(new Response("", { status: 201 }));

		const run1 = await runScheduledPushCheck(env, new Date("2026-06-15T20:35:00Z"));
		expect(run1.sent).toBe(1);
		expect(fetchSpy).toHaveBeenCalledTimes(1);
		const [sentUrl, sentInit] = fetchSpy.mock.calls[0];
		expect(sentUrl).toBe("https://fcm.googleapis.com/fcm/send/dev-1");
		const sentHeaders = new Headers(sentInit?.headers);
		expect(sentHeaders.get("Content-Encoding")).toBe("aes128gcm");
		expect(sentHeaders.get("Authorization")).toMatch(/^vapid t=.+, k=.+$/);

		const run2 = await runScheduledPushCheck(env, new Date("2026-06-15T20:45:00Z"));
		expect(run2.sent).toBe(0);
		expect(run2.skipped_sent).toBe(1);

		const markResp = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/mark-done", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_hash_abc",
					slot: "evening",
					local_date: "2026-06-16",
				}),
			}),
			env,
		);
		expect(markResp.status).toBe(200);

		const run3 = await runScheduledPushCheck(env, new Date("2026-06-16T20:35:00Z"));
		expect(run3.sent).toBe(0);
		expect(run3.skipped_done).toBe(1);

		fetchSpy.mockResolvedValueOnce(new Response("Gone", { status: 410 }));
		const run4 = await runScheduledPushCheck(env, new Date("2026-06-17T20:35:00Z"));
		expect(run4.expired_removed).toBe(1);
		expect(await env.PUSH_KV?.get("sub:health:sub_device_001")).toBeNull();
	});

	it("sends immediate test push notifications via /_toolbox/push/test", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();

		await worker.fetch(
			new Request("https://focus.example.com/_toolbox/push/subscriptions/sub_ios_focus_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "focus",
					user_key: "usr_son_123",
					endpoint: "https://web.push.apple.com/QExampleToken",
					p256dh: keys.p256dh,
					auth: keys.auth,
					device_label: "iOS PWA",
					timezone: "America/Los_Angeles",
					enabled: true,
					reminders: [],
				}),
			}),
			env,
		);

		vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("", { status: 201 }));
		const testResp = await worker.fetch(
			new Request("https://focus.example.com/_toolbox/push/test", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "focus",
					user_key: "usr_son_123",
					title: "Focus Check",
					body: "iOS Web Push works!",
				}),
			}),
			env,
		);
		expect(testResp.status).toBe(200);
		const data = await testResp.json<{ ok: boolean; sent: number }>();
		expect(data.ok).toBe(true);
		expect(data.sent).toBe(1);
	});

	it("uses app-neutral defaults and honors request-supplied url/icon/badge on /_toolbox/push/test", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();

		await worker.fetch(
			new Request("https://focus.example.com/_toolbox/push/subscriptions/sub_neutral_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "focus",
					user_key: "usr_neutral_1",
					endpoint: "https://fcm.googleapis.com/fcm/send/neutral-1",
					p256dh: keys.p256dh,
					auth: keys.auth,
					device_label: "Desktop",
					timezone: "UTC",
					enabled: true,
					reminders: [
						{
							id: "daily",
							enabled: true,
							time: "09:00",
							title: "Focus Check",
							body: "Log a quick pulse.",
							url: "/#pulse",
							icon: "/static/icon.svg",
							badge: "/static/icon.svg",
						},
					],
				}),
			}),
			env,
		);

		const stored = await env.PUSH_KV?.get<{
			reminders: Array<{ url: string; icon?: string; badge?: string }>;
		}>("sub:focus:sub_neutral_01", "json");
		expect(stored?.reminders[0]?.icon).toBe("/static/icon.svg");
		expect(stored?.reminders[0]?.badge).toBe("/static/icon.svg");

		const webpushMod = await import("../src/webpush.ts");
		const sendSpy = vi.spyOn(webpushMod, "sendWebPush").mockResolvedValue({
			ok: true,
			status: 201,
			expired: false,
		});

		const defaultResp = await worker.fetch(
			new Request("https://focus.example.com/_toolbox/push/test", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "focus",
					user_key: "usr_neutral_1",
				}),
			}),
			env,
		);
		expect(defaultResp.status).toBe(200);
		expect(sendSpy).toHaveBeenCalledTimes(1);
		const defaultPayload = sendSpy.mock.calls[0][0].payload;
		expect(defaultPayload.url).toBe("/");
		expect(defaultPayload.icon).toBeUndefined();
		expect(defaultPayload.badge).toBeUndefined();

		const customResp = await worker.fetch(
			new Request("https://focus.example.com/_toolbox/push/test", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "focus",
					user_key: "usr_neutral_1",
					url: "/#custom-tab",
					icon: "/static/icon.svg",
					badge: "/static/badge-96.png",
					tag: "focus-custom",
				}),
			}),
			env,
		);
		expect(customResp.status).toBe(200);
		expect(sendSpy).toHaveBeenCalledTimes(2);
		const customPayload = sendSpy.mock.calls[1][0].payload;
		expect(customPayload.url).toBe("/#custom-tab");
		expect(customPayload.icon).toBe("/static/icon.svg");
		expect(customPayload.badge).toBe("/static/badge-96.png");
		expect(customPayload.tag).toBe("focus-custom");
	});

	it("lists active user subscriptions and injects daily-summary body into scheduled pushes", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();

		await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_rundown_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_rundown_1",
					endpoint: "https://fcm.googleapis.com/fcm/send/rundown-1",
					p256dh: keys.p256dh,
					auth: keys.auth,
					device_label: "Android PWA",
					timezone: "UTC",
					enabled: true,
					reminders: [
						{
							id: "evening",
							enabled: true,
							time: "20:30",
							title: "Evening Health Check-In",
							body: "Default fallback body.",
							url: "/#tab=today&checkin=1",
							skip_if_done: true,
							done_slot: "evening",
						},
					],
				}),
			}),
			env,
		);

		const listResp = await worker.fetch(
			new Request(
				"https://health.example.com/_toolbox/push/subscriptions?app_key=health&user_key=usr_rundown_1",
				{ headers: { Authorization: "Bearer test-push-secret-token" } },
			),
			env,
		);
		expect(listResp.status).toBe(200);
		const listed = await listResp.json<{ ok: boolean; sub_ids: Array<string>; count: number }>();
		expect(listed.sub_ids).toEqual(["sub_rundown_01"]);
		expect(listed.count).toBe(1);

		const sumResp = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/daily-summary", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_rundown_1",
					slot: "evening",
					local_date: "2026-06-20",
					body: "Today: 3 meals (~1,800 kcal), 30m walk. How was your energy (1–5)?",
				}),
			}),
			env,
		);
		expect(sumResp.status).toBe(200);

		const webpushMod = await import("../src/webpush.ts");
		const sendSpy = vi.spyOn(webpushMod, "sendWebPush").mockResolvedValue({
			ok: true,
			status: 201,
			expired: false,
		});

		const runWithSummary = await runScheduledPushCheck(env, new Date("2026-06-20T20:35:00Z"));
		expect(runWithSummary.sent).toBe(1);
		expect(sendSpy.mock.calls[0][0].payload.body).toBe(
			"Today: 3 meals (~1,800 kcal), 30m walk. How was your energy (1–5)?",
		);
		expect(sendSpy.mock.calls[0][0].urgency).toBe("high");

		// Next day without a summary falls back to default rule body
		const runFallback = await runScheduledPushCheck(env, new Date("2026-06-21T20:35:00Z"));
		expect(runFallback.sent).toBe(1);
		expect(sendSpy.mock.calls[1][0].payload.body).toBe("Default fallback body.");
	});
});
