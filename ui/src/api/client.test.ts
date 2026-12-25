import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { AppEvent } from "./client";

const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

beforeEach(() => {
  vi.resetModules();
  sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

function mockFetch(respond: () => Response | Promise<Response>) {
  const mock = vi.fn<(path: string, init: RequestInit) => Promise<Response>>(async () => respond());
  vi.stubGlobal("fetch", mock);
  return mock;
}

test("takes the token out of the address and sends it with each call", async () => {
  window.history.replaceState(null, "", "/jobs/4#token=secret-1");
  const fetched = mockFetch(() => answer({ ok: true }));
  const { api } = await import("./client");
  await api("get", "/api/session");
  expect(window.location.href).toMatch(/\/jobs\/4$/);
  expect(fetched.mock.calls[0]?.[0]).toBe("/api/session");
  expect(fetched.mock.calls[0]?.[1].headers).toEqual({ Authorization: "Bearer secret-1" });
});

test("keeps the token when the page is loaded again", async () => {
  sessionStorage.setItem("session", "secret-2");
  window.history.replaceState(null, "", "/");
  const fetched = mockFetch(() => answer({}));
  const { api } = await import("./client");
  await api("put", "/api/settings", { body: { text_size: "normal" } });
  expect(fetched.mock.calls[0]?.[1]).toMatchObject({
    method: "PUT",
    body: '{"text_size":"normal"}',
    headers: { Authorization: "Bearer secret-2", "Content-Type": "application/json" },
  });
});

test("turns every failure into one kind of error", async () => {
  const { api, ApiError, OFFLINE } = await import("./client");
  const error = { code: "not_connected", message: "Connect", retryable: false, fields: [] };
  mockFetch(() => answer({ error }, 409));
  await expect(api("get", "/api/session")).rejects.toMatchObject(error);
  mockFetch(() => new Response("<html>", { status: 500 }));
  await expect(api("get", "/api/session")).rejects.toMatchObject({ code: "unexpected" });
  mockFetch(() => Promise.reject(new TypeError("no network")));
  const offline = await api("get", "/api/session").catch((e: unknown) => e);
  expect(offline).toBeInstanceOf(ApiError);
  expect(offline).toMatchObject({ code: OFFLINE, retryable: true });
});

test("reads events that arrive in pieces and skips comments", async () => {
  const { eventReader } = await import("./events");
  const seen: string[] = [];
  const read = eventReader((data) => seen.push(data));
  read(': ping\n\ndata: {"a"');
  read(":1}\n");
  read('\nevent: x\r\ndata: {"b":2}\r\n\r\ndata: later');
  expect(seen).toEqual(['{"a":1}', '{"b":2}']);
});

test("connects again after the stream ends, until it is stopped", async () => {
  const { listen } = await import("./events");
  const fetched = mockFetch(() => new Response('data: {"topic":"everything","path":null}\n\n'));
  const stop = new AbortController();
  const events: AppEvent[] = [];
  await listen(
    (event) => {
      events.push(event);
      if (events.length === 3) {
        stop.abort();
      }
    },
    stop.signal,
    1,
  );
  expect(events).toHaveLength(3);
  expect(fetched).toHaveBeenCalledTimes(3);
});
