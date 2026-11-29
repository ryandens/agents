import { globalHandlersIntegration, init, type ErrorEvent } from "@sentry/browser";

function bundlePath(url: string | undefined): string | undefined {
  const origin = window.location.origin;
  if (!url?.startsWith(`${origin}/_next/static/chunks/`)) return undefined;
  return `app:///${url.slice(origin.length + 1).split(/[?#]/, 1)[0]}`;
}

function scrubEvent(event: ErrorEvent): ErrorEvent | null {
  const exceptions = event.exception?.values;
  if (!exceptions?.length) return null;
  const images = event.debug_meta?.images?.flatMap((image) => {
    if (image.type !== "sourcemap") return [];
    const codeFile = bundlePath(image.code_file);
    return codeFile ? [{ type: image.type, code_file: codeFile, debug_id: image.debug_id }] : [];
  });

  return {
    type: event.type,
    event_id: event.event_id,
    timestamp: event.timestamp,
    platform: event.platform,
    environment: event.environment,
    release: event.release,
    debug_meta: images?.length ? { images } : undefined,
    exception: {
      values: exceptions.map(({ type, stacktrace }) => ({
        type,
        stacktrace: {
          frames: stacktrace?.frames?.flatMap(({ filename, abs_path, lineno, colno }) => {
            const file = bundlePath(abs_path ?? filename);
            return file ? [{ filename: file, abs_path: file, lineno, colno }] : [];
          }),
        },
      })),
    },
  };
}

async function startBrowserMonitoring(): Promise<boolean> {
  if (typeof window === "undefined") return false;

  const response = await fetch("/api/browser-monitoring", { cache: "no-store" });
  if (!response.ok) return false;
  const { dsn, environment, release } = await response.json();
  if (!dsn) return false;

  init({
    dsn,
    environment,
    release: release ?? undefined,
    defaultIntegrations: false,
    integrations: [globalHandlersIntegration()],
    dataCollection: { userInfo: false },
    sendClientReports: false,
    transportOptions: { fetchOptions: { credentials: "omit", referrerPolicy: "no-referrer" } },
    beforeSend: scrubEvent,
  });
  return true;
}

export const browserMonitoringReady = startBrowserMonitoring().catch(() => false);
