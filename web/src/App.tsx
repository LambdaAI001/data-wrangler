import { MotionConfig } from "motion/react";
import { lazy } from "react";
import { createBrowserRouter, Navigate, Outlet, useRouteError } from "react-router";

import { Layout } from "./components/Layout";
import { CallbackPage } from "./pages/CallbackPage";
import { Button } from "@/components/ui/button";
import { FullScreenStatus } from "@/features/shell/FullScreenStatus";

// Pages load on demand (Layout wraps the outlet in Suspense), so the sign-in screen and the
// shell don't wait for the chat's markdown/highlighting or the data grid.
const ChatPage = lazy(() => import("./pages/ChatPage").then((m) => ({ default: m.ChatPage })));
const DatasetsPage = lazy(() => import("./pages/DatasetsPage").then((m) => ({ default: m.DatasetsPage })));
const DatasetDetailPage = lazy(() =>
  import("./pages/DatasetDetailPage").then((m) => ({ default: m.DatasetDetailPage })),
);
const ConnectionsPage = lazy(() =>
  import("./pages/ConnectionsPage").then((m) => ({ default: m.ConnectionsPage })),
);
const GlossaryPage = lazy(() => import("./pages/GlossaryPage").then((m) => ({ default: m.GlossaryPage })));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })));
const AdminPage = lazy(() => import("./pages/AdminPage").then((m) => ({ default: m.AdminPage })));

/** Root: animations follow the visitor's reduced-motion preference everywhere. */
function Root() {
  return (
    <MotionConfig reducedMotion="user">
      <Outlet />
    </MotionConfig>
  );
}

function RouteError() {
  const error = useRouteError();
  const message = error instanceof Error ? error.message : "The page failed to load.";
  return (
    <FullScreenStatus title="Something went wrong" description={message} busy={false}>
      <Button onClick={() => window.location.assign("/")}>Reload Bella</Button>
    </FullScreenStatus>
  );
}

export const router = createBrowserRouter([
  {
    element: <Root />,
    errorElement: <RouteError />,
    children: [
      { path: "/callback", element: <CallbackPage /> },
      {
        path: "/",
        element: <Layout />,
        children: [
          { index: true, element: <Navigate to="/chat" replace /> },
          { path: "chat", element: <ChatPage /> },
          { path: "chat/:conversationId", element: <ChatPage /> },
          { path: "datasets", element: <DatasetsPage /> },
          { path: "datasets/:datasetId", element: <DatasetDetailPage /> },
          { path: "connections", element: <ConnectionsPage /> },
          { path: "glossary", element: <GlossaryPage /> },
          { path: "settings", element: <SettingsPage /> },
          { path: "admin", element: <AdminPage /> },
          { path: "*", element: <Navigate to="/chat" replace /> },
        ],
      },
    ],
  },
]);
