/** Where Dad types, and adds one picture (SPEC.md Section 18.3). */
import { ImagePlus, Send, Square, X } from "lucide-react";
import { useCallback, useId, useRef, useState, type Ref } from "react";

import { Button } from "../components/Button";
import { Banner } from "../components/Messages";
import { copy } from "../copy";

const words = copy.chat;
const KINDS = ["image/png", "image/jpeg", "image/webp"];
const LARGEST_FILE = 8 * 1024 * 1024;

function Preview({ picture, onRemove }: { picture: File; onRemove: () => void }) {
  const show = useCallback(
    (image: HTMLImageElement) => {
      const address = URL.createObjectURL(picture);
      image.src = address;
      return () => {
        URL.revokeObjectURL(address);
      };
    },
    [picture],
  );
  return (
    <div className="chat-picture">
      <img ref={show} alt={words.pictureAlt} />
      <p className="small">{words.checkPicture}</p>
      <Button kind="quiet" icon={<X size="1.1em" aria-hidden="true" />} onClick={onRemove}>
        {words.removePicture}
      </Button>
    </div>
  );
}

type Props = {
  text: string;
  onText: (text: string) => void;
  picture: File | null;
  /** Left out where a picture makes no sense. */
  onPicture: ((picture: File | null) => void) | undefined;
  placeholder: string;
  isAnswering: boolean;
  unavailable: boolean;
  onSend: () => void;
  onStop: () => void;
  field: Ref<HTMLTextAreaElement>;
};

export function Composer({
  text,
  onText,
  picture,
  onPicture,
  placeholder,
  isAnswering,
  unavailable,
  onSend,
  onStop,
  field,
}: Props) {
  const [problem, setProblem] = useState("");
  const files = useRef<HTMLInputElement>(null);
  const id = useId();
  const choose = (file: File | null | undefined) => {
    if (!file || !onPicture) {
      return;
    }
    const wrong = !KINDS.includes(file.type)
      ? words.wrongPicture
      : file.size > LARGEST_FILE
        ? words.largePicture
        : "";
    setProblem(wrong);
    if (!wrong) {
      onPicture(file);
    }
  };
  const isEmpty = !text.trim() && !picture;
  const submit = () => {
    if (!isEmpty && !isAnswering && !unavailable) {
      onSend();
    }
  };
  return (
    <form
      className="chat-composer"
      aria-label={words.ask}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {problem && (
        <Banner kind="warning" announce>
          {problem}
        </Banner>
      )}
      {picture && onPicture && (
        <Preview
          picture={picture}
          onRemove={() => {
            onPicture(null);
          }}
        />
      )}
      <label className="visually-hidden" htmlFor={id}>
        {words.question}
      </label>
      <textarea
        id={id}
        ref={field}
        className="control"
        rows={2}
        maxLength={4000}
        placeholder={placeholder}
        value={text}
        onChange={(event) => {
          onText(event.target.value);
        }}
        onPaste={(event) => {
          const pasted = Array.from(event.clipboardData.files).find((file) =>
            file.type.startsWith("image/"),
          );
          if (pasted) {
            event.preventDefault();
            choose(pasted);
          }
        }}
        onKeyDown={(event) => {
          // While a language tool suggests letters, Enter chooses a suggestion.
          if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            submit();
          }
        }}
      />
      <input
        ref={files}
        type="file"
        hidden
        aria-label={words.addPicture}
        accept={KINDS.join(",")}
        onChange={(event) => {
          choose(event.target.files?.[0]);
          event.target.value = ""; // The same file can be chosen again.
        }}
      />
      <div className="chat-buttons">
        {onPicture && (
          <Button
            icon={<ImagePlus size="1.2em" aria-hidden="true" />}
            onClick={() => files.current?.click()}
          >
            {words.addPicture}
          </Button>
        )}
        {isAnswering ? (
          <Button icon={<Square size="1.1em" aria-hidden="true" />} onClick={onStop}>
            {words.stop}
          </Button>
        ) : (
          <Button
            kind="primary"
            type="submit"
            unavailable={isEmpty || unavailable}
            icon={<Send size="1.1em" aria-hidden="true" />}
          >
            {words.send}
          </Button>
        )}
      </div>
    </form>
  );
}
