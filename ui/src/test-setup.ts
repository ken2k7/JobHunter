import { cleanup, configure } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// The whole page in every failure hides the reason for it.
configure({ getElementError: (message) => new Error(message ?? "Not found") });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
