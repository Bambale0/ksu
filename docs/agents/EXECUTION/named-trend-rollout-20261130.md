# Named reference rollout — review-first preparation

Production #673 is opt-in. Existing recipes do not automatically acquire named
slots. The 2026-11-30 aggregate audit found 643 active trends (638 v1, 5 v2),
476 v1 prompts with numbered tokens, and no configured v1 named schemas.
A raw SQL approximation is not proof of compatibility: the server normalizer
may adjust provider capacity and minimum requirements.

Use `python -m scripts.audit_named_trends` for a read-only audit. The
`--details` report includes trend IDs, updated timestamps and neutral proposed
schemas, but never prompts, media URLs or user data. It requires a database
connection and starts a read-only transaction. It cannot apply changes.

Candidates preserve the entire normalized legacy recipe other than the
new reference schema; the existing minimum/maximum, required videos, model,
billing settings, prompt and provider parameter mapping at both bounds must
match. Do not infer labels such as "person" or "clothing" from token numbers.
A required count increase, unsupported reference, pinned video, invalid
recipe or contract change must be reviewed separately. V2 workflows and
unnumbered legacy recipes remain unchanged.

Review proposals with an authorized admin, assign semantic roles, verify
current revision/recipe and save through the existing authenticated audited
trend editor. Do not bulk overwrite production JSON or bypass preset media
ownership checks. First activate a small reviewed set and verify UI, required
slot constraints and logs before expansion. Paid smoke tests are separate.

Evidence: production #673 and #683 deploy 46483623127. No new DB migration.
Guidance: KSU AGENTS and named-reference execution ledger; local .agents
paths not available remotely, .clinerules systematic-debugging used; primary
skills search for migration/TDD returned no matches; claw and dev-agents-pack
review checklists, wondelai release-it incremental rollout and anthropics
webapp-testing inspected; agentskills search provided no applicable runtime
migration guidance. No tests are claimed passed before CI.
