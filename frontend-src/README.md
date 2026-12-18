# App Base frontend

React 18 + TypeScript + Vite + Tailwind CSS, Radix primitives, TanStack Query, Zustand, Motion and Lucide icons. It talks to
the FastAPI backend over `/api/...` and the per-user WebSocket `/ws/{userId}`; remote sessions use `/ws/remote/{serverId}`.

## Where things are

| Path | |
|---|---|
| `src/app/product.tsx` | **the one file a product edits to become itself**: name, mark, tagline, its tabs, its block on Home, its Configuration sections, its Quick-tour steps |
| `src/app/registry.ts`, `src/app/register.ts` | what a product teaches Team Workspace (library kinds, share types, discussion targets, "my data") |
| `src/components/layout/` | the shell: navigation, top bar, command palette, tour |
| `src/components/ui/` | the shared kit: `SubTabs`, `PageHero`, `kit.tsx` (Panel, Kpi, Seg, Skeleton, ErrorBox), dialogs, pickers |
| `src/components/personalize/` | themes, pointer effects, cursor styles |
| `src/features/home`, `workspace`, `monitoring`, `infra`, `remote`, `configuration`, `admin`, `logs` | the platform's tabs |
| `src/lib/` | API client (`api.ts`), text-field behaviour, full-screen helpers |

Every tab starts with its sub-tab bar (no title card above it), so the bars line up and nothing jumps when switching tabs;
`testkit/e2e/motion.py` checks this.

## Development

```bash
npm install
npm run dev        # Vite on :5173, proxies /api and /ws to $API_TARGET (default http://localhost:8000)
```

## Production build

```bash
npm run build      # eslint, TypeScript, Vite, precompression -> dist/
node scripts/check-terminal.mjs    # the terminal's screen model
node scripts/contrast.mjs          # colour contrast of every theme
```

`vite.config.ts` sets `base: '/static/'`: the backend serves `dist/` at `/static` and its `index.html` at `/`.
