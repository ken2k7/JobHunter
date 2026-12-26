import { expect, test } from "vitest";

const styles = import.meta.glob<string>("./**/*.css", {
  query: "?raw",
  import: "default",
  eager: true,
});
const css = styles["./tokens.css"] ?? "";
const colours = new Map(
  [...css.matchAll(/--([\w-]+): (#[0-9a-f]{6});/gi)].map((m) => [m[1] ?? "", m[2] ?? ""]),
);

function brightness(name: string): number {
  const hex = colours.get(name);
  if (!hex) {
    throw new Error(`There is no colour called ${name}`);
  }
  const parts = [1, 3, 5].map((at) => {
    const value = parseInt(hex.slice(at, at + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2];
}

function contrast(one: string, two: string): number {
  const [low, high] = [brightness(one), brightness(two)].sort((a, b) => a - b) as [number, number];
  return (high + 0.05) / (low + 0.05);
}

test.each([
  ["ink", "canvas"],
  ["ink", "surface"],
  ["ink", "surface-tint"],
  ["ink-muted", "canvas"],
  ["ink-muted", "surface"],
  ["primary", "canvas"],
  ["primary", "surface"],
  ["primary-hover", "surface-tint"],
  ["on-primary", "primary"],
  ["on-primary", "primary-hover"],
  ["danger", "canvas"],
  ["danger", "surface"],
  ["danger", "removed-bg"],
  ["warning-ink", "warning-bg"],
  ["added-ink", "added-bg"],
  ["removed-ink", "removed-bg"],
  ["blue-ink", "blue-bg"],
  ["amber-ink", "amber-bg"],
  ["teal-ink", "teal-bg"],
  ["purple-ink", "purple-bg"],
  ["green-ink", "green-bg"],
  ["red-ink", "red-bg"],
  ["grey-ink", "grey-bg"],
])("%s on %s is easy to read", (text, background) => {
  expect(contrast(text, background)).toBeGreaterThanOrEqual(4.5);
});

test.each([
  ["control-border", "surface"],
  ["control-border", "canvas"],
  ["focus", "canvas"],
  ["focus", "surface"],
])("the %s line can be seen on %s", (line, background) => {
  expect(contrast(line, background)).toBeGreaterThanOrEqual(3);
});

test("other styles take their colours from the tokens", () => {
  const others = Object.entries(styles).filter(([name]) => name !== "./tokens.css");
  expect(others.length).toBeGreaterThan(2);
  for (const [name, text] of others) {
    expect(text, name).toMatch(/var\(--/);
    expect(text, name).not.toMatch(/#[0-9a-f]{3,8}\b/i);
  }
});
