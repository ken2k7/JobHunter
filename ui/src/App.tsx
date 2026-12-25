import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { Navigate, RouterProvider, type RouteObject } from "react-router";
import type { createBrowserRouter } from "react-router";

import { Layout } from "./app/Layout";
import { Batches } from "./screens/Batches";
import { Jobs } from "./screens/Jobs";
import { NotFound, Problem } from "./screens/Problem";
import { Profile } from "./screens/Profile";
import { Settings } from "./screens/Settings";

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    errorElement: <Problem />,
    children: [
      { index: true, element: <Navigate to="/jobs" replace /> },
      { path: "jobs", element: <Jobs /> },
      { path: "jobs/:jobId", element: <Jobs /> },
      { path: "batches", element: <Batches /> },
      { path: "profile", element: <Profile /> },
      { path: "settings", element: <Settings /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

type Router = ReturnType<typeof createBrowserRouter>;

export function App({ router, client }: { router: Router; client: QueryClient }) {
  return (
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
