/** One short message at the bottom of the window, for something that just happened. */
import { X } from "lucide-react";
import { createContext, use, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { copy } from "../copy";
import { Button } from "./Button";
import { errorText } from "./Messages";

const UNDO_SECONDS = 8;

type Message = { id: number; text: string; undo?: () => void; isError?: boolean };
type Toast = {
  /** Goes away by itself after eight seconds, but not while Dad points at it. */
  undo: (text: string, undo: () => void) => void;
  /** These stay until Dad closes them or something else happens. */
  say: (text: string) => void;
  error: (error: unknown) => void;
};

const ToastContext = createContext<Toast>({
  undo: () => undefined,
  say: () => undefined,
  error: () => undefined,
});

export function useToast(): Toast {
  return use(ToastContext);
}

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement && target.matches("input, textarea, [contenteditable]");

function ToastBox({ message, onClose }: { message: Message; onClose: () => void }) {
  const [held, setHeld] = useState(false);
  const cameFrom = useRef<Element | null>(null);
  const { undo } = message;
  useEffect(() => {
    if (!undo || held) {
      return undefined;
    }
    const timer = setTimeout(onClose, UNDO_SECONDS * 1000);
    return () => {
      clearTimeout(timer);
    };
  }, [undo, held, onClose]);
  useEffect(() => {
    if (!undo) {
      return undefined;
    }
    const press = (event: KeyboardEvent) => {
      if (event.key === "z" && (event.ctrlKey || event.metaKey) && !isTyping(event.target)) {
        event.preventDefault();
        onClose();
        undo();
      }
    };
    document.addEventListener("keydown", press);
    return () => {
      document.removeEventListener("keydown", press);
    };
  }, [undo, onClose]);
  return (
    <div
      className="toast"
      onPointerEnter={() => {
        setHeld(true);
      }}
      onPointerLeave={() => {
        setHeld(false);
      }}
      onFocus={(event) => {
        cameFrom.current = event.relatedTarget;
        setHeld(true);
      }}
      onBlur={() => {
        setHeld(false);
      }}
    >
      <p>{message.text}</p>
      {undo ? (
        <Button
          aria-keyshortcuts="Control+Z"
          onClick={() => {
            if (cameFrom.current instanceof HTMLElement) {
              cameFrom.current.focus(); // This button goes away, so the focus goes back.
            }
            onClose();
            undo();
          }}
        >
          {copy.jobs.undo}
        </Button>
      ) : (
        <Button
          kind="quiet"
          className="icon-button"
          icon={<X size="1.25em" aria-hidden="true" />}
          aria-label={copy.close}
          onClick={onClose}
        />
      )}
    </div>
  );
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState<Message | null>(null);
  const toast = useMemo<Toast>(() => {
    const show = (next: Omit<Message, "id">) => {
      setMessage((old) => ({ ...next, id: (old?.id ?? 0) + 1 }));
    };
    return {
      undo: (text, undo) => {
        show({ text, undo });
      },
      say: (text) => {
        show({ text });
      },
      error: (error) => {
        show({ text: errorText(error), isError: true });
      },
    };
  }, []);
  const close = useMemo(
    () => () => {
      setMessage(null);
    },
    [],
  );
  return (
    <ToastContext value={toast}>
      {children}
      {/* The first is always on the page, because only changes inside it are read aloud. */}
      <div className="toast-place">
        <div role="status">
          {message && !message.isError && (
            <ToastBox key={message.id} message={message} onClose={close} />
          )}
        </div>
        {message?.isError && (
          <div role="alert">
            <ToastBox key={message.id} message={message} onClose={close} />
          </div>
        )}
      </div>
    </ToastContext>
  );
}
