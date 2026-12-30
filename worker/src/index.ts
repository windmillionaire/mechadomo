// Cloudflare Worker routes on configured app hostnames (e.g. study.example.com/*, health.example.com/*)
// and optional public share hostname (e.g. public.example.com/*).
// 1. Serves isolated edge public share pages on SHARE_HOST and /_toolbox/shares/* API (Bearer SHARE_API_TOKEN).
// 2. Passes app traffic through when the origin tunnel is online; redirects HTML GETs on 530 to WAKE_URL?next=<appKey>.
// 3. Handles /_toolbox/push/* API (Bearer PUSH_API_TOKEN) and 15-min Cron Trigger Web Push delivery across apps.

import type { PushEnv } from "./push.ts";
import { handlePushRequest, runScheduledPushCheck } from "./push.ts";
import type { ShareEnv } from "./shares.ts";
import { handlePublicShareRequest, handleShareApiRequest } from "./shares.ts";

export interface WorkerEnv extends PushEnv, ShareEnv {
	WAKE_URL?: string;
	APP_ROUTES?: string;
}

function parseAppRoutes(raw: string | undefined): Record<string, string> {
	if (!raw) {
		return {};
	}
	try {
		const parsed: unknown = JSON.parse(raw);
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
			return {};
		}
		const normalized: Record<string, string> = {};
		for (const [host, key] of Object.entries(parsed)) {
			if (typeof key === "string" && host.trim() && key.trim()) {
				normalized[host.trim().toLowerCase()] = key.trim().toLowerCase();
			}
		}
		return normalized;
	} catch {
		return {};
	}
}

export default {
	async fetch(request: Request, env: WorkerEnv): Promise<Response> {
		const url = new URL(request.url);
		const host = url.hostname.toLowerCase();
		const shareHost = (env.SHARE_HOST || "").trim().toLowerCase();

		if (shareHost && host === shareHost) {
			return handlePublicShareRequest(request, env);
		}

		if (url.pathname.startsWith("/_toolbox/shares/")) {
			return handleShareApiRequest(request, env);
		}

		const routes = parseAppRoutes(env.APP_ROUTES);
		const appKey = routes[host] || null;

		if (url.pathname.startsWith("/_toolbox/push/")) {
			return handlePushRequest(request, env, appKey);
		}

		const resp = await fetch(request);
		if (resp.status === 530 && url.pathname !== "/healthz") {
			const accept = request.headers.get("Accept") || "";
			const wakeUrl = (env.WAKE_URL || "").trim();
			if (wakeUrl && request.method === "GET" && accept.includes("text/html")) {
				const target = new URL(wakeUrl);
				if (appKey) {
					target.searchParams.set("next", appKey);
				}
				console.log(
					JSON.stringify({
						event: "redirect_to_wake",
						host: url.hostname,
						app_key: appKey,
						path: url.pathname,
						status: 530,
					}),
				);
				return Response.redirect(target.toString(), 302);
			}
		}
		return resp;
	},

	async scheduled(
		controller: ScheduledController,
		env: WorkerEnv,
		ctx: ExecutionContext,
	): Promise<void> {
		const now = controller.scheduledTime ? new Date(controller.scheduledTime) : new Date();
		ctx.waitUntil(runScheduledPushCheck(env, now));
	},
} satisfies ExportedHandler<WorkerEnv>;
