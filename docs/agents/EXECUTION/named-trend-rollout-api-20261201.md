# Staged named-reference rollout API

Follow-up to #684. The original proposal remains read-only. Add authenticated,
per-trend GET /api/v1/admin/trends/{id}/named-reference-plan and POST
/api/v1/admin/trends/{id}/named-reference-rollout. Only active candidates may
be enabled; require a fresh revision, explicit labels for all slots, existing
social.moderate authorization and confirmation, and an idempotency key.
The existing recipe validator runs before the row lock; the revision is
checked again under lock, ignoring only usage analytics. The write adds
only reference_schema to the latest payload; the admin ledger records the
operation. No bulk operation, authentication changes, or provider call.

No user-facing activation by deploying this code alone. Start with a
reviewed individual trend; verify fresh Mini App load and the owned-media
path without paid generation. Old open clients must reload the trend before
submitting named fields; do not silently map generic upload arrays to named
roles. Rollback individual changes via the authenticated trend editor,
removing the named schema while preserving the original recipe.
Never guess semantic labels or activate the 54 exceptions without review.

Tests cover proposal, role-only review, stale revision, usage preservation,
read-only plan and authorization failure. Exact-head and production gates
are required; no results claimed before CI. No schema migration.
