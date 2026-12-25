# 0002 Opaque session tokens in Redis, not JWTs

Status: Accepted

## Context

Administrators must be able to end a session at once (deactivation, password reset, role change). Self-contained tokens cannot be revoked before they expire without a deny-list, which is a session store anyway.

## Decision

A session token is 256 bits of randomness prefixed with the slot and user id (`<slot>.<user_id>.<random>`). The session data lives in Redis under the token with a sliding 24-hour expiry. The browser sends it as a bearer header. WebSockets use single-use 30-second tickets so the token never appears in a URL.

## Consequences

- Instant revocation and role changes (the role is rewritten in every live session).
- Every request needs a Redis lookup; Redis is a hard dependency of sign-in.
- Because the token is a header and not a cookie, cross-site requests carry no credentials; there is no CSRF token to manage.
