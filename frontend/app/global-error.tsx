"use client";

import { captureException } from "@sentry/browser";
import { useEffect } from "react";
import { browserMonitoringReady } from "../instrumentation-client";

export default function GlobalError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    void browserMonitoringReady.then((ready) => {
      if (ready) captureException(error);
    });
  }, [error]);

  return (
    <html lang="en">
      <body>
        <h1>Something went wrong</h1>
        <button onClick={retry}>Try again</button>
      </body>
    </html>
  );
}
