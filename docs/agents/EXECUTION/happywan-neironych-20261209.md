# HappyWan — native Neironych adapter

Baseline: `4fd3a500bb4188770cf87111ff62463a4713d34d` on main. The provider client already supports native submit, status and MP4 download. ROXY has separate authenticated quote, outbox, reference storage and repeat flows. HappyWan is missing from those product flows. Open ROXY PR #700 concerns winter visuals.

Neironych source: `ee5a1f98c54563e7c35b5bee81ef97889e759fdb`. Public catalog advertises base HappyWan. The reviewed native modes are text, ordered mixed references and edit. The partner-visible status field is `usage.billed_seconds`; provider-internal exact usage is first reconciled by Neironych. Frame modes remain gated pending a paid smoke test.

1. Reproduce the missing native transport with a mock HTTP request.
2. Extend the existing client and normalize the HappyWan payload without changing Seedance or KIE. Verify token indices, valid reference order, mode bounds, failure before POST and the existing status/download contract.
3. Connect the product only after an owned-media recipe and the retail quote/settlement are available. No database or admin changes in the transport slice. Existing provider request IDs remain the trace seam; keep credentials and signed URLs out of logs. Rollback is a branch revert.

The transport tests exercise native HTTP and contract validation. Wallet/DB, saved media ownership, idempotent product admission, quote/reconciliation, Telegram/Mini App/web, trends/history, production and delivery acceptance remain separate release gates. No local rates or model availability changes are needed for transport.

Local verification: initial regression reproduced missing HappyWan dispatch. Expanded mock/contract suite: 116 passed; three existing Kling database tests could not connect to local PostgreSQL. Ruff passed for all changed Python files. Exact-head GitHub Actions and paid live media smoke are release gates.

Preparation refresh: candidate combines the original transport-only patch with exact main `fd572f3be3358f68f6c996532c1f60121018578d`. No public model, retailer pricing, queue target, authorized-reference handling or user-switching changes are included. Keep this PR a draft while validating the mocked provider contract; a live paid end-to-end result and approved contract economics are separate product-release gates.
