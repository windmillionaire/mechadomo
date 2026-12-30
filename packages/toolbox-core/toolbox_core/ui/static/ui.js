/* Personal Toolbox Shared UI Chassis — Convenience Barrel & Custom Element Registration */

export * from "./icons.js";
export * from "./motion.js";
export * from "./suite.js";
export * from "./tz.js";
export * from "./push.js";
export * from "./share.js";
export * from "./settings.js";
export * from "./dialog.js";
export * from "./toast.js";
export * from "./autofill.js";
export * from "./advisor.js";
export * from "./markdown.js";
export * from "./url.js";
export * from "./auth.js";
export * from "./offline_queue.js";

import { registerAutofillModalElement } from "./autofill.js";
import { installCommandPolyfill } from "./dialog.js";
import { registerIconElement } from "./icons.js";
import { initViewportSync } from "./motion.js";
import { watchToolboxServiceWorkerUpdates } from "./offline_queue.js";
import { registerSettingsModalElement } from "./settings.js";
import { registerSuiteMenuElement } from "./suite.js";
import { registerToastHostElement } from "./toast.js";

/**
 * Register all shared Toolbox Light-DOM Custom Elements, command invoker polyfill,
 * visual-viewport keyboard sync, and passive Service Worker update prompt.
 * @returns {void}
 */
export function initToolboxUI() {
  registerIconElement();
  registerSuiteMenuElement();
  registerSettingsModalElement();
  registerToastHostElement();
  registerAutofillModalElement();
  installCommandPolyfill();
  initViewportSync();
  watchToolboxServiceWorkerUpdates();
}

initToolboxUI();
