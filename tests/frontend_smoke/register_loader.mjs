/**
 * Registers the native Node ESM import-map loader hook for Personal Toolbox
 * frontend smoke tests (`node --test --import ./tests/frontend_smoke/register_loader.mjs ...`).
 */

import moduleApi from "node:module";

import { loadSync, resolveSync } from "./toolbox_loader.mjs";

const GUARD = Symbol.for("personal_toolbox.frontend_smoke_loader_registered");

if (!globalThis[GUARD]) {
  globalThis[GUARD] = true;
  if (typeof moduleApi.registerHooks === "function") {
    moduleApi.registerHooks({
      resolve: resolveSync,
      load: loadSync,
    });
  } else {
    moduleApi.register(new URL("./toolbox_loader.mjs", import.meta.url));
  }
}
