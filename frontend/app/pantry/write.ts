import { followQueuedWrite } from "../components/writeOperation";

const activeKeys = new Map<string, string>();

export async function writePantry(
  url: string,
  method: "POST" | "PATCH" | "DELETE",
  body: string | undefined,
  onQueued: (path: string) => void,
): Promise<Response> {
  const signature = new TextEncoder().encode(JSON.stringify([method, url, body]));
  const hash = await crypto.subtle.digest("SHA-256", signature);
  const slot = "pantry-write:" + Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
  let key = activeKeys.get(slot);
  try { key ??= sessionStorage.getItem(slot) ?? undefined; } catch { /* Use the in-memory key. */ }
  key ??= crypto.randomUUID();
  activeKeys.set(slot, key);
  try { sessionStorage.setItem(slot, key); } catch { /* Keep the in-memory key. */ }

  const response = await followQueuedWrite(await fetch(url, {
    method,
    body,
    headers: { "Idempotency-Key": key, ...(body !== undefined && { "Content-Type": "application/json" }) },
  }), onQueued);

  if (response.ok || (response.status >= 400 && response.status < 500 && response.status !== 429)) {
    activeKeys.delete(slot);
    try { sessionStorage.removeItem(slot); } catch { /* The write already completed. */ }
  }
  return response;
}
