# 0003 Several backend processes ("slots") with sticky placement in the token

Status: Accepted

## Context

Python runs one event loop per process. Long-lived connections (WebSockets, terminals, desktops) are held in process memory, so all requests of one user must reach the process that holds them.

## Decision

Run N backend containers. At sign-in, pick the least-loaded live slot and put its number into the session token. nginx reads the slot from the token and proxies there, without a lookup. Slots publish heartbeats; when a slot is gone, the next GET of its users moves their session to a live slot (`slot_failover.py`).

## Consequences

- Scales with cores on one host; no shared in-memory state between slots.
- Users are not rebalanced after sign-in, so one slot can be busier than others.
- Open connections on a dead slot are lost and must be reopened.
