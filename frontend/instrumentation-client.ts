import { globalHandlersIntegration, init, type ErrorEvent } from "@sentry/browser";

function scrubEvent(event: ErrorEvent): ErrorEvent | null {
  const exceptions = event.exception?.values;
  if (!exceptions?.length) return null;
  const assetPrefix = `${window.location.origin}/_next/static/`;

  return {
    type: event.type,
    event_id: event.event_id,
    timestamp: event.timestamp,
    platform: event.platform,
    environment: event.environment,
    release: event.release,
    exception: {
      values: exceptions.map(({ type, stacktrace }) => ({
        type,
        stacktrace: {
          frames: stacktrace?.frames?.flatMap(({ filename, lineno, colno }) => {
            if (!filename?.startsWith(assetPrefix)) return [];
            return [{
              filename: `app:///${filename.slice(window.location.origin.length + 1).split(/[?#]/, 1)[0]}`,
              lineno,
              colno,
            }];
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
