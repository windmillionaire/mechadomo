/**
 * Layer 1 Runtime Frontend Boot Smoke Suite — ALL 17 HTML Entrypoints.
 *
 * Boots all 13 bundled apps' `index.html`, `apps/travel-planner/app/static/plan.html`,
 * and `portal/static/{index,admin,feedback}.html` using the native Node import-map
 * loader + `happy-dom` in BOTH:
 *   1. Unauthenticated mode (verifying auth gate visibility & GIS light/dark theme switching)
 *   2. Authenticated mode (verifying bootstrap load, suite switcher population, main shell visibility, and zero runtime errors)
 */

import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";

import {
  ENTRYPOINTS,
  buildEntryFetchHandler,
  makeBootData,
} from "./app_fixtures.mjs";
import { REPO_ROOT, createAppDomEnv } from "./dom_env.mjs";
import { resolveSync } from "./toolbox_loader.mjs";

test("entrypoint catalog covers all 17 HTML entrypoints", () => {
  assert.equal(ENTRYPOINTS.length, 17);
});

test("toolbox_loader resolves toolbox-ui, toolbox-ui/*, /_toolbox/ui/v/<hash>/*, and /static/v/<hash>/*", async () => {
  const radarAppUrl = `${pathToFileURL(path.join(REPO_ROOT, "apps/radar/app/static/app.js")).href}?tb_run=999`;
  const noopNext = () => {
    throw new Error("should have short-circuited");
  };

  const uiBare = resolveSync("toolbox-ui", { parentURL: radarAppUrl }, noopNext);
  assert.match(uiBare.url, /toolbox_core\/ui\/static\/ui\.js\?tb_run=999$/);

  const uiSub = resolveSync("toolbox-ui/advisor.js", { parentURL: radarAppUrl }, noopNext);
  assert.match(uiSub.url, /toolbox_core\/ui\/static\/advisor\.js\?tb_run=999$/);

  const uiVersioned = resolveSync("/_toolbox/ui/v/abc12345/url.js", { parentURL: radarAppUrl }, noopNext);
  assert.match(uiVersioned.url, /toolbox_core\/ui\/static\/url\.js\?tb_run=999$/);

  const staticVersioned = resolveSync("/static/v/deadbeef/js/state.js", { parentURL: radarAppUrl }, noopNext);
  assert.match(staticVersioned.url, /apps\/radar\/app\/static\/js\/state\.js\?tb_run=999$/);

  // Also verify live ESM import of versioned URL specifier works end-to-end
  const urlMod = await import("/_toolbox/ui/v/smoke000/url.js");
  assert.equal(typeof urlMod.safeHttpUrl, "function");
  assert.equal(urlMod.safeHttpUrl("https://example.com/ok"), "https://example.com/ok");
  assert.equal(urlMod.safeHttpUrl("javascript:alert(1)"), "");
});

for (const entry of ENTRYPOINTS) {
  test(`unauthenticated boot: ${entry.key} (${entry.htmlPath})`, async () => {
    const env = createAppDomEnv({
      htmlPath: entry.htmlPath,
      url: entry.url,
      bootData: makeBootData(entry.key, entry.name),
      darkMode: false,
      fetchHandler: buildEntryFetchHandler(entry.key, { authenticated: false }),
    });

    try {
      await env.importEntry(entry.entryJs);
      await env.settle(5);
      env.assertNoErrors(`${entry.key} unauthenticated boot`);

      if (entry.authGateId) {
        const authGate = env.document.getElementById(entry.authGateId);
        assert.ok(authGate, `${entry.key}: missing #${entry.authGateId}`);
        assert.equal(authGate.hidden, false, `${entry.key}: #${entry.authGateId} must be visible when unauthenticated`);

        if (entry.appShellId) {
          const shell = env.document.getElementById(entry.appShellId);
          assert.ok(shell, `${entry.key}: missing #${entry.appShellId}`);
          assert.equal(shell.hidden, true, `${entry.key}: #${entry.appShellId} must be hidden when unauthenticated`);
        }
      } else {
        // Standalone offline pocket plan page (plan.html) shows fallback/sign-in state cleanly
        const root = env.document.getElementById("plan-root") || env.document.querySelector("main");
        assert.ok(root, `${entry.key}: must render main container when unauthenticated`);
        assert.ok(
          (root.textContent || "").trim().length > 0,
          `${entry.key}: must render non-empty unauthenticated/offline fallback content`,
        );
      }

      if (entry.hasGis) {
        assert.ok(
          env.gisRenderCalls.length >= 1,
          `${entry.key}: Google Identity Services renderButton must be invoked on unauthenticated boot`,
        );
        assert.equal(
          env.gisRenderCalls.at(-1).options.theme,
          "outline",
          `${entry.key}: GIS button theme must be "outline" in light mode`,
        );

        // Live-switch prefers-color-scheme: dark -> GIS must re-render with "filled_black"
        const countBefore = env.gisRenderCalls.length;
        env.setDarkMode(true);
        await env.settle(3);
        assert.ok(
          env.gisRenderCalls.length > countBefore,
          `${entry.key}: GIS renderButton must re-render when prefers-color-scheme switches to dark`,
        );
        assert.equal(
          env.gisRenderCalls.at(-1).options.theme,
          "filled_black",
          `${entry.key}: GIS button theme must switch to "filled_black" in dark mode`,
        );
      }

      env.assertNoErrors(`${entry.key} unauthenticated post-theme-switch`);
    } finally {
      await env.cleanup();
    }
  });

  test(`authenticated boot: ${entry.key} (${entry.htmlPath})`, async () => {
    const env = createAppDomEnv({
      htmlPath: entry.htmlPath,
      url: entry.url,
      bootData: makeBootData(entry.key, entry.name),
      darkMode: false,
      fetchHandler: buildEntryFetchHandler(entry.key, { authenticated: true }),
    });

    try {
      await env.importEntry(entry.entryJs);
      await env.settle(6);
      env.assertNoErrors(`${entry.key} authenticated boot`);

      if (entry.authGateId) {
        const authGate = env.document.getElementById(entry.authGateId);
        assert.ok(authGate, `${entry.key}: missing #${entry.authGateId}`);
        assert.equal(authGate.hidden, true, `${entry.key}: #${entry.authGateId} must be hidden when authenticated`);
      }

      if (entry.appShellId) {
        const shell = env.document.getElementById(entry.appShellId) || env.document.querySelector("main");
        assert.ok(shell, `${entry.key}: missing #${entry.appShellId}`);
        assert.equal(shell.hidden, false, `${entry.key}: #${entry.appShellId} must be visible when authenticated`);
      }

      if (entry.hasSuiteMenu) {
        const suiteMenu = env.document.querySelector("tb-suite-menu");
        assert.ok(suiteMenu, `${entry.key}: missing <tb-suite-menu>`);
        const tiles = suiteMenu.querySelectorAll(".suite-tile");
        assert.ok(
          tiles.length >= 2,
          `${entry.key}: <tb-suite-menu> must populate suite tiles from bootstrap (got ${tiles.length})`,
        );
        const currentTile = suiteMenu.querySelector('.suite-tile[aria-current="page"]');
        assert.ok(currentTile || tiles.length >= 2, `${entry.key}: suite menu tiles rendered`);
        if (entry.kind === "app") {
          const settingsBtn = suiteMenu.querySelector("#suite-settings-btn");
          assert.ok(settingsBtn, `${entry.key}: <tb-suite-menu> must render canonical #suite-settings-btn`);
          const settingsModal = env.document.querySelector("tb-settings-modal");
          assert.ok(settingsModal, `${entry.key}: missing <tb-settings-modal> in DOM`);
          settingsBtn.click();
          await env.settle(4, { flushShortTimers: false });
          const dlg = settingsModal.querySelector("dialog#tb-settings-dialog");
          assert.ok(dlg && dlg.open, `${entry.key}: clicking Settings must open #tb-settings-dialog`);
          dlg.close();
          await env.settle(2, { flushShortTimers: false });
        }
      }

      if (entry.key === "portal-index") {
        const appCards = env.document.querySelectorAll("#app-list a, #app-list button, #app-list .app-card");
        assert.ok(appCards.length >= 1, "portal-index must render chooser app entries");
      } else if (entry.key === "travel-plan") {
        const mainText = (env.document.body.textContent || "").trim();
        assert.ok(mainText.includes("Kyoto Spring"), "travel-plan must render indexed trip title");
      }

      // Exercise primary tab switches (when present) and verify zero errors
      if (entry.kind === "app") {
        const tabs = Array.from(
          env.document.querySelectorAll('button[role="tab"], .tab-btn[data-tab], nav.tabs button[data-tab]'),
        ).filter((btn) => !btn.disabled && !btn.hidden);
        for (const tabBtn of tabs.slice(0, 3)) {
          tabBtn.click();
          await env.settle(2, { flushShortTimers: false });
        }
      }

      env.assertNoErrors(`${entry.key} authenticated assertions`);
    } finally {
      await env.cleanup();
    }
  });
}
