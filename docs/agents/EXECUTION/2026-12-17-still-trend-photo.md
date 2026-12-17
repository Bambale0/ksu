# Trend still-image probe recovery (2026-12-17)
- Baseline main: 6126eb8e93230f57f15a19a32660201b1d8cf08d.
- Four user JPEGs reproduced a synthetic 40 ms frame duration. Do not copy customer media into Git.
- New image uploads clear pseudo-duration only after local single-frame decode. Existing owner-scoped references with positive duration recheck local bytes and stored dimensions; missing files, video and animated inputs are not exempted.
- No changes to pricing, generation, media storage, or migrations. Frontend contracts unchanged; the same backend validates quote and run.
- Guidance: global .agents systematic debugging and regression prevention; KSU local instruction files unavailable through GitHub. Bambale0 skills and Claw for root-cause and minimal scope; dev-agents-pack for Python/QA layout; wondelai for release health; agentskills catalog and Anthropic webapp testing inspected (no frontend changes). Start baseline unchanged.
- Verify protected CI, exact deploy, and production readiness. No paid generation for testing. Roll back by reverting the patch through the normal release process.
