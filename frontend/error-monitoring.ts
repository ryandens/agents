import type { ErrorEvent } from "@sentry/browser";

export function redactMessage(value: string): string {
  // Bound scanning before redaction, including secrets cut inside a quoted value.
  const redacted = value.slice(0, 2000)
    .replace(/\b[a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^\s<>"']+/g, "[url]")
    .replace(/(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}/g, "[email]")
    .replace(/\bbearer\s+\S+/gi, "Bearer [redacted]")
    .replace(/\b(password|passwd|(?:access[_-]?|refresh[_-]?)?token|(?:client[_-]?)?secret|api[_-]?key|authorization)\b(["']?\s*[:=]\s*)(?:"[^"]*(?:"|$)|'[^']*(?:'|$)|[^\s,;"'}]+)/gi, "$1$2[redacted]")
    .slice(0, 2000);
  return value.length > 2000 ? `${redacted.slice(0, 1988)} [truncated]` : redacted;
}

function bundlePath(url: string | undefined): string | undefined {
  const origin = window.location.origin;
  if (!url?.startsWith(`${origin}/_next/static/chunks/`)) return undefined;
  return `app:///${url.slice(origin.length + 1).split(/[?#]/, 1)[0]}`;
}

export function scrubEvent(event: ErrorEvent): ErrorEvent | null {
  const exceptions = event.exception?.values;
  if (!exceptions?.length) return null;
  const images = event.debug_meta?.images?.flatMap((image) => {
    if (image.type !== "sourcemap") return [];
    const codeFile = bundlePath(image.code_file);
    return codeFile ? [{ type: image.type, code_file: codeFile, debug_id: image.debug_id }] : [];
  });

  return {
    type: event.type,
    level: event.level,
    tags: { component: "frontend" },
    event_id: event.event_id,
    timestamp: event.timestamp,
    platform: event.platform,
    environment: event.environment,
    release: event.release,
    debug_meta: images?.length ? { images } : undefined,
    exception: {
      values: exceptions.map(({ type, value, mechanism, stacktrace }) => ({
        type,
        value: value ? redactMessage(value) : value,
        mechanism: mechanism ? { type: mechanism.type, handled: mechanism.handled } : undefined,
        stacktrace: {
          frames: stacktrace?.frames?.flatMap(({ filename, abs_path, lineno, colno, function: fn, in_app }) => {
            const file = bundlePath(abs_path ?? filename);
            return file ? [{ filename: file, abs_path: file, lineno, colno, function: fn, in_app }] : [];
          }),
        },
      })),
    },
  };
}
