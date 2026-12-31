---
name: muuvies-frontend
description: React 19 + TypeScript + Vite frontend in frontend/src, House lights design system (src/house/), VirtualDataTable over @tanstack/react-virtual, Vite build into backend/static/app, motion with reduced-motion rules, shared Modal, AbortController cancellation, and Vault hygiene. Use whenever editing frontend/, DESIGN.md, or anything served under /static.
---

# Muuvies Frontend Skill

Follow these rules when changing components, styles, motion, or the frontend build.

## 1. Source vs. Build Output
- **Source lives only in `frontend/src/`** (`package.json`, `vite.config.ts`, and `index.html` sit in `frontend/`):
  - `App.tsx` / `router.tsx` / `routerViews.tsx`: TanStack Router (`/` landing or House Home, `/login`, `/register`, `/reset-password`, `/library`, `/title/$titleId`, `/search?q=&cat=&fmt=&sort=&page=`, `/downloads`, `/maintenance`, `/admin`, `/account`, `/settings`, and `?watch=` player deep-link). `LandingPage` and `AuthPage` keep theme toggle (`html.dark`, `localStorage` `theme`); `WorkspaceShell` applies `html.house` strictly while mounted.
  - **House lights views (`src/house/`):** `shell/` (`HouseShell`, `HouseTopBar`, `HouseBottomBar`, `HouseAccountMenu`), `home/` (`HouseHome`), `library/` (`HouseLibrary`), `title/` (`HouseTitlePage`), `search/` (`HouseSearch`), `downloads/` (`HouseDownloads`), `player/` (`HousePlayer` over shared `features/player/usePlayback`), `ui/Artwork.tsx`.
  - **Shared signed-in views (`src/features/`):** `account/AccountView.tsx` (TMDB credit line), `shell/ActivityDrawer.tsx` (no theme toggle), `maintenance/MaintenanceView.tsx`, `admin/AdminView.tsx` & `EditUserModal.tsx`, `vault/` (`VaultModal`, `SettingsModal`, `usePasskeyFlow`), `downloads/` (`DeleteConfirmModal`, `Storyboard`, `useStoryboardPreview`, `queue.ts`), `search/` (`ResultRow`, `ReleaseDetailModal`, `PreviewLightbox`, `SubtitleFinder`, `LibrarySubtitles`, `useSearch`, `usePreviews`, `useAdultCover`, `release.ts`, `seriesGroups.ts`, `liveSearch.ts`, `libraryFilter.ts`).
  - **Shared UI (`components/ui/`):** `Modal.tsx` (Radix `Dialog`), `RowActionMenu.tsx` (Radix `DropdownMenu`), `SegmentedTabs.tsx` (Radix `Tabs`), `InfoTooltip.tsx` (Radix `Tooltip`), `VirtualWindowList.tsx` & `VirtualDataTable.tsx` (`@tanstack/react-virtual` + `tableModel.ts` with row/column filters, sorting, persisted column chooser, `resetFiltersKey`), `LoadingBar.tsx`, `Icons.tsx`.
  - **Public Landing (`features/landing/`):** `corridor/` (3D Z-axis corridor hero & diorama showcase).
  - **Styles (`styles/`):** `tokens/_fonts.scss`, `themes/_light.scss` & `_dark.scss` (Landing/Auth), `themes/_house.scss` (House lights flat charcoal theme), `components/_primitives.scss` (shared primitives & `vdt-*` base table styles), `workspace.scss`, `auth.scss`, `motion.scss`.
  - **Data & types:** `lib/api.ts` (`apiFetch`, `ApiError`), `lib/schemas.ts` (RHF + Zod), `types/api.gen.ts` (generated from `frontend/openapi.json` via `backend/scripts/export_openapi.py` + `pnpm gen:api`), `types/api.ts`.
  - **Motion:** `motion/gsap.ts`, `motion/useSmoothScroll.ts` (Landing only), `motion/useStaggerIn.ts`.
- **`backend/static/app/` is Vite build output.** It is gitignored and built for production only inside the Docker image. Never commit or hand-edit it.
- **`backend/static/fonts/`** holds only active fonts (`ubuntu-sans-latin*` + license for House lights; `geist-latin`, `newsreader-latin`, `red-hat-text-latin`, `ubuntu-latin-*`, `jetbrains-mono-latin` for public Landing/Auth). Everything under `backend/static/` is public: never put seedbox details in it (`test_static_assets_contain_no_seedbox_details`).
- No Tailwind, no `?v=` cache-busting, no `node --check`.

## 2. Design and Motion Rules (`DESIGN.md`)
- House lights (`html.house`) uses `--hl-*` tokens in `styles/themes/_house.scss`: flat charcoal surfaces, `Ubuntu Sans`, `14px+` text, `44px+` touch targets, `2px` white `:focus-visible` rings, zero shadows/gradients/blur.
- `--hl-problem` (`#f2a79b`) and `bp-pill-danger` / `ws-detail-badge.is-problem` are reserved for destructive actions and problem states (`Offline`, `Suspended`, `Low Disk Space`, unsafe file warnings).
- Title colours come from server `title_facts` as `--title-colour` only (never on vault items or global chrome).
- Every dialog uses `Modal` (Escape, backdrop press that starts and ends on the backdrop, focus in and out, scroll lock).
- Under `prefers-reduced-motion`: no Lenis, static catalog grid, no reveals/staggers/modal animations.
- Landing, `/login`, and `/register` never name or hint at the vault or adult content.
- `hls.js` stays a lazy `import('hls.js')` loaded only when an HLS stream opens.

## 3. Network and UI State Hygiene
- **State & RTK Query:** Shared client state (`auth`, `vault`, `theme`) lives in `src/app/` slices (`store.ts`, `hooks.ts`); server data uses RTK Query (`src/app/api.ts`) wrapping `apiFetch` (`credentials: 'same-origin'`). Use `createAsyncThunk` only for one-off multi-step flows (login, passkeys, vault unlock/lock).
- **Cancellation:** Abort in-flight searches, suggestions, prefetches, and preview fetches via RTK Query `.abort()` / `AbortController` on new queries, keystrokes, and unmount.
- **Polling & invalidation:** Telemetry and queue poll every 5 s in `useTelemetryQueue` with `pollingInterval: 5000` and `skipPollingIfUnfocused: true`. Mutations invalidate `Queue` / `Telemetry` / `Maintenance` / `Activity` / `Library` tags.
- **Tables:** Use `VirtualDataTable` for tabular views so large datasets virtualize cleanly (> 40 rows), expose row/column filters & persisted column chooser, collapse to stacked cards on mobile (`< 820px`), and clear filters on Vault lock via `resetFiltersKey`.
- **Vault lock:** Invalidate `Manifest`, `Playback`, `Maintenance`, `Telemetry`, `Queue`, and `Search`; abort preview/adult fetches; clear lightbox/preview images, adult rows, and table filters; close adult players.

## Verification
```bash
cd frontend && pnpm lint && pnpm typecheck && pnpm build && pnpm test
.venv/bin/python -m pytest -q
```
Preview with `.venv/bin/python -m uvicorn` on `127.0.0.1:8899` (temporary `DATA_DIR` and `DATABASE_URL`). Never run `docker compose up` in a dev checkout on the same host as production. Check desktop (`1440x900`), mobile (`390x844`), and `prefers-reduced-motion` (zero console errors, zero overflow, zero `< 14px` text, zero `< 44px` targets, zero shadows/blur/gradients), and confirm Landing `/` and `/login` remain untouched.
