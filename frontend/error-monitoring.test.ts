import { describe, expect, it } from "vitest";
import { redactMessage, scrubEvent } from "./error-monitoring";

describe("Sentry event diagnostics", () => {
  it("retains errors and symbolication metadata without user payloads", () => {
    const file = `${window.location.origin}/_next/static/chunks/app.js`;
    const result = scrubEvent({
      type: undefined,
      environment: "production",
      release: "agents@sha",
      exception: { values: [{
        type: "TypeError",
        value: "Cannot read properties of undefined (reading 'items')",
        mechanism: { type: "onunhandledrejection", handled: false },
        stacktrace: { frames: [
          { filename: file, function: "saveWorkout", lineno: 10, colno: 20, in_app: true },
          { filename: "https://external.example/private", function: "private" },
        ] },
      }] },
      debug_meta: { images: [{ type: "sourcemap", code_file: file, debug_id: "debug-id" }] },
      user: { email: "private@example.com" },
      request: { url: "https://private.example", data: "private message" },
      extra: { body: "private message" },
      breadcrumbs: [{ message: "private message" }],
    });
    expect(result?.exception?.values?.[0]).toEqual({
      type: "TypeError",
      value: "Cannot read properties of undefined (reading 'items')",
      mechanism: { type: "onunhandledrejection", handled: false },
      stacktrace: { frames: [{ filename: "app:///_next/static/chunks/app.js", abs_path: "app:///_next/static/chunks/app.js", function: "saveWorkout", lineno: 10, colno: 20, in_app: true }] },
    });
    expect(result?.debug_meta?.images?.[0]).toEqual({ type: "sourcemap", code_file: "app:///_next/static/chunks/app.js", debug_id: "debug-id" });
    expect(result?.tags).toEqual({ component: "frontend" });
    for (const field of ["user", "request", "extra", "breadcrumbs"]) expect(result).not.toHaveProperty(field);
  });

  it("redacts common secrets while retaining diagnostic text", () => {
    expect(redactMessage('connection refused https://user:pass@db.example/db person@example.com token=secret password="two words" access_token=private Bearer abc'))
      .toBe('connection refused [url] [email] token=[redacted] password=[redacted] access_token=[redacted] Bearer [redacted]');
  });

  it("bounds redaction work for long messages", () => {
    const start = performance.now();
    const result = redactMessage("x".repeat(64000));
    expect(performance.now() - start).toBeLessThan(1000);
    expect(result.length).toBeLessThanOrEqual(2000);
    expect(result.endsWith(" [truncated]")).toBe(true);
  });

  it.each(['password="', "token='"])("redacts quoted secrets cut by the limit: %s", (prefix) => {
    expect(redactMessage(prefix + "s".repeat(64000))).toBe(`${prefix.split("=")[0]}=[redacted] [truncated]`);
  });
});
