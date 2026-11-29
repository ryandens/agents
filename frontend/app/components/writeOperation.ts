const operationPath = /^\/api\/operations\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

export function isOperationPath(value: unknown): value is string {
  return typeof value === "string" && operationPath.test(value);
}

export async function waitForWriteOperation(path: string, signal?: AbortSignal): Promise<Response> {
  if (!isOperationPath(path)) throw new Error("Invalid operation status URL.");

  for (;;) {
    await new Promise(resolve => setTimeout(resolve, 2000));
    signal?.throwIfAborted();
    let response: Response;
    try {
      const deadline = AbortSignal.timeout(6000);
      response = await fetch(path, {
        cache: "no-store",
        signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
      });
    } catch {
      signal?.throwIfAborted();
      continue;
    }
    if (response.status >= 500) continue;
    if (response.status === 404) {
      throw new Error("The operation status is unavailable. Check the item before submitting again.");
    }
    if (!response.ok) throw new Error("Unable to check the queued write. Try again after reconnecting.");

    const operation = await response.json();
    if (operation.status === "pending") continue;
    if (operation.status !== "succeeded" && operation.status !== "failed") {
      throw new Error("Invalid operation status.");
    }
    return new Response(operation.status_code === 204 ? null : JSON.stringify(operation.result), {
      status: operation.status_code,
      headers: { "Content-Type": "application/json" },
    });
  }
}

export async function followQueuedWrite(
  response: Response,
  onQueued?: (path: string) => void,
): Promise<Response> {
  if (response.status !== 202) return response;
  const operation = await response.json();
  if (!isOperationPath(operation.url)) throw new Error("Invalid operation status URL.");
  onQueued?.(operation.url);
  return waitForWriteOperation(operation.url);
}
