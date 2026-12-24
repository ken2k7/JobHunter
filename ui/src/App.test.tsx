import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { App } from "./App";
import { copy } from "./copy";

test("shows the app name", () => {
  render(<App />);
  expect(screen.getByRole("heading", { name: copy.appName })).toBeTruthy();
});
