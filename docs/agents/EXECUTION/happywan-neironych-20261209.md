# HappyWan — native Neironych adapter

Baseline: `4fd3a500bb4188770cf87111ff62463a4713d34d` on main. The provider client already supports native submit, status and MP4 download. ROXY has separate authenticated quote, outbox, reference storage and repeat flows. HappyWan is missing from those product flows. Open ROXY PR #700 concerns winter visuals.

Neironych source: `ee5a1f98c54563e7c35b5bee81ef97889e759fdb`. Public catalog advertises base HappyWan. The reviewed native modes are text, ordered mixed references and edit. The partner-visible status field is `usage.billed_seconds`; provider-internal exact usage is first reconciled by Neironych. Frame modes remain gated pending a paid smoke test.

1. Reproduce the missing native transport with a mock HTTP request.
2. Extend the existing client and normalize the HappyWan payload without changing Seedance or KIE. Verify token indices, valid reference order, mode bounds, failure before POST and the existing status/download contract.
3. Connect the product only after an owned-media recipe and the retail quote/settlement are available. No database or admin changes in the transport slice. Existing provider request IDs remain the trace seam; keep credentials and signed URLs out of logs. Rollback is a branch revert.

The transport tests exercise native HTTP and contract validation. Wallet/DB, saved media ownership, idempotent product admission, quote/reconciliation, Telegram/Mini App/web, trends/history, production and delivery acceptance remain separate release gates. No local rates or model availability changes are needed for transport.

Local verification: initial regression reproduced missing HappyWan dispatch. Expanded mock/contract suite: 116 passed; three existing Kling database tests could not connect to local PostgreSQL. Ruff passed for all changed Python files. Exact-head GitHub Actions and paid live media smoke are release gates.

Preparation refresh: candidate combines the original transport-only patch with exact main `fd572f3be3358f68f6c996532c1f60121018578d`. No public model, retailer pricing, queue target, authorized-reference handling or user-switching changes are included. Keep this PR a draft while validating the mocked provider contract; a live paid end-to-end result and approved contract economics are separate product-release gates.


## 2026-12-11 product audit and implementation increment

- Existing shared generation admission, versioned pricing, PostgreSQL outbox, reference library, Neironych immutable submission and finalizer were reviewed. Public model not enabled: all product surfaces must use one quote/debit policy.
- Connected HappyWan to native worker dispatch and translated ROXY canonical image/video/audio slots to native fields, preserving order and duplicates. Registered exclusive Neironych routing with compatibility for the historical provider settings migration.
- Added a Decimal billing primitive for measured output plus measured input video milliseconds; it rejects missing/invalid durations, too many slots and non-finite/non-positive rates. It is not yet wired into wallet admission; do not activate the product using the generic 2x surcharge.
- Verified at `a316e54a809a69df2d24cae76169abebc6288d2d`: standalone Python on the test seam, without database/provider calls: four changed Python files compiled, nine isolated tests passed (including invalid-input subtests). The newly added repository pytest worker/replay and routing tests still require exact-head CI. No paid request, production database or deployment.
- Main synchronization: the only merge conflict was concurrent top-of-file CONTEXT.md additions. Preserve both entries and all main changes; do not overwrite other PRs. 
- Remaining acceptance: register gated model and UI schema, explicit operator-owned ROX rates, trusted ownership and server-measured duration throughout quote/create/batch/trends, inherited edit duration, repeat/history slot preservation, end-to-end wallet/outbox/media delivery tests, all required CI checks, authorized paid smoke and production SHA verification.


## Product integration — 2026-12-11

Added the gated HappyWan product to the existing model registry, routing, UI schema, wallet quote/create path, reuse actions, tariff publication and trends. The canonical contract preserves reference order; measured, owner-scoped video duration is priced together with output duration. Editing uses a single input video and inherits its length. Trend templates with user video references are estimates; launch requires an exact server quote. Existing v1 trend template limits remain (16 images/named slots), while direct creation supports 50 photos, 10 videos and 10 audio files.

Verification: 147 tests passed; two Kling tests could not connect to the deliberately disconnected test database. TypeScript typecheck passed after fixes. Exact-head CI and authenticated provider smoke remain necessary.

Release guard: HAPPYWAN_ENABLED defaults to false. Explicit positive retail rates for every resolution in the existing tariff registry and a Neironych API key are required. No fabricated production pricing or paid generation. Verify account entitlement, quote/debit/refund and delivery against the actual provider before public enablement.

Follow-up verification: isolated PostgreSQL 16 and Redis initialized on temporary loopback ports; Alembic upgrade head succeeded; 143 selected tests passed, including actual owner isolation, measured quote, stale quote rejection, wallet debit, Neironych-only route, durable outbox and idempotent refund. Temporary services stopped. No production DB or provider calls.

User-approved retail pricing (2026-12-11): 480p 10 RUB/s, 720p 25 RUB/s, 1080p 45 RUB/s, using the existing 1 ROX = 1 RUB product denomination. Base per_second = 25 (720p). Added to canonical generation tariff defaults; published admin model overrides retain precedence. Public enablement still requires CI and authenticated provider delivery smoke.
