import { env as testEnv } from "cloudflare:test";
import { afterEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index.ts";
import type { ShareCardV1 } from "../src/share_html.ts";

const SHARE_TOKEN = "test-share-secret-token-64chars-0123456789abcdef0123456789abcdef";

async function clearKv(kv: KVNamespace): Promise<void> {
	const list = await kv.list();
	for (const k of list.keys) {
		await kv.delete(k.name);
	}
}

function getTestKv(): KVNamespace {
	if (!testEnv.PUSH_KV) {
		throw new Error("PUSH_KV binding is required for Worker tests.");
	}
	return testEnv.PUSH_KV;
}

function makeShareEnv() {
	return {
		WAKE_URL: "https://wake.example.com/",
		APP_ROUTES: JSON.stringify({
			"picks.example.com": "picks",
			"radar.example.com": "radar",
		}),
		SHARE_HOST: "public.example.com",
		SHARE_API_TOKEN: SHARE_TOKEN,
		PUSH_KV: getTestKv(),
	};
}

function sampleBookCard(overrides: Partial<ShareCardV1> = {}): ShareCardV1 {
	return {
		schema_version: 1,
		slug: "abcd1234ef56",
		title_slug: "the-secret-history",
		app_key: "picks",
		app_name: "Picks",
		suite_name: "Mechadomo",
		repo_url: "https://github.com/windmillionaire/mechadomo",
		accent: {
			light: "#7a4424",
			dark: "#e8a57d",
			fg_light: "#ffffff",
			fg_dark: "#291408",
		},
		kind: "book",
		badge: "Book Pick",
		title: "The Secret History",
		subtitle: "Donna Tartt · 1992",
		rating: "Great",
		image_url: "https://covers.openlibrary.org/b/id/12345-M.jpg",
		image_alt: "The Secret History cover",
		meta_pills: ["Fiction", "Dark Academia", "~559 pp."],
		facts: [
			{ label: "Author", value: "Donna Tartt" },
			{ label: "Released", value: "1992" },
		],
		description: "A group of classics students at a Vermont college.",
		personal_note: "Best read in October.",
		shared_by: "Alex",
		actions: [
			{
				label: "Look up Book",
				url: "https://www.google.com/search?q=The+Secret+History",
				primary: true,
			},
		],
		created_at: "2026-12-30T00:00:00Z",
		updated_at: "2026-12-30T00:00:00Z",
		...overrides,
	};
}

describe("public item sharing worker", () => {
	afterEach(async () => {
		vi.restoreAllMocks();
		await clearKv(getTestKv());
	});

	it("rejects unauthorized PUT/DELETE/GET on /_toolbox/shares/*", async () => {
		const env = makeShareEnv();
		const req = new Request("https://public.example.com/_toolbox/shares/abcd1234ef56", {
			method: "PUT",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify(sampleBookCard()),
		});
		const resp = await worker.fetch(req, env);
		expect(resp.status).toBe(401);

		const badTokenReq = new Request("https://public.example.com/_toolbox/shares/abcd1234ef56", {
			method: "DELETE",
			headers: { Authorization: "Bearer wrong-token" },
		});
		const badResp = await worker.fetch(badTokenReq, env);
		expect(badResp.status).toBe(401);
	});

	it("publishes, renders Editorial Jewel HTML with OG tags and minimal footer, and revokes", async () => {
		const env = makeShareEnv();
		const originFetch = vi.spyOn(globalThis, "fetch");

		// Publish via PUT
		const putReq = new Request("https://public.example.com/_toolbox/shares/abcd1234ef56", {
			method: "PUT",
			headers: {
				Authorization: `Bearer ${SHARE_TOKEN}`,
				"Content-Type": "application/json",
			},
			body: JSON.stringify(sampleBookCard()),
		});
		const putResp = await worker.fetch(putReq, env);
		expect(putResp.status).toBe(200);
		const putData = await putResp.json<{ ok: boolean; slug: string; public_url: string }>();
		expect(putData.ok).toBe(true);
		expect(putData.public_url).toBe("https://public.example.com/s/abcd1234ef56-the-secret-history");

		// Fetch with readable suffix and verify zero origin calls
		const getReq = new Request("https://public.example.com/s/abcd1234ef56-the-secret-history");
		const getResp = await worker.fetch(getReq, env);
		expect(getResp.status).toBe(200);
		expect(originFetch).not.toHaveBeenCalled();
		expect(getResp.headers.get("X-Robots-Tag")).toContain("noindex");
		expect(getResp.headers.get("X-Frame-Options")).toBe("DENY");
		expect(getResp.headers.get("Content-Security-Policy")).toContain("default-src 'none'");

		const html = await getResp.text();
		expect(html).toContain('<meta name="color-scheme" content="light dark">');
		expect(html).toContain("light-dark(");
		expect(html).toContain("--accent-light: #7a4424;");
		expect(html).toContain('property="og:title" content="The Secret History — Donna Tartt · 1992"');
		expect(html).toContain(
			'property="og:image" content="https://covers.openlibrary.org/b/id/12345-M.jpg"',
		);
		expect(html).toContain("Best read in October.");
		expect(html).toContain("Shared by Alex");
		// Minimal footer: strictly "Shared with Mechadomo" linking to repo, no trailing dash/tagline
		expect(html).toContain(
			'Shared with <a href="https://github.com/windmillionaire/mechadomo" target="_blank" rel="noopener noreferrer">Mechadomo</a></footer>',
		);
		expect(html).not.toContain("Open-source personal web apps");

		// Bare slug URL also resolves cleanly
		const bareResp = await worker.fetch(
			new Request("https://public.example.com/s/abcd1234ef56"),
			env,
		);
		expect(bareResp.status).toBe(200);

		// Revoke via DELETE and verify immediate 404
		const delResp = await worker.fetch(
			new Request("https://public.example.com/_toolbox/shares/abcd1234ef56", {
				method: "DELETE",
				headers: { Authorization: `Bearer ${SHARE_TOKEN}` },
			}),
			env,
		);
		expect(delResp.status).toBe(200);

		const afterDel = await worker.fetch(
			new Request("https://public.example.com/s/abcd1234ef56-the-secret-history"),
			env,
		);
		expect(afterDel.status).toBe(404);
		expect(originFetch).not.toHaveBeenCalled();
	});

	it("escapes HTML/XSS and drops non-https action/image URLs", async () => {
		const env = makeShareEnv();
		const putResp = await worker.fetch(
			new Request("https://public.example.com/_toolbox/shares/xss123456789", {
				method: "PUT",
				headers: {
					Authorization: `Bearer ${SHARE_TOKEN}`,
					"Content-Type": "application/json",
				},
				body: JSON.stringify(
					sampleBookCard({
						slug: "xss123456789",
						title: '<script>alert("xss")</script>',
						personal_note: '<img src=x onerror="alert(1)">',
						image_url: "javascript:alert(1)",
						actions: [
							{ label: "Bad", url: "javascript:alert(1)" },
							{ label: "Plain HTTP", url: "http://example.com" },
							{ label: "Good", url: "https://example.com/book" },
						],
					}),
				),
			}),
			env,
		);
		expect(putResp.status).toBe(200);

		const getResp = await worker.fetch(
			new Request("https://public.example.com/s/xss123456789"),
			env,
		);
		const html = await getResp.text();
		expect(html).not.toContain("<script>alert");
		expect(html).not.toContain('onerror="alert');
		expect(html).not.toContain("javascript:alert");
		expect(html).not.toContain("http://example.com");
		expect(html).toContain("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;");
		expect(html).toContain("https://example.com/book");
	});

	it("serves robots.txt, healthz, and home page on SHARE_HOST and rejects non-https relative actions", async () => {
		const env = makeShareEnv();

		await worker.fetch(
			new Request("https://public.example.com/_toolbox/shares/evt123456789", {
				method: "PUT",
				headers: {
					Authorization: `Bearer ${SHARE_TOKEN}`,
					"Content-Type": "application/json",
				},
				body: JSON.stringify(
					sampleBookCard({
						slug: "evt123456789",
						title_slug: "jazz-night",
						kind: "event",
						badge: "Concert & Music",
						title: "Jazz Night",
						actions: [
							{ label: "Relative Blocked", url: "/s/evt123456789/calendar" },
							{ label: "Event Details", url: "https://example.com/jazz-night", primary: true },
						],
					}),
				),
			}),
			env,
		);

		const htmlResp = await worker.fetch(
			new Request("https://public.example.com/s/evt123456789-jazz-night"),
			env,
		);
		expect(htmlResp.status).toBe(200);
		const html = await htmlResp.text();
		expect(html).toContain("https://example.com/jazz-night");
		expect(html).not.toContain("Relative Blocked");

		const dottedResp = await worker.fetch(
			new Request("https://public.example.com/s/evt123456789-jazz-night.cal"),
			env,
		);
		expect(dottedResp.status).toBe(404);

		const robotsResp = await worker.fetch(
			new Request("https://public.example.com/robots.txt"),
			env,
		);
		expect(robotsResp.status).toBe(200);
		expect(await robotsResp.text()).toBe("User-agent: *\nDisallow: /\n");

		const healthResp = await worker.fetch(new Request("https://public.example.com/healthz"), env);
		expect(healthResp.status).toBe(200);
		const healthJson = await healthResp.json<{
			ok: boolean;
			service: string;
			kv_bound: boolean;
		}>();
		expect(healthJson).toEqual({ ok: true, service: "mechadomo-shares", kv_bound: true });

		const rootResp = await worker.fetch(new Request("https://public.example.com/"), env);
		expect(rootResp.status).toBe(200);
		expect(await rootResp.text()).toContain("Shared Links");
	});

	it("keeps share:v1: keys isolated from PUSH_KV sub: prefixes", async () => {
		const env = makeShareEnv();
		await worker.fetch(
			new Request("https://public.example.com/_toolbox/shares/iso123456789", {
				method: "PUT",
				headers: {
					Authorization: `Bearer ${SHARE_TOKEN}`,
					"Content-Type": "application/json",
				},
				body: JSON.stringify(sampleBookCard({ slug: "iso123456789" })),
			}),
			env,
		);

		const subKeys = await env.PUSH_KV.list({ prefix: "sub:" });
		expect(subKeys.keys).toHaveLength(0);
		const shareKeys = await env.PUSH_KV.list({ prefix: "share:v1:" });
		expect(shareKeys.keys.map((k) => k.name)).toEqual(["share:v1:iso123456789"]);
	});
});
