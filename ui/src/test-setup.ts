import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// The whole page in every failure hides the reason for it.
configure({ getElementError: (message) => new Error(message ?? "Not found") });

// The pretend browser has no layout, so it can't scroll.
Element.prototype.scrollIntoView = () => undefined;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
