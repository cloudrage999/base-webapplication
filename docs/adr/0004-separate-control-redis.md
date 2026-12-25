# 0004 A separate Redis for sessions and placement

Status: Accepted

## Context

Redis runs with `noeviction`: when it is full, writes fail. If sessions shared that Redis with data written by product features, a feature that filled memory would also stop everybody from signing in.

## Decision

Sessions, tickets and slot heartbeats live in a small second Redis (`redis-ctl`, `CONTROL_REDIS_URL`). Without that variable the backend uses one Redis for both.

## Consequences

- A full data Redis degrades features, not sign-in.
- One more container to run and back up (its content is rebuildable: users sign in again).
