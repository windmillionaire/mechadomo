import { bindings, defineConfig, triggers } from "cf/config";
import * as entrypoint from "./src/index.ts" with { type: "cf-worker" };

// Set these environment variables before running `npm run deploy` / `cf deploy`
// (or generate merged APP_ROUTES across all configured apps with `./setup.sh wake-setup`):
//   CLOUDFLARE_ACCOUNT_ID=...      (optional if configured in `cf` CLI)
//   CLOUDFLARE_ZONE=example.com
//   WAKE_URL=https://wake.example.com/
//   APP_ROUTES='{"app.example.com":"app"}'
//   WORKER_NAME=wake-hub-router    (optional)
//   PUSH_KV_ID=<kv-namespace-id>   (optional: enables KV-backed Web Push scheduling)
//   PUSH_CRON='*/15 * * * *'       (optional: cron schedule for Web Push reminders)
//   SHARE_HOST=public.example.com  (optional: enables edge public item share cards)
//   SHARE_KV_ID=<kv-namespace-id>  (optional: dedicated KV for shares; defaults to PUSH_KV)
//
// Set Web Push & Public Share secrets once on the deployed Worker via:
//   npx cf workers secrets update PUSH_API_TOKEN --worker wake-hub-router --type secret_text
//   npx cf workers secrets update VAPID_PUBLIC_KEY --worker wake-hub-router --type secret_text
//   npx cf workers secrets update VAPID_PRIVATE_KEY --worker wake-hub-router --type secret_text
//   npx cf workers secrets update VAPID_SUBJECT --worker wake-hub-router --type secret_text
//   npx cf workers secrets update SHARE_API_TOKEN --worker wake-hub-router --type secret_text
declare const process: { readonly env?: Readonly<Record<string, string | undefined>> } | undefined;

function readEnv(name: string): string | undefined {
	return process?.env?.[name];
}

function loadAppRoutes(raw: string | undefined): Record<string, string> {
	const fallback: Record<string, string> = { "app.example.com": "app" };
	if (!raw || !raw.trim()) {
		return fallback;
	}
	const parsed: unknown = JSON.parse(raw);
	if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
		throw new Error("APP_ROUTES must be a JSON object mapping hostnames to app keys.");
	}
	const out: Record<string, string> = {};
	for (const [host, key] of Object.entries(parsed)) {
		if (typeof key !== "string" || !host.trim() || !key.trim()) {
			throw new Error(`Invalid APP_ROUTES entry: ${host}`);
		}
		out[host.trim().toLowerCase()] = key.trim().toLowerCase();
	}
	if (Object.keys(out).length === 0) {
		throw new Error("APP_ROUTES must contain at least one hostname -> app key mapping.");
	}
	return out;
}

const accountId = readEnv("CLOUDFLARE_ACCOUNT_ID")?.trim();
const zone = (readEnv("CLOUDFLARE_ZONE") || "example.com").trim();
const wakeUrl = (readEnv("WAKE_URL") || "https://wake.example.com/").trim();
const workerName = (readEnv("WORKER_NAME") || "wake-hub-router").trim();
const appRoutes = loadAppRoutes(readEnv("APP_ROUTES"));
const pushKvId = readEnv("PUSH_KV_ID")?.trim();
const pushCron = (readEnv("PUSH_CRON") || "*/15 * * * *").trim();
const disablePush = readEnv("DISABLE_PUSH") === "1";
const shareHost = (readEnv("SHARE_HOST") || "").trim().toLowerCase();
const shareKvId = readEnv("SHARE_KV_ID")?.trim();

export default defineConfig({
	...(accountId ? { accountId } : null),
	worker: {
		name: workerName,
		entrypoint,
		compatibilityDate: "2026-12-21",
		workersDev: false,
		env: {
			WAKE_URL: bindings.text(wakeUrl),
			APP_ROUTES: bindings.text(JSON.stringify(appRoutes)),
			PUSH_KV: disablePush ? undefined : pushKvId ? bindings.kv({ id: pushKvId }) : bindings.kv(),
			...(shareHost ? { SHARE_HOST: bindings.text(shareHost) } : null),
			...(shareKvId ? { SHARE_KV: bindings.kv({ id: shareKvId }) } : null),
		},
		observability: {
			enabled: true,
			logs: { enabled: true },
			traces: { enabled: true },
		},
		triggers: [
			...Object.keys(appRoutes).map((hostname) =>
				triggers.fetch({
					pattern: `${hostname}/*`,
					zone,
				}),
			),
			...(shareHost
				? [
						triggers.fetch({
							pattern: `${shareHost}/*`,
							zone,
						}),
					]
				: []),
			...(disablePush ? [] : [triggers.scheduled({ schedule: pushCron })]),
		],
	},
});
