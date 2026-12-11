# HappyWan public feed repeat

Baseline `e366cd0`. Existing feed publication already authorizes repeat with viewer-owned media without a checkbox. The text bot still used direct launch with author inputs, while the shared composer counted distinct media rather than ordered HappyWan slots.

1. Add regression tests for Telegram legacy launch, duplicate source and replacement slots, and author references excluded from replay. Test branch baseline `e385074`; CI verification pending.
2. Link the Telegram callback to the existing shared web/Mini App composer. Refuse old direct HappyWan replay at the service boundary. No new endpoints, flags, database migration, or prices.
3. Count HappyWan source slots exactly, but transfer no input URL. Resolve references by viewer ownership and preserve per-kind attachment order. Real replacement video timing remains server-verified. Private source validation remains in the existing publication lookup; visibility opt-ins for separately shared examples are unchanged.
4. Require the exact PR checks and protected production build. Validate live revision and catalog read-only. No paid QA or provider calls. Roll back by reverting the release commit.

Guidance: KSU tracked `.agents` skill/index files not available via connector; repository `.clinerules` test-driven-development and writing-plans, Bambale0/skills engineering/tdd, Claw evidence-first workflow, wondelai clean-code, Dev Agents QA route checklist, agentskills practical examples, Anthropic webapp-testing for the existing browser entry verification. No external scripts executed.
