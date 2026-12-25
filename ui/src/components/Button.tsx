import type { ButtonHTMLAttributes, ReactNode } from "react";

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "disabled"> & {
  kind?: "primary" | "secondary" | "quiet" | "danger";
  icon?: ReactNode;
  /** Work is running. The button keeps the focus, but a second press does nothing. */
  busy?: boolean;
  unavailable?: boolean;
};

export function Button({
  kind = "secondary",
  icon,
  busy = false,
  unavailable = false,
  className,
  children,
  onClick,
  ...rest
}: Props) {
  const stopped = busy || unavailable;
  return (
    <button
      type="button"
      {...rest}
      className={["button", `button-${kind}`, className].filter(Boolean).join(" ")}
      aria-disabled={stopped || undefined}
      aria-busy={busy || undefined}
      onClick={(event) => {
        if (stopped) {
          event.preventDefault();
        } else {
          onClick?.(event);
        }
      }}
    >
      {icon}
      {children}
    </button>
  );
}
