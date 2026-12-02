# Google OIDC web login

- Baseline main: ecd1dbde524e66954af3052c3db6f8984be591b0.
- Scope: first-party /login, Google provider adapter, signed token with audience/issuer/nonce, single-use state, PKCE, explicit linking, stable subject, same canonical wallet and no email-based merge. Audit linking with actor, account, provider, outcome and request ID; no tokens in events.
- Acceptance: Google button only when configured on canonical host, signature and claim checks, expired/reused state rejected, explicit linking cannot steal another wallet, registration bonus once, Telegram/Yandex unchanged.
- Verification: initial head d2c3f0c had 2046 passed and one obsolete provider-list assertion. Updated assertion at 655ad67; CI stopped in npm install with EIDLETIMEOUT, three other workflows passed. Review fixes add typed adapter, link audit, ledger. New exact-head CI and real-provider callback verification pending.
- Rollout: configure server-side credentials securely, require all CI/review gates, deploy exact merged SHA, verify /config, Google redirect and real account sign-in/link. Do not expose secrets or change existing public host. No new schema migration. Rollback by reverting release or disabling Google credentials via authorized operator.
- Guidance: KSU AGENTS, Bambale0/skills TDD/review, claw and dev-agents-pack incremental delivery, wondelai technical documentation, anthropics webapp-testing, agentskills AGENTS (no OAuth-specific guidance); local .agents not in tree.
