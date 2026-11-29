import { afterEach, expect, it, vi } from "vitest";
import { followQueuedWrite } from "./writeOperation";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("polls an accepted write until it has a result", async () => {
  vi.useFakeTimers();
  const url = "/api/operations/12345678-1234-1234-1234-123456789012";
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ status: "pending" }))
    .mockResolvedValueOnce(Response.json({
      status: "succeeded", status_code: 201, result: { name: "Salt" },
    }));
  vi.stubGlobal("fetch", fetch);
  const resolved = followQueuedWrite(Response.json({ url }, { status: 202 }));
  await vi.advanceTimersByTimeAsync(4000);
  const response = await resolved;
  expect(response.status).toBe(201);
  expect(await response.json()).toEqual({ name: "Salt" });
  expect(fetch.mock.calls.map(([path]) => path)).toEqual([url, url]);
});

it("distinguishes a missing status record from a completed delete that returned 404", async () => {
  vi.useFakeTimers();
  const url = "/api/operations/12345678-1234-1234-1234-123456789012";
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: "Operation not found" }, { status: 404 }))
    .mockResolvedValueOnce(Response.json({
      status: "failed", status_code: 404, result: { detail: "Item not found" },
    }));
  vi.stubGlobal("fetch", fetch);
  const missing = expect(followQueuedWrite(Response.json({ url }, { status: 202 })))
    .rejects.toThrow("operation status is unavailable");
  await vi.advanceTimersByTimeAsync(2000);
  await missing;
  const completed = followQueuedWrite(Response.json({ url }, { status: 202 }));
  await vi.advanceTimersByTimeAsync(2000);
  expect((await completed).status).toBe(404);
});
