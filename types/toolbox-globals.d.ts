// Ambient browser global declarations for zero-build `tsc --noEmit --checkJs`.
// Excluded from FastAPI static mounts and production bundles.

interface GoogleIdInitializeConfig {
  client_id: string;
  callback: (response: { credential?: string }) => void;
  auto_select?: boolean;
  cancel_on_tap_outside?: boolean;
  ux_mode?: "popup" | "redirect";
  [key: string]: any;
}

interface GoogleIdRenderButtonOptions {
  type?: "standard" | "icon";
  theme?: "outline" | "filled_blue" | "filled_black";
  size?: "large" | "medium" | "small";
  text?: "signin_with" | "signup_with" | "continue_with" | "signin";
  shape?: "rectangular" | "pill" | "circle" | "square";
  logo_alignment?: "left" | "center";
  width?: number | string;
  locale?: string;
  [key: string]: any;
}

interface GoogleIdentityServices {
  accounts: {
    id: {
      initialize(config: GoogleIdInitializeConfig): void;
      renderButton(parent: HTMLElement, options: GoogleIdRenderButtonOptions): void;
      prompt?(momentListener?: (notification: any) => void): void;
      disableAutoSelect?(): void;
      revoke?(hint: string, callback?: (done: any) => void): void;
    };
  };
}

declare var google: GoogleIdentityServices | undefined;
declare var L: any;
declare var katex: {
  render(tex: string, element: HTMLElement, options?: Record<string, any>): void;
  renderToString?(tex: string, options?: Record<string, any>): string;
  [key: string]: any;
} | undefined;
declare var renderMathInElement: ((element: HTMLElement, options?: Record<string, any>) => void) | undefined;
declare var Chart: any;
declare var Temporal: any;
declare var Sentry: {
  init?(options?: Record<string, any>): void;
  captureException?(err: unknown, context?: Record<string, any>): void;
  captureMessage?(msg: string, level?: string | Record<string, any>): void;
  setUser?(user: Record<string, any> | null): void;
  withScope?(callback: (scope: any) => void): void;
  [key: string]: any;
} | undefined;

interface Window {
  google?: GoogleIdentityServices;
  L?: any;
  katex?: typeof katex;
  renderMathInElement?: typeof renderMathInElement;
  Chart?: any;
  Temporal?: any;
  Sentry?: typeof Sentry;
  __STUDIO_BOOT__?: Record<string, any>;
  __TRAVEL_BOOT__?: Record<string, any>;
  __PLAN_BOOT__?: Record<string, any>;
  __BOOT_CONFIG__?: Record<string, any>;
}

interface Document {
  ariaNotify?(message: string, options?: { priority?: "normal" | "high" | string }): void;
}
