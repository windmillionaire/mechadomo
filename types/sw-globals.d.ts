// Ambient Service Worker global declarations for `tsc -p tsconfig.sw.json`.
// Excluded from FastAPI static mounts and production bundles.

interface ToolboxSwFetchHelpers {
  cfg: ToolboxSwConfig;
  fetchWithTimeout(request: RequestInfo | URL, timeoutMs?: number): Promise<Response>;
  isOriginUnavailable(resp: Response | null | undefined): boolean;
}

interface ToolboxSwConfig {
  appKey?: string;
  shellCache?: string;
  dataCache?: string;
  uiPrefix?: string;
  staticPrefix?: string;
  appStaticHash?: string;
  uiAssets?: string[];
  extraPrecache?: string[];
  cacheableApiPaths?: string[];
  extraKeepCaches?: string[];
  offlineHeader?: string;
  offlineMessage?: string;
  shellTimeoutMs?: number;
  apiTimeoutMs?: number;
  autoSkipWaiting?: boolean;
  extraFetchHandler?:
    | ((event: FetchEvent, helpers: ToolboxSwFetchHelpers) => boolean | void)
    | null;
  onPushSubscriptionChange?: ((event: PushSubscriptionChangeEvent) => Promise<void> | void) | null;
  [key: string]: any;
}

interface PushSubscriptionChangeEvent extends ExtendableEvent {
  readonly oldSubscription?: PushSubscription | null;
  readonly newSubscription?: PushSubscription | null;
}

interface ToolboxSwRuntime {
  init(config?: ToolboxSwConfig): void;
  fetchWithTimeout(request: RequestInfo | URL, timeoutMs?: number): Promise<Response>;
  isOriginUnavailable(resp: Response | null | undefined): boolean;
  clearUserCaches(dataCache: string, appKey?: string): Promise<void>;
}

declare const SHELL_CACHE: string;
declare const DATA_CACHE: string;
declare var __TOOLBOX_SW__: ToolboxSwConfig;
declare var __TOOLBOX_SW_INITIALIZED__: boolean | undefined;
declare var toolboxSw: ToolboxSwRuntime;

interface NotificationOptions {
  renotify?: boolean;
}

interface ServiceWorkerGlobalScope {
  __TOOLBOX_SW__?: ToolboxSwConfig;
  __TOOLBOX_SW_INITIALIZED__?: boolean;
  toolboxSw?: ToolboxSwRuntime;
  SHELL_CACHE?: string;
  DATA_CACHE?: string;
}

interface WorkerGlobalScope {
  __TOOLBOX_SW__?: ToolboxSwConfig;
  __TOOLBOX_SW_INITIALIZED__?: boolean;
  toolboxSw?: ToolboxSwRuntime;
  SHELL_CACHE?: string;
  DATA_CACHE?: string;
  readonly clients: Clients;
  readonly registration: ServiceWorkerRegistration;
  skipWaiting(): Promise<void>;
  addEventListener(
    type: "install" | "activate",
    listener: (ev: ExtendableEvent) => any,
    options?: boolean | AddEventListenerOptions,
  ): void;
  addEventListener(
    type: "fetch",
    listener: (ev: FetchEvent) => any,
    options?: boolean | AddEventListenerOptions,
  ): void;
  addEventListener(
    type: "message",
    listener: (ev: ExtendableMessageEvent) => any,
    options?: boolean | AddEventListenerOptions,
  ): void;
  addEventListener(
    type: "push",
    listener: (ev: PushEvent) => any,
    options?: boolean | AddEventListenerOptions,
  ): void;
  addEventListener(
    type: "notificationclick",
    listener: (ev: NotificationEvent) => any,
    options?: boolean | AddEventListenerOptions,
  ): void;
  addEventListener(
    type: "pushsubscriptionchange",
    listener: (ev: PushSubscriptionChangeEvent) => any,
    options?: boolean | AddEventListenerOptions,
  ): void;
}
