import { env as testEnv } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index.ts";
import {
	getLocalClock,
	isAllowedPushEndpoint,
	isInQuietHours,
	matchReminderDueDate,
	runScheduledPushCheck,
	sanitizeSafePathOrUrl,
} from "../src/push.ts";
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
			"habits.example.com": "habits",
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

	it("fires reminders scheduled in a skipped spring-forward DST hour cleanly", () => {
		const skippedRule = {
			id: "night-meds",
			enabled: true,
			time: "02:15",
			title: "Night Check",
			body: "Skipped-hour reminder",
			url: "/",
		};

		// America/Los_Angeles springs forward on 2026-03-08 (01:59 PST -> 03:00 PDT at 10:00Z)
		const beforeJump = getLocalClock(new Date("2026-03-08T09:55:00Z"), "America/Los_Angeles");
		expect(beforeJump.minutesOfDay).toBe(1 * 60 + 55);
		expect(matchReminderDueDate(skippedRule, beforeJump)).toBeNull();

		const rightAfterJump = getLocalClock(new Date("2026-03-08T10:05:00Z"), "America/Los_Angeles");
		expect(rightAfterJump.localDate).toBe("2026-03-08");
		expect(rightAfterJump.minutesOfDay).toBe(3 * 60 + 5);
		expect(rightAfterJump.dueWindowMinutes).toBe(90);
		expect(matchReminderDueDate(skippedRule, rightAfterJump)).toBe("2026-03-08");
		// Reminder from 01:35 PST (30 real minutes ago) is outside the window
		expect(matchReminderDueDate({ ...skippedRule, time: "01:35" }, rightAfterJump)).toBeNull();

		const stillWithinWindow = getLocalClock(
			new Date("2026-03-08T10:20:00Z"),
			"America/Los_Angeles",
		);
		expect(matchReminderDueDate(skippedRule, stillWithinWindow)).toBe("2026-03-08");

		const afterWindow = getLocalClock(new Date("2026-03-08T10:35:00Z"), "America/Los_Angeles");
		expect(afterWindow.dueWindowMinutes).toBe(30);
		expect(matchReminderDueDate(skippedRule, afterWindow)).toBeNull();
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
			new Request("https://habits.example.com/_toolbox/push/subscriptions/sub_ios_focus_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "habits",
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
			new Request("https://habits.example.com/_toolbox/push/test", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "habits",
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
			new Request("https://habits.example.com/_toolbox/push/subscriptions/sub_neutral_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "habits",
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
		}>("sub:habits:sub_neutral_01", "json");
		expect(stored?.reminders[0]?.icon).toBe("/static/icon.svg");
		expect(stored?.reminders[0]?.badge).toBe("/static/icon.svg");

		const webpushMod = await import("../src/webpush.ts");
		const sendSpy = vi.spyOn(webpushMod, "sendWebPush").mockResolvedValue({
			ok: true,
			status: 201,
			expired: false,
		});

		const defaultResp = await worker.fetch(
			new Request("https://habits.example.com/_toolbox/push/test", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "habits",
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
			new Request("https://habits.example.com/_toolbox/push/test", {
				method: "POST",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "habits",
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

	it("rejects non-allowlisted endpoints and supports PUSH_ALLOWED_HOSTS", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();

		expect(isAllowedPushEndpoint("https://fcm.googleapis.com/fcm/send/abc")).toBe(true);
		expect(isAllowedPushEndpoint("https://android.googleapis.com/gcm/send/abc")).toBe(true);
		expect(isAllowedPushEndpoint("https://web.push.apple.com/QToken")).toBe(true);
		expect(isAllowedPushEndpoint("https://api.push.apple.com/3/device/abc")).toBe(true);
		expect(isAllowedPushEndpoint("https://updates.push.services.mozilla.com/wpush/v2/abc")).toBe(
			true,
		);
		expect(isAllowedPushEndpoint("https://wns2-bl2p.notify.windows.com/w/abc")).toBe(true);

		const badEndpoints = [
			"https://evil.example.com/push",
			"http://fcm.googleapis.com/fcm/send/abc",
			"https://user:pass@fcm.googleapis.com/fcm/send/abc",
			"https://fcm.googleapis.com:8443/fcm/send/abc",
			"https://evilfcm.googleapis.com/fcm/send/abc",
			"https://169.254.169.254/latest/meta-data/",
		];
		for (const badEndpoint of badEndpoints) {
			const resp = await worker.fetch(
				new Request("https://health.example.com/_toolbox/push/subscriptions/sub_bad_ep_01", {
					method: "PUT",
					headers: {
						Authorization: "Bearer test-push-secret-token",
						"Content-Type": "application/json",
					},
					body: JSON.stringify({
						app_key: "health",
						user_key: "usr_ep_01",
						endpoint: badEndpoint,
						p256dh: keys.p256dh,
						auth: keys.auth,
					}),
				}),
				env,
			);
			expect(resp.status).toBe(400);
		}

		const customEnv = {
			...env,
			PUSH_ALLOWED_HOSTS: "custom.relay.example, *.push.corp.example",
		};
		const okCustom = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_custom_ep_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_ep_01",
					endpoint: "https://eu.push.corp.example/send/123",
					p256dh: keys.p256dh,
					auth: keys.auth,
				}),
			}),
			customEnv,
		);
		expect(okCustom.status).toBe(200);
	});

	it("rejects malformed p256dh and auth subscription keys", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();

		const badPrefix = new Uint8Array(65);
		badPrefix[0] = 0x02;
		const shortPub = new Uint8Array(32);
		shortPub[0] = 0x04;
		const shortAuth = new Uint8Array(8);

		const badPayloads = [
			{ p256dh: base64UrlEncode(badPrefix), auth: keys.auth },
			{ p256dh: base64UrlEncode(shortPub), auth: keys.auth },
			{ p256dh: "!!!not-valid-base64!!!", auth: keys.auth },
			{ p256dh: keys.p256dh, auth: base64UrlEncode(shortAuth) },
			{ p256dh: keys.p256dh, auth: "!!!bad!!!" },
		];

		for (const bad of badPayloads) {
			const resp = await worker.fetch(
				new Request("https://health.example.com/_toolbox/push/subscriptions/sub_bad_key_01", {
					method: "PUT",
					headers: {
						Authorization: "Bearer test-push-secret-token",
						"Content-Type": "application/json",
					},
					body: JSON.stringify({
						app_key: "health",
						user_key: "usr_key_01",
						endpoint: "https://fcm.googleapis.com/fcm/send/key-1",
						p256dh: bad.p256dh,
						auth: bad.auth,
					}),
				}),
				env,
			);
			expect(resp.status).toBe(400);
		}
	});

	it("rejects protocol-relative // URLs while preserving safe paths and https URLs", async () => {
		expect(sanitizeSafePathOrUrl("//evil.example/phish")).toBeUndefined();
		expect(sanitizeSafePathOrUrl(String.raw`/\evil.example/phish`)).toBeUndefined();
		expect(sanitizeSafePathOrUrl("javascript:alert(1)")).toBeUndefined();
		expect(sanitizeSafePathOrUrl("http://insecure.example/x")).toBeUndefined();
		expect(sanitizeSafePathOrUrl("/#tab=today")).toBe("/#tab=today");
		expect(sanitizeSafePathOrUrl("https://health.example.com/today")).toBe(
			"https://health.example.com/today",
		);

		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();
		const putResp = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_url_01", {
				method: "PUT",
				headers: {
					Authorization: "Bearer test-push-secret-token",
					"Content-Type": "application/json",
				},
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_url_01",
					endpoint: "https://fcm.googleapis.com/fcm/send/url-1",
					p256dh: keys.p256dh,
					auth: keys.auth,
					reminders: [
						{
							id: "daily",
							enabled: true,
							time: "09:00",
							title: "Check",
							body: "Body",
							url: "//evil.example/steal",
							icon: "//evil.example/icon.png",
							badge: "//evil.example/badge.png",
						},
					],
				}),
			}),
			env,
		);
		expect(putResp.status).toBe(200);
		const stored = await env.PUSH_KV?.get<{
			reminders: Array<{ url: string; icon?: string; badge?: string }>;
		}>("sub:health:sub_url_01", "json");
		expect(stored?.reminders[0]?.url).toBe("/");
		expect(stored?.reminders[0]?.icon).toBeUndefined();
		expect(stored?.reminders[0]?.badge).toBeUndefined();
	});

	it("enforces appKeyFromHost scoping and user_key ownership on /test and DELETE", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();
		const headers = {
			Authorization: "Bearer test-push-secret-token",
			"Content-Type": "application/json",
		};

		// Conflicting body/query app_key vs host returns 403 across endpoints
		expect(
			(
				await worker.fetch(
					new Request("https://health.example.com/_toolbox/push/subscriptions/sub_scope_01", {
						method: "PUT",
						headers,
						body: JSON.stringify({
							app_key: "habits",
							user_key: "usr_scope_1",
							endpoint: "https://fcm.googleapis.com/fcm/send/scope-1",
							p256dh: keys.p256dh,
							auth: keys.auth,
						}),
					}),
					env,
				)
			).status,
		).toBe(403);

		expect(
			(
				await worker.fetch(
					new Request(
						"https://health.example.com/_toolbox/push/subscriptions?app_key=habits&user_key=usr_scope_1",
						{ headers: { Authorization: "Bearer test-push-secret-token" } },
					),
					env,
				)
			).status,
		).toBe(403);

		expect(
			(
				await worker.fetch(
					new Request("https://health.example.com/_toolbox/push/mark-done", {
						method: "POST",
						headers,
						body: JSON.stringify({
							app_key: "habits",
							user_key: "usr_scope_1",
							slot: "evening",
							local_date: "2026-06-15",
						}),
					}),
					env,
				)
			).status,
		).toBe(403);

		expect(
			(
				await worker.fetch(
					new Request("https://health.example.com/_toolbox/push/daily-summary", {
						method: "POST",
						headers,
						body: JSON.stringify({
							app_key: "habits",
							user_key: "usr_scope_1",
							slot: "evening",
							local_date: "2026-06-15",
							body: "Summary",
						}),
					}),
					env,
				)
			).status,
		).toBe(403);

		expect(
			(
				await worker.fetch(
					new Request("https://health.example.com/_toolbox/push/test", {
						method: "POST",
						headers,
						body: JSON.stringify({ app_key: "habits", user_key: "usr_scope_1" }),
					}),
					env,
				)
			).status,
		).toBe(403);

		expect(
			(
				await worker.fetch(
					new Request(
						"https://health.example.com/_toolbox/push/subscriptions/sub_scope_01?app_key=habits",
						{ method: "DELETE", headers: { Authorization: "Bearer test-push-secret-token" } },
					),
					env,
				)
			).status,
		).toBe(403);

		// Create two subscriptions owned by usr_owner_1
		for (const subId of ["sub_owner_01", "sub_owner_02"]) {
			const putResp = await worker.fetch(
				new Request(`https://health.example.com/_toolbox/push/subscriptions/${subId}`, {
					method: "PUT",
					headers,
					body: JSON.stringify({
						app_key: "health",
						user_key: "usr_owner_1",
						endpoint: `https://fcm.googleapis.com/fcm/send/${subId}`,
						p256dh: keys.p256dh,
						auth: keys.auth,
					}),
				}),
				env,
			);
			expect(putResp.status).toBe(200);
		}

		// Mismatched user_key on POST /test by sub_id -> 403
		const testMismatch = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/test", {
				method: "POST",
				headers,
				body: JSON.stringify({
					app_key: "health",
					sub_id: "sub_owner_01",
					user_key: "usr_intruder_9",
				}),
			}),
			env,
		);
		expect(testMismatch.status).toBe(403);

		// Mismatched user_key on DELETE -> 403 and preserves stored record
		const delMismatch = await worker.fetch(
			new Request(
				"https://health.example.com/_toolbox/push/subscriptions/sub_owner_01?user_key=usr_intruder_9",
				{ method: "DELETE", headers: { Authorization: "Bearer test-push-secret-token" } },
			),
			env,
		);
		expect(delMismatch.status).toBe(403);
		expect(await env.PUSH_KV?.get("sub:health:sub_owner_01")).not.toBeNull();

		// Matching user_key on DELETE -> 200 and deletes record
		const delMatch = await worker.fetch(
			new Request(
				"https://health.example.com/_toolbox/push/subscriptions/sub_owner_01?user_key=usr_owner_1",
				{ method: "DELETE", headers: { Authorization: "Bearer test-push-secret-token" } },
			),
			env,
		);
		expect(delMatch.status).toBe(200);
		expect(await env.PUSH_KV?.get("sub:health:sub_owner_01")).toBeNull();

		// Backwards-compatible DELETE omitting user_key -> 200 and deletes record
		const delLegacy = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_owner_02", {
				method: "DELETE",
				headers: { Authorization: "Bearer test-push-secret-token" },
			}),
			env,
		);
		expect(delLegacy.status).toBe(200);
		expect(await env.PUSH_KV?.get("sub:health:sub_owner_02")).toBeNull();
	});

	it("isolates throwing sendWebPush failures across cron and /test batches", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();
		const headers = {
			Authorization: "Bearer test-push-secret-token",
			"Content-Type": "application/json",
		};

		for (const subId of ["sub_batch_01", "sub_batch_02"]) {
			const putResp = await worker.fetch(
				new Request(`https://health.example.com/_toolbox/push/subscriptions/${subId}`, {
					method: "PUT",
					headers,
					body: JSON.stringify({
						app_key: "health",
						user_key: "usr_batch_1",
						endpoint: `https://fcm.googleapis.com/fcm/send/${subId}`,
						p256dh: keys.p256dh,
						auth: keys.auth,
						timezone: "UTC",
						enabled: true,
						reminders: [
							{
								id: "evening",
								enabled: true,
								time: "20:30",
								title: "Evening Check",
								body: "Check in",
								url: "/",
							},
						],
					}),
				}),
				env,
			);
			expect(putResp.status).toBe(200);
		}

		const webpushMod = await import("../src/webpush.ts");
		const sendSpy = vi
			.spyOn(webpushMod, "sendWebPush")
			.mockRejectedValueOnce(new Error("Simulated transient network failure"))
			.mockResolvedValueOnce({ ok: true, status: 201, expired: false });

		const cronRes = await runScheduledPushCheck(env, new Date("2026-06-15T20:35:00Z"));
		expect(sendSpy).toHaveBeenCalledTimes(2);
		expect(cronRes.checked).toBe(2);
		expect(cronRes.failed).toBe(1);
		expect(cronRes.sent).toBe(1);

		sendSpy
			.mockRejectedValueOnce(new Error("Simulated crypto error"))
			.mockResolvedValueOnce({ ok: true, status: 201, expired: false });

		const testResp = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/test", {
				method: "POST",
				headers,
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_batch_1",
				}),
			}),
			env,
		);
		expect(testResp.status).toBe(200);
		const testData = await testResp.json<{
			ok: boolean;
			sent: number;
			total: number;
			results: Array<{
				sub_id: string;
				ok: boolean;
				status: number;
				expired: boolean;
				error?: string;
			}>;
		}>();
		expect(testData.ok).toBe(true);
		expect(testData.sent).toBe(1);
		expect(testData.total).toBe(2);
		expect(testData.results[0]).toMatchObject({
			ok: false,
			status: 0,
			expired: false,
			error: "Simulated crypto error",
		});
		expect(testData.results[1]).toMatchObject({ ok: true, status: 201, expired: false });
	});

	it("evaluates daytime, overnight wrap, boundary, and invalid quiet hours accurately", () => {
		// Daytime window [09:00, 17:00)
		expect(isInQuietHours(8 * 60 + 59, "09:00", "17:00")).toBe(false);
		expect(isInQuietHours(9 * 60, "09:00", "17:00")).toBe(true);
		expect(isInQuietHours(12 * 60 + 30, "09:00", "17:00")).toBe(true);
		expect(isInQuietHours(16 * 60 + 59, "09:00", "17:00")).toBe(true);
		expect(isInQuietHours(17 * 60, "09:00", "17:00")).toBe(false);
		expect(isInQuietHours(17 * 60 + 1, "09:00", "17:00")).toBe(false);

		// Overnight wrap window [22:00, 07:00)
		expect(isInQuietHours(21 * 60 + 59, "22:00", "07:00")).toBe(false);
		expect(isInQuietHours(22 * 60, "22:00", "07:00")).toBe(true);
		expect(isInQuietHours(23 * 60 + 59, "22:00", "07:00")).toBe(true);
		expect(isInQuietHours(0, "22:00", "07:00")).toBe(true);
		expect(isInQuietHours(6 * 60 + 59, "22:00", "07:00")).toBe(true);
		expect(isInQuietHours(7 * 60, "22:00", "07:00")).toBe(false);
		expect(isInQuietHours(7 * 60 + 1, "22:00", "07:00")).toBe(false);

		// Midnight boundary windows
		expect(isInQuietHours(0, "00:00", "06:00")).toBe(true);
		expect(isInQuietHours(5 * 60 + 59, "00:00", "06:00")).toBe(true);
		expect(isInQuietHours(6 * 60, "00:00", "06:00")).toBe(false);
		expect(isInQuietHours(23 * 60 + 59, "00:00", "06:00")).toBe(false);

		expect(isInQuietHours(21 * 60 + 59, "22:00", "00:00")).toBe(false);
		expect(isInQuietHours(22 * 60, "22:00", "00:00")).toBe(true);
		expect(isInQuietHours(23 * 60 + 59, "22:00", "00:00")).toBe(true);
		expect(isInQuietHours(0, "22:00", "00:00")).toBe(false);

		// Identical, empty, partial, or invalid values disable quiet hours
		expect(isInQuietHours(22 * 60, "22:00", "22:00")).toBe(false);
		expect(isInQuietHours(22 * 60, "", "")).toBe(false);
		expect(isInQuietHours(22 * 60, undefined, undefined)).toBe(false);
		expect(isInQuietHours(22 * 60, "22:00", "")).toBe(false);
		expect(isInQuietHours(22 * 60, "", "07:00")).toBe(false);
		expect(isInQuietHours(22 * 60, "25:00", "07:00")).toBe(false);
		expect(isInQuietHours(22 * 60, "22:00", "7:00")).toBe(false);
	});

	it("suppresses scheduled pushes during daytime and overnight quiet hours while never blocking /test", async () => {
		const env = await makePushTestEnv();
		const keys = await generateBrowserSubscriptionKeys();
		const headers = {
			Authorization: "Bearer test-push-secret-token",
			"Content-Type": "application/json",
		};

		// 1. Daytime quiet hours [09:00, 17:00)
		const putDay = await worker.fetch(
			new Request("https://habits.example.com/_toolbox/push/subscriptions/sub_quiet_day", {
				method: "PUT",
				headers,
				body: JSON.stringify({
					app_key: "habits",
					user_key: "usr_quiet_1",
					endpoint: "https://fcm.googleapis.com/fcm/send/quiet-day",
					p256dh: keys.p256dh,
					auth: keys.auth,
					timezone: "UTC",
					enabled: true,
					quiet_hours_start: "09:00",
					quiet_hours_end: "17:00",
					reminders: [
						{
							id: "midday",
							enabled: true,
							time: "16:45",
							title: "Midday Check",
							body: "How is focus?",
							url: "/#tab=log",
						},
					],
				}),
			}),
			env,
		);
		expect(putDay.status).toBe(200);

		const storedDay = await env.PUSH_KV?.get<{
			quiet_hours_start?: string;
			quiet_hours_end?: string;
		}>("sub:habits:sub_quiet_day", "json");
		expect(storedDay?.quiet_hours_start).toBe("09:00");
		expect(storedDay?.quiet_hours_end).toBe("17:00");

		const webpushMod = await import("../src/webpush.ts");
		const sendSpy = vi
			.spyOn(webpushMod, "sendWebPush")
			.mockResolvedValue({ ok: true, status: 201, expired: false });

		// At 16:59 (still inside [09:00, 17:00)), rule is due but suppressed
		const suppressedDay = await runScheduledPushCheck(env, new Date("2026-06-15T16:59:00Z"));
		expect(suppressedDay.sent).toBe(0);
		expect(suppressedDay.skipped_quiet).toBe(1);
		expect(sendSpy).not.toHaveBeenCalled();

		// At 17:00 (exact quiet_hours_end, exclusive), rule fires cleanly (was NOT marked sent while quiet)
		const firedAtEnd = await runScheduledPushCheck(env, new Date("2026-06-15T17:00:00Z"));
		expect(firedAtEnd.sent).toBe(1);
		expect(firedAtEnd.skipped_quiet).toBe(0);
		expect(sendSpy).toHaveBeenCalledTimes(1);

		// Clear KV for overnight wrap tests
		if (env.PUSH_KV) {
			await clearKv(env.PUSH_KV);
		}
		sendSpy.mockClear();

		// 2. Overnight wrap quiet hours [22:00, 07:00)
		const putNight = await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_quiet_night", {
				method: "PUT",
				headers,
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_quiet_2",
					endpoint: "https://fcm.googleapis.com/fcm/send/quiet-night",
					p256dh: keys.p256dh,
					auth: keys.auth,
					timezone: "UTC",
					enabled: true,
					quiet_hours_start: "22:00",
					quiet_hours_end: "07:00",
					reminders: [
						{
							id: "prequiet",
							enabled: true,
							time: "21:55",
							title: "Pre Quiet",
							body: "Just before quiet",
							url: "/",
						},
						{
							id: "late",
							enabled: true,
							time: "22:00",
							title: "Late Check",
							body: "Should be quiet",
							url: "/",
						},
						{
							id: "overnight",
							enabled: true,
							time: "01:00",
							title: "Overnight",
							body: "Should be quiet",
							url: "/",
						},
						{
							id: "wake",
							enabled: true,
							time: "06:50",
							title: "Morning",
							body: "Fires at 07:00",
							url: "/",
						},
					],
				}),
			}),
			env,
		);
		expect(putNight.status).toBe(200);

		// 21:59 -> minute before quiet start: fires prequiet
		const beforeStart = await runScheduledPushCheck(env, new Date("2026-06-15T21:59:00Z"));
		expect(beforeStart.sent).toBe(1);
		expect(beforeStart.skipped_quiet).toBe(0);

		// 22:00 -> exact quiet start: suppresses late (and prequiet is already marked sent or also quiet)
		sendSpy.mockClear();
		const atStart = await runScheduledPushCheck(env, new Date("2026-06-15T22:00:00Z"));
		expect(atStart.sent).toBe(0);
		expect(atStart.skipped_quiet).toBeGreaterThanOrEqual(1);
		expect(sendSpy).not.toHaveBeenCalled();

		// 01:05 -> post-midnight inside overnight wrap: suppresses overnight
		const postMidnight = await runScheduledPushCheck(env, new Date("2026-06-16T01:05:00Z"));
		expect(postMidnight.sent).toBe(0);
		expect(postMidnight.skipped_quiet).toBe(1);
		expect(sendSpy).not.toHaveBeenCalled();

		// 06:59 -> minute before quiet end: suppresses wake
		const beforeEnd = await runScheduledPushCheck(env, new Date("2026-06-16T06:59:00Z"));
		expect(beforeEnd.sent).toBe(0);
		expect(beforeEnd.skipped_quiet).toBe(1);
		expect(sendSpy).not.toHaveBeenCalled();

		// 07:00 -> exact quiet end: fires wake cleanly
		const atEnd = await runScheduledPushCheck(env, new Date("2026-06-16T07:00:00Z"));
		expect(atEnd.sent).toBe(1);
		expect(atEnd.skipped_quiet).toBe(0);

		// 3. POST /_toolbox/push/test NEVER blocked even when quiet hours cover almost the whole day
		sendSpy.mockClear();
		vi.useFakeTimers();
		try {
			vi.setSystemTime(new Date("2026-06-16T01:05:00Z"));
			const testResp = await worker.fetch(
				new Request("https://health.example.com/_toolbox/push/test", {
					method: "POST",
					headers,
					body: JSON.stringify({
						app_key: "health",
						user_key: "usr_quiet_2",
						title: "Manual Test",
						body: "Must bypass quiet hours",
					}),
				}),
				env,
			);
			expect(testResp.status).toBe(200);
			const testData = await testResp.json<{ ok: boolean; sent: number }>();
			expect(testData.ok).toBe(true);
			expect(testData.sent).toBe(1);
			expect(sendSpy).toHaveBeenCalledTimes(1);
		} finally {
			vi.useRealTimers();
		}

		// 4. Identical start==end or invalid quiet hours are ignored and do not block scheduled pushes
		if (env.PUSH_KV) {
			await clearKv(env.PUSH_KV);
		}
		sendSpy.mockClear();
		await worker.fetch(
			new Request("https://health.example.com/_toolbox/push/subscriptions/sub_quiet_noop", {
				method: "PUT",
				headers,
				body: JSON.stringify({
					app_key: "health",
					user_key: "usr_quiet_3",
					endpoint: "https://fcm.googleapis.com/fcm/send/quiet-noop",
					p256dh: keys.p256dh,
					auth: keys.auth,
					timezone: "UTC",
					enabled: true,
					quiet_hours_start: "22:00",
					quiet_hours_end: "22:00",
					reminders: [
						{
							id: "evening",
							enabled: true,
							time: "22:00",
							title: "Identical Quiet Ignored",
							body: "Fires normally",
							url: "/",
						},
					],
				}),
			}),
			env,
		);
		const noopRes = await runScheduledPushCheck(env, new Date("2026-06-16T22:05:00Z"));
		expect(noopRes.sent).toBe(1);
		expect(noopRes.skipped_quiet).toBe(0);
	});
});
