import { globalHandlersIntegration, init } from "@sentry/browser";
import { scrubEvent } from "./error-monitoring";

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
