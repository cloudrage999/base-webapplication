// Mirrors the old frontend/js/config.js BASE_URL / getWebSocketURL logic
// exactly, including the 2026-08 bug-fix reasoning: everything is derived
// from window.location so the SAME code works whether you're on
// localhost, an internal IP, or the real hostname, with nginx proxying
// /api and /ws on the SAME origin the page was loaded from. There is no
// longer a localhost special case, and no hardcoded port -- see the
// original file's comments if you need the history.
export const BASE_URL = window.location.origin

export function getWebSocketUrl(userId: number | string, authToken: string | null, ticket: string | null = null): string {
  const wsScheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  // AUTH FIX (matches the updated legacy config.js): the WS handshake now
  // requires the same session token every HTTP request already sends as
  // an Authorization header -- the backend no longer trusts userId alone
  // (main.py's websocket_endpoint), and nginx needs this same token to
  // route the connection to the same backend process as this user's HTTP
  // traffic in the multi-process setup. Browsers' native WebSocket API
  // can't set custom headers on the handshake, so it goes as a query
  // param instead. Omitting this is exactly why connections were
  // silently failing to establish.
  // One-time ticket when we have one (see backend ws_ticket.py): the long-lived session token then stays out of URLs and logs.
  if (ticket) return `${wsScheme}//${window.location.host}/ws/${userId}?ticket=${encodeURIComponent(ticket)}`
  return `${wsScheme}//${window.location.host}/ws/${userId}?token=${encodeURIComponent(authToken || '')}`
}

// NOTE on escapeHtml/escapeJsString (old config.js): those existed
// because the legacy app built HTML via template strings and inline
// onclick="fn('...')" handlers. JSX escapes text content by default, and
// this app never builds inline string-interpolated event handlers -- so
// that whole class of manual escaping is structurally unnecessary here,
// not just "not yet ported". Keep it that way: don't reach for
// dangerouslySetInnerHTML with server data without re-introducing a
// real, reviewed sanitizer.
