import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { useAutosave } from "./autosave";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const later = () => act(() => vi.advanceTimersByTimeAsync(1000));

test("saves once after a pause, with the latest value", async () => {
  const save = vi.fn(() => Promise.resolve());
  const { result } = renderHook(() => useAutosave<string>(save));
  act(() => {
    result.current.change("a");
    result.current.change("ab");
  });
  expect(save).not.toHaveBeenCalled();
  await later();
  expect(save.mock.calls).toEqual([["ab"]]);
  expect(result.current.state).toBe("saved");
});

test("a change that failed is kept, and saved with the next try", async () => {
  const save = vi.fn(() => Promise.resolve());
  save.mockRejectedValueOnce(new Error("busy"));
  const { result } = renderHook(() => useAutosave<string>(save));
  act(() => {
    result.current.change("important");
  });
  await later();
  expect(result.current.error).toBeInstanceOf(Error);
  expect(result.current.state).toBe("idle");
  expect(save).toHaveBeenCalledTimes(1); // It does not try for ever by itself.

  const worked = await act(() => result.current.flush());
  expect(worked).toBe(true);
  expect(save.mock.calls).toEqual([["important"], ["important"]]);
  expect(result.current.error).toBeNull();
  expect(result.current.state).toBe("saved");
});

test("leaving the screen saves what is waiting, but not what was cancelled", async () => {
  const save = vi.fn(() => Promise.resolve());
  const first = renderHook(() => useAutosave<string>(save));
  act(() => {
    first.result.current.change("last words");
  });
  first.unmount();
  await later();
  expect(save.mock.calls).toEqual([["last words"]]);

  const second = renderHook(() => useAutosave<string>(save));
  act(() => {
    second.result.current.change("incomplete");
    second.result.current.cancel();
  });
  second.unmount();
  await later();
  expect(save).toHaveBeenCalledTimes(1);
});
