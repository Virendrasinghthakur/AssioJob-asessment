import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SETUP_PROBLEM, isServerAsleep } from "./api";
import { ErrorBoundary, FullPageMessage } from "./components/ErrorBoundary";
import CustomerChat from "./pages/CustomerChat";
import OpsConsole from "./pages/OpsConsole";
import BrandSettings from "./pages/BrandSettings";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // A free host can take up to a minute to wake, so keep retrying while the
      // server is unreachable. Real errors (404, 422...) fail fast.
      retry: (failureCount, error) => (isServerAsleep(error) ? failureCount < 8 : failureCount < 1),
      retryDelay: (attempt) => Math.min(2000 * (attempt + 1), 10_000),
      // Live streams are closed while a tab is in the background (see useEventSource),
      // so reload when the person comes back to the tab.
      refetchOnWindowFocus: true,
    },
  },
});

const app = (
  <QueryClientProvider client={queryClient}>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<OpsConsole />} />
        <Route path="/ops" element={<OpsConsole />} />
        <Route path="/brands" element={<BrandSettings />} />
        <Route path="/chat/:conversationId" element={<CustomerChat />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  </QueryClientProvider>
);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      {SETUP_PROBLEM ? (
        <FullPageMessage title="This site is not set up correctly">
          <p>{SETUP_PROBLEM}</p>
          <p>Set it to the public https:// address of the API, then build the site again.</p>
        </FullPageMessage>
      ) : (
        app
      )}
    </ErrorBoundary>
  </StrictMode>,
);
