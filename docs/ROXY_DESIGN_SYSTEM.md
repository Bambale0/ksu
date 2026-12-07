# ROXY Mini App — Next.js + React

Status: canonical customer application architecture.
Last synchronized: 2026-11-23.

## Source of truth

There is exactly one customer UI source tree:

`frontend/mini-app/`

The customer app uses:

- Next.js 16 App Router;
- React 19;
- TypeScript;
- static export (`output: "export"`);
- Telegram WebApp SDK;
- FastAPI only as API + static host in production.

`app/web/mini_app/` is **not source code**. In git it contains only a README marker. During the Docker build that directory is deleted and replaced with `frontend/mini-app/out`.

Do not put HTML, JavaScript, TypeScript, CSS, images or compatibility shims for the customer app into `app/web/mini_app/`.

## Why the old app was removed

The previous Mini App rendered a large vanilla HTML shell and then mounted multiple JavaScript/CSS layers over it. This caused:

- legacy screens flashing during startup;
- duplicate routing and navigation;
- duplicate home/dashboard implementations;
- CSS override chains;
- hidden runtime dependencies between feature modules;
- obsolete UI contracts keeping dead files alive.

That architecture was deleted, not hidden. There is no compatibility layer between the old customer DOM and the new app.

## First paint contract

The first customer-visible frame is the React ROXY splash.

Before data is ready, the application renders only `<Splash />`. Old home, Creator Economy, old shell navigation and old builder DOM do not exist in the exported HTML/runtime.

Forbidden customer UI concepts include:

- `app.js` / `shell.js` / `studio-shell.js` as customer entrypoints;
- `roxy-approved-home`;
- `roxy-theme-compat`;
- `Creator Economy / Как заработать ROX` onboarding block;
- late CSS override layers;
- a second primary navigation implementation.

## Design tokens

Canonical tokens live in `frontend/mini-app/app/globals.css`.

| Role | Value |
| --- | --- |
| Background | `#0B0B10` |
| Deep background | `#07070B` |
| Violet | `#9B5CFF` |
| Pink | `#FF5FB7` |
| Text | `#FFFFFF` |
| Muted | `#A6A6B3` |
| Success | `#72DBA2` |
| Danger | `#FF8298` |

Winter 2026 uses the user's revised premium ROXY art direction: dark violet glass, restrained crystal frost and two independently moving layers of sparse, faceted snowflakes. The single compact upper frost strip replaces the photographic fir and both redundant garlands; the brand/balance row remains clear and sticky. The glass dock retains six native destinations, side carousels and the centered Create control; its new faceted violet gem is decorative, with a live HTML label and icon fallback. Crystal video is a bounded reflection, not a replacement for the button. Original user-supplied H.264 media files remain shipped; snowfall and two first-card frame clips play at subtle opacity, with the crystal clip constrained to its button. The fir video is not mounted under the revised clean-header design. Visible motion pauses outside viewport, when hidden or with reduced motion. The prismatic card bezel is narrow and includes fine frost and two icy corners; real photos, videos, prices, edit/delete controls and all routes remain intact. No product media is tinted. Approved startup, public landing and admin are unchanged. Native source videos remain 24 fps and 480–1280 pixels; no 4K or 150 fps claims.

The 2026-12-07 festive follow-up replaces the vector-only upper strip with source-derived photographic fir in responsive violet mobile/wide WebP variants, silver-lilac bells and snow trim. It retains two snow depths and the stable Create gem, with one reserved upper strip and no oversized bottom gifts or duplicate lower garland. The dock uses only a narrow photographic edge; the media aperture remains independent. Four local WebP assets total about 103 KiB; the original TanyaAPI deployment is unchanged. Current source dimensions are not native 4K.

The design is dark-first. Violet is the main action language, pink is a brand accent. The separate unauthenticated film-mosaic landing uses chrome-lilac art while the Telegram Mini App retains its tested native chrome. Gold and Telegram blue are not part of customer chrome.

## Public website / Mini App separation

The marketing website at `/` is an independent, FastAPI-served HTML/CSS site owned by `app/web/site/`. Its static assets are served from `/site-assets/`. Public routes and product copy are documented in `docs/ROXY_PUBLIC_SITE.md`.

The Next.js customer Mini App is owned exclusively by `frontend/mini-app/`, compiled into `app/web/mini_app/` and mounted at `/mini-app/`. The public website must **not** import, mount, embed, depend on or modify the Mini App UI, theme, auth or build artifacts. It may link to the app as a separate destination. The obsolete public `/landing/` route is removed and returns 404.

Any already-existing browser guest components inside the Mini App are outside this website change and remain untouched. App behavior requires a separately authorized change.

## Primary navigation

The canonical React customer app owns six primary destinations in this order:

1. `Каталог` (canonical Home)
2. `Лента`
3. `Создать`
4. `ИИ ЧАТ` (`/mini-app/?route=ai-chat`)
5. `Партнёры`
6. `Профиль`

`Создать` remains the highlighted creation action. History remains accessible from the account/catalog. The AI CHAT route contains the existing assistant tools, not a new conversation service: PINTEREST AI, image/video descriptions, video scenario and batch generation. Their standalone routes and server pricing are unchanged. The catalog retains generation launchers, trends, AI Reference and account services, without duplicating assistant cards.

## Main product surfaces

The current React implementation includes:

- Home with ROXY hero, format launchers and recent works;
- Catalog with backend model catalog and community works;
- Create with schema-driven model controls;
- generation result preview;
- History;
- Profile with Telegram identity, private works and public publications;
- Wallet/payment sheet;
- onboarding;
- image, video and audio/media rendering.

Additional product capabilities must be implemented as React components/screens inside this tree. Do not revive the deleted vanilla modules to add a feature back.

## Generation contract

Frontend model behavior is backend-driven:

- model catalog: `/api/v1/generations/models`;
- quote: `/api/v1/generations/quote`;
- create: `/api/v1/generations`;
- detail/polling: `/api/v1/generations/{id}`;
- media upload: `/api/v1/uploads/kie`.

The React app renders fields from each selected model's `ui_schema`.

Rules:

- do not hard-code provider capabilities into React;
- do not show a setting that the selected model does not expose;
- persist selected model and compatible drafts locally;
- preserve model scenario rules and billing duration;
- audio/music is a real model family, not a placeholder.

## Profile/privacy contract

The profile has separate `Работы` and `Публикации` surfaces.

- private works may show the owner's prompt;
- public/profile publications never expose the prompt;
- publishing uses `prompt_visible: false` and `references_visible: false`;
- Telegram photo/name/username are used when available.

## Telegram contract

`frontend/mini-app/lib/telegram.ts` owns Telegram integration:

- `initData` authentication headers;
- `ready()` and `expand()`;
- `BackButton`;
- haptic feedback;
- content safe area;
- stable viewport;
- header/background/bottom-bar color `#0B0B10`.

All interactive phone controls must remain at least 44 px. `prefers-reduced-motion` must remain supported.

## Build and deployment

The production Dockerfile has two stages:

1. Node 22 builds `frontend/mini-app` with `next build`.
2. Python runtime installs the backend, removes the repository marker directory and copies the static Next export to `app/web/mini_app`.

FastAPI continues serving `/mini-app`, so the Telegram WebApp URL does not change and no permanent Node process is required on the VPS.

## Quality gates

Every customer-app change must pass:

```bash
cd frontend/mini-app
npm install --no-audit --no-fund
npm run typecheck
npm run build
```

and from repository root:

```bash
python scripts/check_roxy_release.py
pytest -q tests/test_next_mini_app_contract.py
```

CI also runs backend migrations and the full Python regression suite.

## Contribution rule

Never restore the deleted customer application as a compatibility shortcut.

If a capability from the historical app is needed, implement it in React and call the existing backend API. The backend is the reusable production layer; the deleted DOM/CSS/vanilla customer shell is not.

## Trend carousels

Live trends, ready scenarios and category preview rails share `TrendCarousel`. Tracks keep native horizontal touch/trackpad scrolling and snap to cards, with browser scrollbars hidden in both Chromium/WebKit and Firefox. Desktop controls advance by card and disappear when there is no overflow; the full selected category remains a vertical two-column gallery. Reduced-motion preferences are respected. No autoplay or duplicated cards.
