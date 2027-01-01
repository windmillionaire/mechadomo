/**
 * Shared deterministic API fixtures and entrypoint specs for all 17 HTML
 * entrypoints (13 bundled apps + travel/plan.html + portal/{index,admin,feedback}.html).
 */

import { jsonResponse } from "./dom_env.mjs";

export const TEST_CLIENT_ID = "smoke-test-client.apps.googleusercontent.com";

export const TEST_USER = {
  id: 1,
  email: "tester@example.test",
  name: "Smoke Tester",
  role: "admin",
  is_admin: true,
};

export const SUITE_APPS = [
  {
    key: "study",
    name: "Study Studio",
    url: "https://study.example.test",
    color_light: "#1e4e79",
    color_dark: "#6cb2eb",
  },
  {
    key: "travel",
    name: "Travel Planner",
    url: "https://travel.example.test",
    color_light: "#a84624",
    color_dark: "#f09471",
  },
  {
    key: "radar",
    name: "Radar",
    url: "https://radar.example.test",
    color_light: "#9b1c31",
    color_dark: "#f27c8e",
  },
  {
    key: "health",
    name: "Health Tracker",
    url: "https://health.example.test",
    color_light: "#11645c",
    color_dark: "#5cd3c5",
  },
];

export const PORTAL_ACCENTS = {
  study: { name: "Study Studio", accent_light: "#1e4e79", accent_dark: "#6cb2eb" },
  travel: { name: "Travel Planner", accent_light: "#a84624", accent_dark: "#f09471" },
  radar: { name: "Radar", accent_light: "#9b1c31", accent_dark: "#f27c8e" },
  health: { name: "Health Tracker", accent_light: "#11645c", accent_dark: "#5cd3c5" },
};

export function makeSuitePayload(currentKey) {
  return {
    suite_apps: SUITE_APPS.map((a) => ({ ...a, current: a.key === currentKey })),
    wake_origin: "https://hub.example.test",
    is_admin: true,
  };
}

export function makePublicConfig(appKey, appName) {
  return {
    app_key: appKey,
    app_name: appName,
    hub_title: "Mechadomo",
    google_oauth_client_id: TEST_CLIENT_ID,
    google_client_id: TEST_CLIENT_ID,
    googleClientId: TEST_CLIENT_ID,
    dev_bypass_enabled: false,
    dev_bypass_active: false,
    dev_bypass: false,
    wake_origin: "https://hub.example.test",
    wakeOrigin: "https://hub.example.test",
    has_wake_hub: true,
    accents: PORTAL_ACCENTS,
    catalog_apps: PORTAL_ACCENTS,
  };
}

export function makeBootData(appKey, appName) {
  return {
    ...makePublicConfig(appKey, appName),
    studyOrigin: "https://study.example.test",
    artifactOrigin: "https://artifacts.example.test",
    travelOrigin: "https://travel.example.test",
    defaultModel: "gemini-2.5-pro",
    availableModels: [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro" }],
    sentryDsn: "",
    sentry_frontend_dsn: "",
  };
}

export function makeSuitePrefs() {
  return {
    timezone_mode: "auto",
    timezone: "",
    units: "us",
    default_currency: "USD",
    home_city: "San Francisco",
    home_area: "Mission",
    ai_tier: "auto",
    suite_ai_notes: "",
    reminder_morning_time: "08:30",
    reminder_evening_time: "20:30",
    quiet_hours_start: "",
    quiet_hours_end: "",
    finance_defaults: {
      filing_status: "",
      marginal_tax_rate_pct: null,
      ltcg_rate_pct: null,
      stcg_rate_pct: null,
      synced_from: "",
      synced_at: "",
    },
    version: 1,
    updated_at: "2026-01-15T00:00:00Z",
  };
}

export function makePushSettings(appKey) {
  const slots =
    appKey === "radar"
      ? [
          {
            id: "daily",
            label: "Radar Events & Deadlines",
            description: "",
            enabled: true,
            time: "09:00",
            default_time: "09:00",
            supports_skip_if_done: false,
            title: "Radar Events & Deadlines",
            url: "/#tab=now",
          },
        ]
      : [
          {
            id: "evening",
            label: "Evening reminder",
            description: "",
            enabled: true,
            time: "20:30",
            default_time: "20:30",
            supports_skip_if_done: true,
            title: "Evening Check-In",
            url: "/",
          },
        ];
  return {
    supported: true,
    configured: false,
    vapid_public_key: "",
    effective_timezone: "UTC",
    quiet_hours_start: "",
    quiet_hours_end: "",
    preferences: {
      enabled: true,
      skip_if_done: true,
      evening_enabled: true,
      evening_time: "20:30",
      morning_enabled: false,
      morning_time: "08:30",
      slots,
    },
    slots,
    subscriptions_count: 0,
    pruned_expired: 0,
    devices: [],
  };
}

export function makeBootstrapPayload(appKey, appName, extra = {}) {
  const suite = makeSuitePayload(appKey);
  const suitePrefs = makeSuitePrefs();
  return {
    authenticated: true,
    user: TEST_USER,
    email: TEST_USER.email,
    role: TEST_USER.role,
    is_admin: true,
    suite,
    suite_prefs: {
      timezone_mode: suitePrefs.timezone_mode,
      timezone: suitePrefs.timezone,
      units: suitePrefs.units,
      default_currency: suitePrefs.default_currency,
      home_city: suitePrefs.home_city,
      home_area: suitePrefs.home_area,
      ai_tier: suitePrefs.ai_tier,
      finance_defaults: suitePrefs.finance_defaults,
    },
    suite_apps: suite.suite_apps,
    wake_origin: suite.wake_origin,
    app: { key: appKey, name: appName },
    capabilities: { advisor: true },
    ui_version: "smoke123",
    usage: { input_tokens: 100, output_tokens: 50, estimated_cost_usd: 0.01 },
    limits: { member_monthly_usd_limit: 10, member_monthly_token_limit: 500000 },
    ...extra,
  };
}

const DEFAULT_ADVISOR_THREAD = {
  id: "thr-1",
  title: "Smoke Thread",
  messages: [],
  updated_at: "2026-01-01T00:00:00Z",
};

/**
 * Build deterministic mock `fetch` handler for any of the 17 HTML entrypoints.
 * Fails cleanly (returns `null` so `dom_env.mjs` throws Unmocked fetch) for any
 * unknown endpoint unless explicitly mapped for that app.
 */
export function buildEntryFetchHandler(entryKey, { authenticated = true, overrides = null } = {}) {
  const appMeta = ENTRYPOINTS.find((e) => e.key === entryKey);
  const appName = appMeta?.name || entryKey;

  return async (rawUrl, init, parsed) => {
    const method = String(init?.method || "GET").toUpperCase();
    const pathname = parsed.pathname;

    if (typeof overrides === "function") {
      const custom = await overrides(rawUrl, init, parsed, method);
      if (custom) return custom;
    }

    // Shared public config
    if (pathname === "/api/public-config" || pathname === "/api/config") {
      return jsonResponse(makePublicConfig(entryKey, appName));
    }

    // Unauthenticated responses for auth bootstrap endpoints
    if (!authenticated) {
      if (pathname === "/api/bootstrap" || pathname === "/api/me" || pathname === "/api/auth/me") {
        return jsonResponse({ detail: "Not authenticated" }, 401);
      }
      if (pathname === "/api/plan/index") {
        return jsonResponse({ detail: "Not authenticated" }, 401);
      }
      return null;
    }

    // Authenticated bootstrap / me endpoints
    if (pathname === "/api/bootstrap" || pathname === "/api/me" || pathname === "/api/auth/me") {
      if (entryKey.startsWith("portal-")) {
        return jsonResponse({
          user: {
            email: TEST_USER.email,
            name: TEST_USER.name,
          },
          email: TEST_USER.email,
          name: TEST_USER.name,
          is_admin: true,
          is_super_admin: true,
          role: "admin",
          feedback_open_count: 1,
          apps: [
            {
              key: "radar",
              name: "Radar",
              url: "https://radar.example.test",
              description: "Places & events radar",
              allowed: true,
            },
            {
              key: "health",
              name: "Health Tracker",
              url: "https://health.example.test",
              description: "Health logger",
              allowed: true,
            },
          ],
          accents: PORTAL_ACCENTS,
          catalog_apps: PORTAL_ACCENTS,
          hub_title: "Mechadomo",
        });
      }
      const extra = {};
      if (entryKey === "study") {
        extra.models = [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro" }];
        extra.default_model = "gemini-2.5-pro";
        extra.study_levels = [{ id: "college", label: "College" }];
      }
      if (entryKey === "travel") {
        extra.models = [{ id: "gemini-2.5-pro", label: "Gemini 2.5 Pro" }];
        extra.default_model = "gemini-2.5-pro";
        extra.allowlist_emails = [TEST_USER.email];
      }
      if (entryKey === "health") {
        extra.push_enabled = false;
        extra.vapid_public_key = "";
      }
      return jsonResponse(makeBootstrapPayload(entryKey, appName, extra));
    }

    // Shared unified settings & usage routes
    if (pathname === "/api/suite/settings") {
      if (method === "PATCH") {
        return jsonResponse({ ok: true, suite_prefs: makeSuitePrefs() });
      }
      return jsonResponse({
        suite_prefs: makeSuitePrefs(),
        show_finance_defaults: ["portfolio", "spending", "giving", "tax"].includes(entryKey),
        app: {
          key: entryKey,
          name: appName,
          schema: [],
          values: {},
          ai_notes: { supported: true, label: "App AI notes", placeholder: "Context", value: "", max_length: 4000 },
          deep_links: [],
        },
        push: ["health", "habits", "radar"].includes(entryKey)
          ? makePushSettings(entryKey)
          : { supported: false },
        bridges: { provides: [], consumes: [] },
        usage: {
          supported: true,
          month: "2026-01",
          me: { total_tokens: 150, cost_usd: 0.01, token_limit: 500000, usd_limit: 10 },
          app: {
            total_tokens: 150,
            cost_usd: 0.01,
            token_limit: 0,
            usd_limit: 0,
            by_user: [{ email: TEST_USER.email, total_tokens: 150, cost_usd: 0.01, calls: 1 }],
          },
          csv_url: "/api/usage?format=csv",
        },
        data_actions: { exports: [], print: false, sample: null, reset: null },
        admin: {
          wake_origin: "https://hub.example.test",
          wake_admin_url: "https://hub.example.test/admin",
          wake_feedback_url: "https://hub.example.test/feedback",
          custom_prompt: { exists: false, content: "", editable: true, max_length: 8000 },
          custom_hooks: [],
          cli_hints: [],
        },
      });
    }
    if (pathname === "/api/suite/app-settings") {
      return jsonResponse({ ok: true, values: {}, ai_notes: "" });
    }
    if (pathname === "/api/usage") {
      return jsonResponse({
        supported: true,
        month: "2026-01",
        me: { total_tokens: 150, cost_usd: 0.01, token_limit: 500000, usd_limit: 10 },
        app: { total_tokens: 150, cost_usd: 0.01, token_limit: 0, usd_limit: 0, by_user: [] },
        limits: {},
      });
    }

    // Shared advisor / tutor threads
    if (pathname === "/api/advisor/threads" || pathname === "/api/tutor/threads") {
      if (method === "POST") {
        return jsonResponse({ thread: DEFAULT_ADVISOR_THREAD, id: DEFAULT_ADVISOR_THREAD.id });
      }
      return jsonResponse({ threads: [DEFAULT_ADVISOR_THREAD] });
    }
    if (/^\/api\/(?:advisor|tutor)\/threads\/[^/]+(?:\/messages)?$/.test(pathname)) {
      return jsonResponse({ thread: DEFAULT_ADVISOR_THREAD, messages: [] });
    }

    // App-specific endpoints
    switch (entryKey) {
      case "decisions": {
        if (pathname === "/api/templates") return jsonResponse({ templates: [] });
        if (pathname === "/api/decisions") return jsonResponse({ decisions: [], stats: { total: 0, decided: 0, reviewing: 0 } });
        if (pathname === "/api/profile") return jsonResponse({ profile: { display_name: "Tester", timezone: "UTC" } });
        return null;
      }

      case "habits": {
        if (pathname === "/api/dashboard") {
          return jsonResponse({
            today: "2026-01-15",
            goal_preset: "focus",
            goal_statement: "",
            metrics_config: [
              { key: "focus", label: "Focus", type: "scale_1_3", slot: "focus", options: { 1: "Low", 2: "Okay", 3: "High" }, enabled: true, lag_days: 0 },
              { key: "mood", label: "Mood", type: "scale_1_3", slot: "mood", options: { 1: "Low", 2: "Flat", 3: "Good" }, enabled: true, lag_days: 0 },
              { key: "energy", label: "Energy", type: "scale_1_3", slot: "energy", options: { 1: "Low", 2: "Steady", 3: "Wired" }, enabled: true, lag_days: 0 },
            ],
            presets: [],
            health_metrics_catalog: [],
            health_bridge_configured: false,
            profile: { display_name: "Tester", timezone: "UTC" },
            today_pulses: [],
            today_metric_values: [],
            user_tags: [],
            tag_suggestions: [],
            reminders: [],
            analytics: {
              experiments: [],
              rotate_ready: [],
              metric_series: [],
              tag_signals_by_metric: {},
              time_of_day: {},
            },
          });
        }
        if (pathname === "/api/metrics") return jsonResponse({ goal_preset: "focus", goal_statement: "", metrics: [] });
        if (pathname === "/api/facets") return jsonResponse({ facets: [] });
        if (pathname === "/api/profile") return jsonResponse({ profile: { timezone: "UTC" } });
        if (pathname === "/api/tags") return jsonResponse({ tags: [] });
        if (pathname === "/api/experiments") return jsonResponse({ experiments: [] });
        if (pathname === "/api/catalog/all") return jsonResponse({ items: [] });
        if (pathname === "/api/catalog/deal") return jsonResponse({ items: [], wrapped: false });
        if (pathname === "/api/push/settings" || pathname === "/api/push/preferences") {
          return jsonResponse(makePushSettings("habits"));
        }
        return null;
      }

      case "giving": {
        if (pathname === "/api/overview") {
          return jsonResponse({
            summary: { total_donated: 0, daf_balance: 0, annual_budget: 0, ytd_grants: 0 },
            causes: [],
            orgs: [],
            grants: [],
            contributions: [],
            slates: [],
            settings: { annual_target: 0, currency: "USD" },
            checkpoints: [],
          });
        }
        if (pathname === "/api/orgs") return jsonResponse({ orgs: [] });
        if (pathname === "/api/grants") return jsonResponse([]);
        if (pathname === "/api/contributions") return jsonResponse([]);
        if (pathname === "/api/causes") return jsonResponse({ causes: [] });
        if (pathname === "/api/slates") return jsonResponse({ slates: [] });
        if (pathname === "/api/settings") return jsonResponse({ settings: { annual_target: 0 } });
        return null;
      }

      case "health": {
        if (pathname === "/api/dashboard") {
          return jsonResponse({
            date: "2026-01-15",
            profile: { timezone: "UTC", height_cm: 175 },
            summary: {},
            today: { entries: [], vitals: [], med_events: [] },
            entries: [],
            vitals: [],
            meds: [],
            med_events: [],
            labs: [],
            interventions: [],
            protocols: [],
            nudges: [],
            weekly_reviews: [],
            streaks: {},
          });
        }
        if (pathname === "/api/entries") return jsonResponse({ entries: [] });
        if (pathname === "/api/vitals") return jsonResponse({ vitals: [] });
        if (pathname === "/api/meds") return jsonResponse({ meds: [], med_events: [] });
        if (/^\/api\/meds\/[^/]+\/response$/.test(pathname)) {
          return jsonResponse({
            med: { id: "med-1", name: "Sample Med", dose: "10 mg", schedule_slot: "morning" },
            steps: [],
            dose_eras: [],
            timing_profile: null,
          });
        }
        if (pathname === "/api/doctor-summary") {
          return jsonResponse({
            days: 90,
            window_start: "2025-10-18",
            window_end: "2026-01-15",
            profile: { timezone: "UTC", units: "us" },
            blood_pressure: {},
            weight: {},
            sleep: {},
            activity: {},
            nutrition: {},
            doctor_questions: [],
            active_medications: [],
            recent_changes: [],
            symptoms: [],
            playbook_interventions: [],
            active_experiments: [],
            recent_labs: [],
            labs_mode: "none",
            labs_abnormal_count: 0,
            labs_total_count: 0,
            markdown: "",
            flowsheet: {
              window_start: "2025-10-18",
              window_end: "2026-01-15",
              days: 90,
              daily_points: [],
              med_rails: [],
              milestones: [],
              lab_markers: [],
              lanes: { bp: false, sleep: false, weight: false, meds: false, labs: false },
            },
          });
        }
        if (pathname === "/api/labs") return jsonResponse({ labs: [] });
        if (pathname === "/api/interventions") return jsonResponse({ interventions: [] });
        if (pathname === "/api/protocols") return jsonResponse({ protocols: [] });
        if (pathname === "/api/weekly-reviews") return jsonResponse({ reviews: [] });
        if (pathname === "/api/push/settings" || pathname === "/api/push/preferences") {
          return jsonResponse(makePushSettings("health"));
        }
        if (pathname === "/api/profile") return jsonResponse({ profile: { timezone: "UTC" } });
        return null;
      }

      case "language": {
        const profile = {
          id: "prof-es",
          language_code: "es",
          language_name: "Spanish",
          cefr_level: "B1",
          daily_goal: 15,
          is_active: true,
        };
        if (pathname === "/api/profiles") return jsonResponse({ profiles: [profile], active_profile_id: profile.id });
        if (pathname === "/api/review/queue") return jsonResponse({ cards: [], due_count: 0, stats: { due: 0, reviewed_today: 0, streak_days: 0 } });
        if (pathname === "/api/cards") return jsonResponse({ cards: [], total: 0 });
        if (pathname === "/api/speak/drills") return jsonResponse({ drills: [], trouble_spots: [] });
        if (pathname === "/api/videos") return jsonResponse({ videos: [] });
        if (pathname === "/api/preferences") return jsonResponse({ preferences: {} });
        return null;
      }

      case "learn": {
        if (pathname === "/api/domains") {
          return jsonResponse({
            domains: [{ id: "dom-1", slug: "physics", name: "Physics", lesson_count: 1 }],
          });
        }
        if (pathname === "/api/lessons") {
          return jsonResponse({
            lessons: [{ id: "les-1", title: "Wave Mechanics", domain_id: "dom-1", status: "ready", summary: "Intro" }],
          });
        }
        if (pathname === "/api/review/queue") return jsonResponse({ cards: [], due_count: 0, stats: { due: 0, reviewed_today: 0 } });
        if (pathname === "/api/review/insights") {
          return jsonResponse({
            tz: "UTC",
            leech_threshold: 3,
            forecast: [],
            recall_30d: { total: 0, recalled: 0, rate_pct: null },
            median_stability_days: 0,
            leitner_boxes: { "1": 0, "2": 0, "3": 0, "4": 0, "5": 0 },
            counts: {
              total: 0,
              active: 0,
              due_now: 0,
              needs_care: 0,
              mature: 0,
              paused: 0,
              new: 0,
              learning: 0,
              review: 0,
            },
          });
        }
        if (pathname === "/api/cards") return jsonResponse({ cards: [] });
        if (pathname === "/api/atlas") return jsonResponse({ concepts: [], edges: [], domains: [] });
        if (pathname === "/api/shelf") return jsonResponse({ items: [] });
        if (pathname === "/api/recommendations") return jsonResponse({ recommendations: [] });
        if (pathname === "/api/shares/inbox") return jsonResponse({ shares: [], unread_count: 0 });
        if (pathname === "/api/preferences") return jsonResponse({ preferences: {} });
        return null;
      }

      case "picks": {
        if (pathname === "/api/library") return jsonResponse({ items: [], counts: { book: 0, movie: 0 }, total: 0 });
        if (pathname === "/api/taste") return jsonResponse({ profile: {}, notes: [], summary: "" });
        if (pathname === "/api/trails") return jsonResponse({ trails: [] });
        if (pathname === "/api/sync/status") return jsonResponse({ enabled: false, pending: 0, connected: false });
        return null;
      }

      case "portfolio": {
        if (pathname === "/api/portfolio/overview") {
          return jsonResponse({
            pricing_mode: "statement",
            total_value: 0,
            total_value_usd: 0,
            core_value_usd: 0,
            legacy_value_usd: 0,
            legacy_pct_of_total: 0,
            legacy_handling_mode: "carve_out",
            legacy_summary: null,
            live_delta_usd: 0,
            live_priced_count: 0,
            total_quoted_eligible: 0,
            total_cost_basis_usd: 0,
            total_unrealized_gain_usd: 0,
            allocation_base_usd: 0,
            drift_count: 0,
            accounts: [],
            holdings: [],
            allocations: [],
            leaf_allocations: [],
            tax_buckets: [],
            target_buckets: [],
            guardrails: [],
            callouts: [],
            sector_exposure: [],
            total_sector_exposure: [],
            timeline: [],
            targets: [],
            policy: {
              drift_abs_threshold_pct: 5,
              drift_rel_threshold_pct: 25,
              outside_assets: [],
            },
            snapshots: [],
            rebalance_plans: [],
            scenarios: [],
            summary: { total_value: 0, cash_value: 0, drift_max: 0 },
          });
        }
        if (pathname === "/api/accounts") return jsonResponse({ accounts: [] });
        if (pathname === "/api/targets") return jsonResponse({ targets: [] });
        if (pathname === "/api/policy") return jsonResponse({ policy: {} });
        if (pathname === "/api/snapshots") return jsonResponse({ snapshots: [] });
        if (pathname === "/api/imports") return jsonResponse({ imports: [] });
        if (pathname === "/api/classifications") return jsonResponse({ classifications: [] });
        if (pathname === "/api/rebalance/plans") return jsonResponse({ plans: [] });
        if (pathname === "/api/whatif/scenarios") return jsonResponse({ scenarios: [] });
        if (pathname === "/api/chat/attachments") return jsonResponse({ attachments: [] });
        return null;
      }

      case "radar": {
        if (pathname === "/api/preferences") {
          return jsonResponse({
            preferences: { home_city: "San Francisco", home_lat: 37.7749, home_lng: -122.4194, radius_miles: 15 },
          });
        }
        if (pathname === "/api/facets") return jsonResponse({ neighborhoods: [], cuisines: [], tags: [], categories: [] });
        if (pathname === "/api/places") return jsonResponse({ places: [], total: 0 });
        if (pathname === "/api/events") return jsonResponse({ events: [], total: 0 });
        if (pathname === "/api/now") return jsonResponse({ places: [], events: [], highlights: [] });
        if (pathname === "/api/discover/history") return jsonResponse({ history: [], sessions: [] });
        if (pathname === "/api/taste") return jsonResponse({ taste: {}, notes: [] });
        if (pathname === "/api/push/settings" || pathname === "/api/push/preferences") {
          return jsonResponse(makePushSettings("radar"));
        }
        return null;
      }

      case "schedule": {
        if (pathname === "/api/board") {
          return jsonResponse({
            today: "2026-01-15",
            days: [
              {
                date: "2026-01-15",
                capacity_minutes: 240,
                capacity_mins: 240,
                capacity: {
                  usable_mins: 240,
                  is_off: false,
                  anchors: [],
                  note: "",
                },
                tasks: [],
                notes: "",
                summary: {
                  planned_mins: 0,
                  capacity_mins: 240,
                  load_pct: 0,
                  over_by_mins: 0,
                  status: "ok",
                  done_count: 0,
                  total_count: 0,
                },
              },
            ],
            inbox: [],
            someday: [],
            done: [],
            tags: [],
            presets: [],
            profile: { default_capacity_minutes: 240, timezone: "UTC" },
          });
        }
        if (pathname === "/api/plan/active") return jsonResponse({ session: null });
        if (pathname === "/api/plan/sessions") {
          return jsonResponse({
            session: {
              id: "plan-smoke-1",
              current_step: 1,
              horizon_start: "2026-01-15",
              horizon_days: 3,
              brain_dump: "",
              state: { tasks: [], day_overrides: {}, day_hints: [] },
            },
          });
        }
        if (pathname === "/api/presets") return jsonResponse({ presets: [] });
        if (pathname === "/api/profile") return jsonResponse({ profile: { default_capacity_minutes: 240 } });
        return null;
      }

      case "spending": {
        if (pathname === "/api/overview") {
          return jsonResponse({
            summary: { total_spend: 0, total_income: 0, net: 0, transaction_count: 0, uncategorized_count: 0 },
            by_category: [],
            by_month: [],
            by_account: [],
            categories: [],
            accounts: [],
            triage_items: [],
            settings: { currency: "USD" },
          });
        }
        if (pathname === "/api/transactions") return jsonResponse({ transactions: [], total: 0 });
        if (pathname === "/api/categories") return jsonResponse({ categories: [] });
        if (pathname === "/api/accounts") return jsonResponse({ accounts: [] });
        if (pathname === "/api/rules") return jsonResponse({ rules: [] });
        if (pathname === "/api/imports") return jsonResponse({ imports: [] });
        if (pathname === "/api/settings") return jsonResponse({ settings: { currency: "USD" } });
        if (pathname === "/api/portfolio-context") return jsonResponse({ configured: false, available: false });
        if (pathname === "/api/categorize/unknowns") return jsonResponse({ unknowns: [], suggestions: [] });
        return null;
      }

      case "study": {
        if (pathname === "/api/topics") {
          return jsonResponse({
            topics: [
              {
                id: "topic-1",
                title: "Linear Algebra",
                study_level: "college",
                updated_at: "2026-01-15T00:00:00Z",
              },
            ],
          });
        }
        if (pathname === "/api/topics/topic-1") {
          return jsonResponse({
            topic: { id: "topic-1", title: "Linear Algebra", study_level: "college" },
            turns: [],
            artifacts: [],
            uploads: [],
            artifact_token: "tok-smoke",
          });
        }
        if (pathname === "/api/usage/summary") {
          return jsonResponse({ usage: { input_tokens: 100, output_tokens: 50, estimated_cost_usd: 0.01 }, members: [] });
        }
        return null;
      }

      case "travel": {
        if (pathname === "/api/trips") {
          return jsonResponse({
            trips: [
              {
                id: "trip-1",
                title: "Kyoto Spring",
                current_stage: "discover",
                updated_at: "2026-01-15T00:00:00Z",
              },
            ],
          });
        }
        if (pathname === "/api/trips/trip-1") {
          return jsonResponse({
            trip: {
              id: "trip-1",
              title: "Kyoto Spring",
              current_stage: "discover",
              start_date: "2026-04-01",
              end_date: "2026-04-07",
            },
            turns: [],
            artifacts: [],
            decisions: [],
            legs: [],
            schedule_items: [],
            uploads: [],
            members: [TEST_USER],
            pending_plan_updates: [],
          });
        }
        if (pathname === "/api/trips/trip-1/schedule") {
          return jsonResponse({ days: [], items: [], legs: [], bookings: [] });
        }
        if (pathname === "/api/usage/summary") {
          return jsonResponse({ usage: { input_tokens: 100, output_tokens: 50, estimated_cost_usd: 0.01 }, members: [] });
        }
        return null;
      }

      case "travel-plan": {
        if (pathname === "/api/plan/index") {
          return jsonResponse({
            trips: [
              {
                id: "trip-1",
                title: "Kyoto Spring",
                start_date: "2026-04-01",
                end_date: "2026-04-07",
                destination: "Kyoto, Japan",
              },
            ],
          });
        }
        if (pathname === "/api/trips/trip-1/plan") {
          return jsonResponse({
            trip: {
              id: "trip-1",
              title: "Kyoto Spring",
              start_date: "2026-04-01",
              end_date: "2026-04-07",
            },
            days: [],
            legs: [],
            bookings: [],
            checklist: [],
            contacts: [],
            offline_uploads: [],
          });
        }
        return null;
      }

      case "portal-index": {
        if (pathname === "/api/status") {
          return jsonResponse({
            vm_status: "RUNNING",
            status: "RUNNING",
            state: "RUNNING",
            apps_ready: true,
            apps: {
              radar: { healthy: true },
              health: { healthy: true },
            },
          });
        }
        return null;
      }

      case "portal-admin": {
        if (pathname === "/api/status") {
          return jsonResponse({
            vm_status: "RUNNING",
            status: "RUNNING",
            state: "RUNNING",
            apps_ready: true,
            apps: {
              radar: { healthy: true },
              health: { healthy: true },
            },
          });
        }
        if (pathname === "/api/admin/config") {
          return jsonResponse({
            super_admins: [TEST_USER.email],
            admins: [TEST_USER.email],
            apps: {
              radar: {
                key: "radar",
                name: "Radar",
                description: "Places & events radar",
                url: "https://radar.example.test",
                health_url: "https://radar.example.test/healthz",
                admins: [TEST_USER.email],
                members: [],
                limits: {
                  member_monthly_token_limit: 0,
                  member_monthly_usd_limit: 0,
                  app_monthly_token_limit: 0,
                  app_monthly_usd_limit: 0,
                },
                model_defaults: {
                  admin_chat: "",
                  admin_heavy: "",
                  member_chat: "",
                  member_heavy: "",
                },
              },
            },
            catalog_apps: PORTAL_ACCENTS,
          });
        }
        return null;
      }

      case "portal-feedback": {
        if (pathname === "/api/admin/feedback") {
          return jsonResponse({
            items: [
              {
                id: "fb-1",
                app_key: "radar",
                category: "ux",
                trigger: "user_request",
                severity: "medium",
                status: "new",
                title: "Sample smoke feedback item",
                detail: "Sample detail",
                user_context: "",
                suggested_fix: "",
                admin_notes: "",
                created_at: "2026-01-15T00:00:00Z",
              },
            ],
            counts: { open: 1, new: 1, total: 1, by_status: { new: 1 }, open_by_app: { radar: 1 } },
            app_names: { radar: "Radar", health: "Health Tracker" },
            accents: PORTAL_ACCENTS,
          });
        }
        return null;
      }

      default:
        return null;
    }
  };
}

/**
 * All 17 HTML entrypoints in the Personal Toolbox monorepo.
 */
export const ENTRYPOINTS = [
  {
    key: "decisions",
    name: "Decisions",
    kind: "app",
    htmlPath: "apps/decisions/app/static/index.html",
    entryJs: "apps/decisions/app/static/app.js",
    url: "https://decisions.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "habits",
    name: "Habits",
    kind: "app",
    htmlPath: "apps/habits/app/static/index.html",
    entryJs: "apps/habits/app/static/app.js",
    url: "https://habits.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "giving",
    name: "Giving Planner",
    kind: "app",
    htmlPath: "apps/giving-planner/app/static/index.html",
    entryJs: "apps/giving-planner/app/static/app.js",
    url: "https://giving.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "health",
    name: "Health Tracker",
    kind: "app",
    htmlPath: "apps/health-tracker/app/static/index.html",
    entryJs: "apps/health-tracker/app/static/app.js",
    url: "https://health.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "language",
    name: "Language Lab",
    kind: "app",
    htmlPath: "apps/language-lab/app/static/index.html",
    entryJs: "apps/language-lab/app/static/app.js",
    url: "https://language.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "learn",
    name: "Learn",
    kind: "app",
    htmlPath: "apps/learn/app/static/index.html",
    entryJs: "apps/learn/app/static/app.js",
    url: "https://learn.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "picks",
    name: "Picks",
    kind: "app",
    htmlPath: "apps/picks/app/static/index.html",
    entryJs: "apps/picks/app/static/app.js",
    url: "https://picks.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "portfolio",
    name: "Portfolio Planner",
    kind: "app",
    htmlPath: "apps/portfolio-planner/app/static/index.html",
    entryJs: "apps/portfolio-planner/app/static/app.js",
    url: "https://portfolio.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "radar",
    name: "Radar",
    kind: "app",
    htmlPath: "apps/radar/app/static/index.html",
    entryJs: "apps/radar/app/static/app.js",
    url: "https://radar.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "schedule",
    name: "Schedule",
    kind: "app",
    htmlPath: "apps/schedule/app/static/index.html",
    entryJs: "apps/schedule/app/static/app.js",
    url: "https://schedule.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "spending",
    name: "Spending Tracker",
    kind: "app",
    htmlPath: "apps/spending-tracker/app/static/index.html",
    entryJs: "apps/spending-tracker/app/static/app.js",
    url: "https://spending.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "study",
    name: "Study Studio",
    kind: "studio",
    htmlPath: "apps/study-studio/app/static/index.html",
    entryJs: "apps/study-studio/app/static/app.js",
    url: "https://study.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "travel",
    name: "Travel Planner",
    kind: "studio",
    htmlPath: "apps/travel-planner/app/static/index.html",
    entryJs: "apps/travel-planner/app/static/app.js",
    url: "https://travel.example.test/",
    authGateId: "auth-view",
    appShellId: "app-shell",
    hasSuiteMenu: true,
    hasGis: true,
  },
  {
    key: "travel-plan",
    name: "Travel Pocket Plan",
    kind: "plan",
    htmlPath: "apps/travel-planner/app/static/plan.html",
    entryJs: "apps/travel-planner/app/static/plan.js",
    url: "https://travel.example.test/plan",
    authGateId: null,
    appShellId: "plan-root",
    hasSuiteMenu: false,
    hasGis: false,
  },
  {
    key: "portal-index",
    name: "Wake Portal",
    kind: "portal",
    htmlPath: "portal/static/index.html",
    entryJs: "portal/static/app.js",
    url: "https://hub.example.test/",
    authGateId: "signin-view",
    appShellId: "chooser-view",
    hasSuiteMenu: false,
    hasGis: true,
  },
  {
    key: "portal-admin",
    name: "Wake Portal Admin",
    kind: "portal",
    htmlPath: "portal/static/admin.html",
    entryJs: "portal/static/admin.js",
    url: "https://hub.example.test/admin",
    authGateId: "signin-view",
    appShellId: "admin-view",
    hasSuiteMenu: false,
    hasGis: true,
  },
  {
    key: "portal-feedback",
    name: "Wake Portal Feedback",
    kind: "portal",
    htmlPath: "portal/static/feedback.html",
    entryJs: "portal/static/feedback.js",
    url: "https://hub.example.test/feedback",
    authGateId: "signin-view",
    appShellId: "feedback-view",
    hasSuiteMenu: false,
    hasGis: true,
  },
];
