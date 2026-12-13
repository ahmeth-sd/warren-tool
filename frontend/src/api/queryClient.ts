import { QueryClient } from "@tanstack/react-query";

/** Create a QueryClient configured for local-first API queries. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        refetchOnWindowFocus: false,
      },
    },
  });
}
