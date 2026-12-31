# Booth Design System — House Lights

House lights is the sole signed-in design system for Booth. Public **Landing (`/`)** and **Auth (`/login`, `/register`, `/reset-password`)** keep their own styles and theme toggle; `html.house` is applied only while `WorkspaceShell` is mounted.

## Palette (flat charcoal, zero shadows/gradients/blur)

| Token | Value | Use |
|---|---|---|
| `--hl-page` | `#1c1d1f` | Page canvas, input surfaces, recessed rows |
| `--hl-bar-bottom` | `#141517` | Phone bottom nav bar, drawer chrome, table header bar |
| `--hl-raised` | `#2b2d30` | Cards, panels, modals, Activity drawer |
| `--hl-button` | `#45484d` | Ghost / secondary buttons |
| `--hl-line` | `#45474b` | `1px` borders and dividers |
| `--hl-field-edge` | `#7d7f82` | Visible input/select edges and hover borders |
| `--hl-white` | `#f1f1ef` | Primary text, primary action buttons, active pills/tabs |
| `--hl-soft` | `#c6c7c4` | Secondary text, labels, metadata |
| `--hl-ink` | `#141414` | Text on `--hl-white`, `--hl-problem`, and `--title-colour` |
| `--hl-problem` | `#f2a79b` | Destructive confirms (`bp-pill-danger`), warnings, `Offline`, `Suspended`, `Low Disk Space` |

- **Per-title accent (`--title-colour`):** Computed on the server from the poster and stored in `title_facts` (tested for ≥ 5.5:1 contrast against `--hl-ink`). Applied only to title artwork, the player scrub line, and download progress fills — never to vault titles or global chrome.
- **No decorative effects:** Zero `box-shadow`, `backdrop-filter`, `text-shadow`, or CSS gradients inside signed-in pages, drawers, modals, menus, or player controls.

## Typography, Radii & Targets

- **Font:** `Ubuntu Sans` (Latin + Latin Extended variable `.woff2` in `backend/static/fonts/` with `UBUNTU-SANS-LICENSE.txt`) everywhere inside `html.house`.
- **Sizes:** `14px` minimum for all visible text (`15–16px` body/controls, `16px` inputs to avoid iOS zoom). Tabular numerals for sizes, counts, speeds, dates, and ratios.
- **Radii:** `--hl-r-card: 18px`, `--hl-r-btn: 14px`, `--hl-r-quiet: 12px`, pills `999px`.
- **Targets & Focus:** Minimum `44px` height/width on all buttons, links, tabs, inputs, selects, and table title triggers. `:focus-visible` uses a `2px solid var(--hl-white)` outline with `2px` offset (`--hl-ink` on `--title-colour`).
- **Motion:** Subtle opacity transitions only; completely disabled under `prefers-reduced-motion: reduce`.

## Layout & Navigation

- **Source layout (`frontend/src/house/`):**
  - `shell/`: `HouseShell`, `HouseTopBar`, `HouseBottomBar`, `HouseAccountMenu`, `shellModel.ts`
  - `home/`: `HouseHome`, `homeModel.ts`
  - `library/`: `HouseLibrary`, `libraryModel.ts` (Posters / List / virtualized Table)
  - `title/`: `HouseTitlePage`, `titleModel.ts`
  - `search/`: `HouseSearch`, `searchModel.ts` (grouped titles + full file list + virtualized Table)
  - `downloads/`: `HouseDownloads`, `downloadsModel.ts` (Cards / virtualized Table)
  - `player/`: `HousePlayer`, `controls.ts` (custom controls over shared `usePlayback`)
  - `ui/`: `Artwork.tsx`
- **Remaining signed-in views (`frontend/src/features/`):** `AccountView` (includes mandatory TMDB attribution), `ActivityDrawer` (no theme toggle), `MaintenanceView` (Cards / unified virtualized Table), `AdminView` & `EditUserModal` (virtualized users table), `VaultModal`, `SettingsModal`, `DeleteConfirmModal`, `ReleaseDetailModal`, `PreviewLightbox`.
- **Data tables (`components/ui/VirtualDataTable.tsx`):** Zero-dependency wrapper over `@tanstack/react-virtual` and Radix `DropdownMenu` supporting global search, per-column filters (`text`, `select`, `number-min`, `boolean`), multi-type sorting (nulls last), persisted column chooser (`localStorage` + `Reset columns`), virtualization above 40 rows, and responsive stacked mobile cards (`< 820px`).

## Vault & Privacy Rules

- Public Landing (`/`) and Auth (`/login`, `/register`, `/reset-password`) never mention or hint at the vault or adult content.
- When locked, adult titles, covers, counts, colours, and categories are absent from every list and return `404` identically to unknown titles.
- Locking immediately aborts preview fetches, clears lightbox/preview images and table filters (`resetFiltersKey`), drops adult rows, and closes any open adult player.
- Adult titles never send names to TMDB and never put titles in URLs or page titles.
