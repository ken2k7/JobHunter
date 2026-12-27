/** Sends a question and reads the answer while it arrives. */
import { send, type Schema } from "../api/client";
import { eventReader } from "../api/events";

export type Piece = Schema["ChatPiece"];

type Watch = {
  onText?: (text: string) => void;
  /** The answer is saved, and files are being changed now. */
  onChanging: () => void;
};

/** Resolves as soon as the question is accepted. ``finished`` gives the last piece. */
export async function ask(
  jobId: number,
  message: Schema["NewMessage"],
  watch: Watch,
): Promise<{ finished: Promise<Piece> }> {
  const response = await send(`/api/chats/${String(jobId)}/messages`, {
    method: "POST",
    body: JSON.stringify(message),
    headers: { "Content-Type": "application/json" },
  });
  return { finished: read(response, watch) };
}

/** Changes the files again that could not be changed before. */
export async function changeAgain(
  jobId: number,
  messageId: number,
  onChanging: () => void,
): Promise<Piece> {
  const path = `/api/chats/${String(jobId)}/messages/${String(messageId)}/again`;
  return read(await send(path, { method: "POST" }), { onChanging });
}

async function read(response: Response, watch: Watch): Promise<Piece> {
  let last: Piece = { kind: "failed", text: "", code: "unknown" };
  const reader = response.body?.getReader();
  const decoder = new TextDecoder();
  const take = eventReader((data) => {
    const piece = JSON.parse(data) as Piece;
    if (piece.kind === "text") {
      watch.onText?.(piece.text ?? "");
    } else if (piece.kind === "changing") {
      watch.onChanging();
    } else {
      last = piece;
    }
  });
  try {
    while (reader) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      take(decoder.decode(value, { stream: true }));
    }
  } catch {
    // The app was closed. What arrived is saved.
  }
  return last;
}

/** The file as Base64, without the "data:" part in front. */
export function encode(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const address = typeof reader.result === "string" ? reader.result : "";
      resolve(address.slice(address.indexOf(",") + 1));
    };
    reader.onerror = () => {
      reject(new Error("The picture could not be read"));
    };
    reader.readAsDataURL(file);
  });
}
