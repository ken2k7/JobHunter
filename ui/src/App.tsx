import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { RouterProvider, type RouteObject } from "react-router";
import type { createBrowserRouter } from "react-router";

import { FirstScreen, Gate, Layout } from "./app/Layout";
import { Batches } from "./screens/Batches";
import { Jobs } from "./screens/Jobs";
import { NotFound, Problem } from "./screens/Problem";
import { Companies } from "./screens/profile/Companies";
import { LookingFor } from "./screens/profile/LookingFor";
import {
  ContactDetails,
  NewResume,
  ProfileLayout,
  ResumeDetails,
} from "./screens/profile/ProfileScreens";
import { Settings } from "./screens/Settings";
import { Setup } from "./screens/setup/Setup";

export const routes: RouteObject[] = [
  {
    element: <Gate />,
    errorElement: <Problem />,
    children: [
      { index: true, element: <FirstScreen /> },
      { path: "setup", element: <Setup /> },
      {
        element: <Layout />,
        children: [
          { path: "jobs", element: <Jobs /> },
          { path: "jobs/:jobId", element: <Jobs /> },
          { path: "batches", element: <Batches /> },
          { path: "profile/resume", element: <NewResume /> },
          {
            path: "profile",
            element: <ProfileLayout />,
            children: [
              { index: true, element: <ResumeDetails /> },
              { path: "looking-for", element: <LookingFor /> },
              { path: "companies", element: <Companies /> },
              { path: "contact", element: <ContactDetails /> },
            ],
          },
          { path: "settings", element: <Settings /> },
          { path: "*", element: <NotFound /> },
        ],
      },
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
