/** Live events. EventSource cannot send the token, so this reads the stream with fetch. */
import { send, type AppEvent } from "./client";

/** Splits a stream into the text of each event. Comments, which keep it open, are skipped. */
export function eventReader(onData: (data: string) => void): (chunk: string) => void {
  let waiting = "";
  return (chunk) => {
    waiting += chunk;
    const parts = waiting.split(/\r?\n\r?\n/);
    waiting = parts.pop() ?? "";
    for (const part of parts) {
      const data = part
        .split(/\r?\n/)
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart());
      if (data.length > 0) {
        onData(data.join("\n"));
      }
    }
  };
}

function pause(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, milliseconds);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

/** Listens until ``signal`` stops it. The server sends "everything" after each new start. */
export async function listen(
  onEvent: (event: AppEvent) => void,
  signal: AbortSignal,
  retryAfter = 2000,
): Promise<void> {
  const isStopped = () => signal.aborted;
  while (!isStopped()) {
    try {
      const response = await send("/api/events", { signal });
      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      const read = eventReader((data) => {
        onEvent(JSON.parse(data) as AppEvent);
      });
      while (reader) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        read(decoder.decode(value, { stream: true }));
      }
    } catch {
      // The server stopped, or the window is closing. Trying again is all that helps.
    }
    if (!isStopped()) {
      await pause(retryAfter, signal);
    }
  }
}
