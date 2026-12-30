/**
 * Native Node ESM loader hook (`node:module` `registerHooks()` / `register()`)
 * resolving Personal Toolbox browser import-map specifiers (`"toolbox-ui"`,
 * `"toolbox-ui/*"`, `"/_toolbox/ui/v/<hash>/*"`, `"/static/v/<hash>/*"`)
 * directly to source files on disk with zero regex or VM string stripping.
 *
 * Also propagates `?tb_run=<id>` across repo-local imports so each smoke test
 * executes a fresh, isolated ESM module graph against its own `happy-dom` Window.
 */

import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const LOADER_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(LOADER_DIR, "..", "..");
const UI_STATIC_DIR = path.join(
  REPO_ROOT,
  "packages",
  "toolbox-core",
  "toolbox_core",
  "ui",
  "static",
);
const APPS_DIR = path.join(REPO_ROOT, "apps");
const PORTAL_STATIC_DIR = path.join(REPO_ROOT, "portal", "static");

const VERSIONED_UI_RE = /^\/_toolbox\/ui\/v\/[^/]+\/(.+)$/;
const UNVERSIONED_UI_RE = /^\/_toolbox\/ui\/(.+)$/;
const VERSIONED_STATIC_RE = /^\/static\/v\/[^/]+\/(.+)$/;
const UNVERSIONED_STATIC_RE = /^\/static\/(.+)$/;

const CLASSIC_SW_FILES = new Set(["sw-runtime.js", "sw-extra.js"]);
const _sourceCache = new Map();

function readSourceSyncCached(filePath) {
  let src = _sourceCache.get(filePath);
  if (src === undefined) {
    src = readFileSync(filePath, "utf8");
    _sourceCache.set(filePath, src);
  }
  return src;
}

async function readSourceAsyncCached(filePath) {
  let src = _sourceCache.get(filePath);
  if (src === undefined) {
    src = await readFile(filePath, "utf8");
    _sourceCache.set(filePath, src);
  }
  return src;
}

function isInsideDir(targetPath, baseDir) {
  const rel = path.relative(baseDir, targetPath);
  return rel !== "" && !rel.startsWith("..") && !path.isAbsolute(rel);
}

function isRepoFrontendModule(filePath) {
  if (!filePath.endsWith(".js")) return false;
  if (CLASSIC_SW_FILES.has(path.basename(filePath))) return false;
  return (
    isInsideDir(filePath, UI_STATIC_DIR) ||
    isInsideDir(filePath, PORTAL_STATIC_DIR) ||
    isInsideDir(filePath, APPS_DIR)
  );
}

function inferAppStaticRoot(parentURL) {
  if (!parentURL || !parentURL.startsWith("file://")) return null;
  const parentPath = fileURLToPath(parentURL);
  if (isInsideDir(parentPath, PORTAL_STATIC_DIR)) {
    return PORTAL_STATIC_DIR;
  }
  if (isInsideDir(parentPath, APPS_DIR)) {
    const rel = path.relative(APPS_DIR, parentPath);
    const appName = rel.split(path.sep)[0];
    if (appName) {
      return path.join(APPS_DIR, appName, "app", "static");
    }
  }
  return null;
}

function extractTbRun(rawUrl) {
  if (!rawUrl) return "";
  try {
    return new URL(rawUrl).searchParams.get("tb_run") || "";
  } catch {
    return "";
  }
}

function splitSpecifier(specifier) {
  const qIdx = specifier.indexOf("?");
  if (qIdx === -1) return { bare: specifier, search: "" };
  return { bare: specifier.slice(0, qIdx), search: specifier.slice(qIdx) };
}

function buildModuleUrl(filePath, explicitSearch, inheritedTbRun) {
  const url = pathToFileURL(filePath);
  if (explicitSearch) {
    url.search = explicitSearch;
  }
  if (inheritedTbRun && !url.searchParams.has("tb_run")) {
    url.searchParams.set("tb_run", inheritedTbRun);
  }
  return url.href;
}

function resolveToolboxTarget(specifier, context) {
  const inheritedTbRun = extractTbRun(context.parentURL);
  const { bare, search } = splitSpecifier(specifier);

  // 1. Browser import-map bare specifiers: "toolbox-ui" & "toolbox-ui/*"
  if (bare === "toolbox-ui") {
    const target = path.join(UI_STATIC_DIR, "ui.js");
    return {
      url: buildModuleUrl(target, search, inheritedTbRun),
      format: "module",
      shortCircuit: true,
    };
  }
  if (bare.startsWith("toolbox-ui/")) {
    const subpath = bare.slice("toolbox-ui/".length);
    const target = path.resolve(UI_STATIC_DIR, subpath);
    if (!isInsideDir(target, UI_STATIC_DIR)) {
      throw new Error(`toolbox-ui specifier escapes UI static dir: ${specifier}`);
    }
    return {
      url: buildModuleUrl(target, search, inheritedTbRun),
      format: "module",
      shortCircuit: true,
    };
  }

  // 2. Shared UI URL specifiers: /_toolbox/ui/v/<hash>/* & /_toolbox/ui/*
  const uiMatch = VERSIONED_UI_RE.exec(bare) || UNVERSIONED_UI_RE.exec(bare);
  if (uiMatch) {
    const target = path.resolve(UI_STATIC_DIR, uiMatch[1]);
    if (!isInsideDir(target, UI_STATIC_DIR)) {
      throw new Error(`/_toolbox/ui specifier escapes UI static dir: ${specifier}`);
    }
    return {
      url: buildModuleUrl(target, search, inheritedTbRun),
      format: "module",
      shortCircuit: true,
    };
  }

  // 3. App/Portal static URL specifiers: /static/v/<hash>/* & /static/*
  const staticMatch = VERSIONED_STATIC_RE.exec(bare) || UNVERSIONED_STATIC_RE.exec(bare);
  if (staticMatch) {
    const staticRoot = inferAppStaticRoot(context.parentURL);
    if (!staticRoot) {
      throw new Error(`Cannot resolve static specifier without app parent: ${specifier}`);
    }
    const target = path.resolve(staticRoot, staticMatch[1]);
    if (!isInsideDir(target, staticRoot)) {
      throw new Error(`Static specifier escapes app static dir: ${specifier}`);
    }
    return {
      url: buildModuleUrl(target, search, inheritedTbRun),
      format: "module",
      shortCircuit: true,
    };
  }

  // 4. Direct file:// imports into repo frontend ESM modules (with optional ?tb_run)
  if (bare.startsWith("file://")) {
    const target = fileURLToPath(bare);
    if (isRepoFrontendModule(target)) {
      return {
        url: buildModuleUrl(target, search, inheritedTbRun),
        format: "module",
        shortCircuit: true,
      };
    }
  }

  // 5. Relative imports inside repo frontend modules — propagate ?tb_run for graph isolation
  if ((bare.startsWith("./") || bare.startsWith("../")) && context.parentURL?.startsWith("file://")) {
    const parentFile = fileURLToPath(context.parentURL);
    const target = path.resolve(path.dirname(parentFile), bare);
    if (isRepoFrontendModule(target)) {
      return {
        url: buildModuleUrl(target, search, inheritedTbRun),
        format: "module",
        shortCircuit: true,
      };
    }
  }

  return null;
}

function getRepoModuleFilePath(url) {
  if (!url.startsWith("file://")) return null;
  const parsed = new URL(url);
  parsed.search = "";
  parsed.hash = "";
  const filePath = fileURLToPath(parsed);
  return isRepoFrontendModule(filePath) ? filePath : null;
}

// Synchronous hooks for Node 22.15+ / 26 `module.registerHooks()` (zero worker overhead & zero deprecation warnings)
export function resolveSync(specifier, context, nextResolve) {
  const hit = resolveToolboxTarget(specifier, context);
  if (hit) return hit;
  return nextResolve(specifier, context);
}

export function loadSync(url, context, nextLoad) {
  const filePath = getRepoModuleFilePath(url);
  if (filePath) {
    return {
      format: "module",
      source: readSourceSyncCached(filePath),
      shortCircuit: true,
    };
  }
  return nextLoad(url, context);
}

// Async hooks for Node 22.0–22.14 `module.register()` fallback
export async function resolve(specifier, context, nextResolve) {
  const hit = resolveToolboxTarget(specifier, context);
  if (hit) return hit;
  return nextResolve(specifier, context);
}

export async function load(url, context, nextLoad) {
  const filePath = getRepoModuleFilePath(url);
  if (filePath) {
    return {
      format: "module",
      source: await readSourceAsyncCached(filePath),
      shortCircuit: true,
    };
  }
  return nextLoad(url, context);
}
