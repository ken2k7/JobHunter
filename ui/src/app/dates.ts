/** Days and times in the words Dad uses. The server sends ISO dates and UTC times. */

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
const dayAndYear = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const time = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });

/** "2026-12-22" is a day and not a moment, so it must not move to another time zone. */
function dayOf(text: string): Date {
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? new Date(`${text}T12:00:00`) : new Date(text);
}

/** "22 Dec", or "22 Dec 2025" when it is not from this year. */
export function shortDay(text: string, today = new Date()): string {
  const date = dayOf(text);
  return (date.getFullYear() === today.getFullYear() ? day : dayAndYear).format(date);
}

/** "today at 3:10 PM", "yesterday at 9:00 AM" or "22 Dec at 9:00 AM". */
export function moment(text: string, today = new Date()): string {
  const date = new Date(text);
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const name =
    date.toDateString() === today.toDateString()
      ? "today"
      : date.toDateString() === yesterday.toDateString()
        ? "yesterday"
        : shortDay(text, today);
  return `${name} at ${time.format(date)}`;
}

/** The same for a time that stands alone: "Today at 3:10 PM". */
export function momentAlone(text: string): string {
  const words = moment(text);
  return words.charAt(0).toUpperCase() + words.slice(1);
}
