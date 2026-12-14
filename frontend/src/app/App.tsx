import { useEffect } from "react";
import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { AppRoutes } from "@/app/routes";
import { registerAuthUnauthenticatedHandler } from "@/shared/api/auth";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

function AuthSessionObserver() {
  const activeQueryClient = useQueryClient();

  useEffect(() => {
    return registerAuthUnauthenticatedHandler(activeQueryClient);
  }, [activeQueryClient]);

  return null;
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AuthSessionObserver />
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}
