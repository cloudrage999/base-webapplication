import { QueryClient } from '@tanstack/react-query'

// Shared instance (previously created inline in main.tsx) so non-React code
// -- the WebSocket session-event handlers in lib/session-sync.ts -- can
// invalidate queries (hub cards, dashboard tiles) the moment the hub
// connects/disconnects, instead of waiting for the next poll.
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      staleTime: 3000,          // a remounted/refocused view reuses what it just fetched instead of re-requesting it
      // Retrying a 401/403/404 can never succeed and only delays the error (and hammers the server): retry once, other errors only.
      retry: (count, err) => {
        const st = (err as { status?: number } | null)?.status
        // 503 = "your backend is restarting" (nginx / slot_failover): the server moves the session within ~15 s, keep trying quietly
        if (st === 503) return count < 6
        return count < 1 && !(st === 401 || st === 403 || st === 404)
      },
      retryDelay: (count, err) => ((err as { status?: number } | null)?.status === 503 ? 3000 : Math.min(1000 * 2 ** count, 30000)),
    },
  },
})
