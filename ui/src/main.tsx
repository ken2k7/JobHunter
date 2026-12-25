import { setNonce } from "get-nonce";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter } from "react-router";

import { startSession } from "./api/client";
import { App, routes } from "./App";
import { newQueryClient } from "./app/data";
import "./tokens.css";
import "./base.css";
import "./components/components.css";
import "./app/layout.css";

const root = document.getElementById("root");
if (!root) {
  throw new Error("The page is missing its root element");
}
// Dialogs add one small style of their own. The security policy allows it only with this.
setNonce(document.querySelector<HTMLMetaElement>('meta[name="csp-nonce"]')?.content ?? "");
startSession(); // Before the router reads the address.
createRoot(root).render(
  <StrictMode>
    <App router={createBrowserRouter(routes)} client={newQueryClient()} />
  </StrictMode>,
);
