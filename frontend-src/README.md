# Market Simulator — Frontend (React / TypeScript rewrite)

Modernized frontend for Market Simulator Web. Replaces the vanilla-JS
`frontend/` folder with React 18 + TypeScript + Vite + Tailwind CSS +
shadcn-style Radix primitives + TanStack Query + Zustand + Motion +
Lucide icons. Talks to the **same, unmodified** FastAPI backend over the
same `/api/...` REST routes and `/ws/{userId}` WebSocket.

## Migration status — Phase 1 of N

This is a deliberately staged migration, not a big-bang rewrite, because
the legacy app is ~14,000 lines of tightly-coupled, protocol-specific
frontend logic (MMTP session state, bulk order generation, hub/DB config
CRUD, admin user management) that deserves to be ported with real
attention to each module rather than approximated in one pass.

**Done (this delivery):**
- Full build tooling: Vite, TypeScript, Tailwind (design tokens carried
  over 1:1 from the old `styles.css` `:root` block — same palette, same
  font), path aliases.
- Auth: login, hCaptcha *and* self-hosted "simple" arithmetic captcha
  (shown only after a first failed attempt, matching the backend's
  `CAPTCHA_REQUIRED_AFTER_ATTEMPTS=1`), forced password-change flow,
  "remember me" (same cleartext-localStorage trade-off as before —
  see the comment in `src/components/auth/LoginPage.tsx`), logout with
  the "end session vs. keep session" choice.
- Shared modal system: `confirmDialog()` / `promptDialog()` replace the
  old `ui-modals.js` `showAppConfirm()`/`showAppPrompt()`; `sonner`
  toasts replace the old `window.alert()` override.
- App shell: header, tab navigation, per-tab content with a light Motion
  transition.
- **Dashboard tab**: full parity — live status tiles polled every 5s,
  admin-only shared Kafka dashboard link, scoped "My Kafka Activity" for
  everyone else.
- **Logs tab**: full parity — role-based columns/filters, pagination,
  10s auto-refresh toggle. (React's diffing makes the old `logs.js`'s
  "only rebuild the panel shell once per role" optimization unnecessary
  — see the comment in `LogsTab.tsx` for why that whole mechanism could
  just be deleted rather than ported.)

**Not yet ported (shown as a placeholder tab in the new UI):**
Orders, Market View, Generate Orders, Configuration, Admin Panel. These
are the largest and most protocol-specific modules
(`orders-state/core/responses.js`, `generate-orders.js`,
`market-view.js`, `configuration.js`, `admin.js` — several thousand
lines each in places) and are next, in that rough priority order (Orders
and Configuration first, since Generate Orders and Market View depend on
live hub sessions those set up). The legacy frontend keeps working
side-by-side until each tab is migrated.

## Local development

```bash
npm install
npm run dev       # Vite dev server on :5173, proxies /api and /ws to
                   # http://localhost:8000 (see vite.config.ts) — run the
                   # real backend separately, no nginx/docker needed for
                   # frontend-only iteration.
```

## Production build

```bash
npm run build      # outputs dist/
```

`vite.config.ts` sets `base: '/static/'` deliberately: the backend mounts
its static files at `/static` (`main.py`: `app.mount("/static", ...)`)
and also serves `static/index.html` at `/`. Since `dist/` becomes the
contents of that same `static/` directory (see docker notes below), asset
URLs the built `index.html` emits (`/static/assets/...`) resolve exactly
the way the old `/static/js/*.js` references did — **no nginx.conf or
main.py changes are required**, only where the files backend serves at
`/static` come from.

## Docker / deployment integration

See the repo-root `docker-compose.yml` diff and `Dockerfile` in this
folder for the two ways to wire this in (a build stage inside
`backend/Dockerfile`, recommended, or a standalone build step ahead of
`docker compose build` — useful for your air-gapped deploy flow, since
building needs npm registry access and the target server doesn't).
