# KSU / ROXY production operations runbook

**Status:** synchronized with the current ROXY runtime and migration chain as of 2026-08-20.

This is the maintained operational source of truth for deployment, health checks, generation recovery, media durability, PostgreSQL backups, payment reconciliation, referral admission controls and incident response. Historical epic notes must not override this file.

## 1. Runtime topology

```text
Internet / Telegram
        |
        v
 HTTPS reverse proxy
        |
        v
 app :8000 --------------------------> PostgreSQL
   |                                  |-- users / wallets / payments
   |                                  |-- generation_outbox
   |                                  |-- media_assets / media_ingest_jobs
   |                                  |-- feed / partner / admin state
   |                                  |-- referral_events
   |
   +--> Redis -----------------------> rate limits / FSM / wake signals / telemetry
   |       |
   |       +--> generation-worker ------> Kie.ai
   |       +--> media-worker -----------> private S3-compatible bucket
   |
   +----------> payment-worker ---------> payment providers
   +----------> creator-partnership-worker

 backup-worker ----------------------> PostgreSQL
       |
       +-----------------------------> private db_backups volume
```

Current compose services:

```text
postgres
redis
app
generation-worker
media-worker
payment-worker
creator-partnership-worker
backup-worker
```

Only the HTTPS proxy should be public. PostgreSQL, Redis, the backup volume and product media storage remain private.

### Public callback routes

Telegram and provider callbacks currently include:

```text
POST /webhooks/telegram
POST /webhooks/kie
POST /webhooks/payments/cryptobot
POST /webhooks/payments/tbank
POST /webhooks/payments/yookassa
```

The primary hosted-card checkout callback uses the dedicated route documented in `PRIMARY_CARD_CHECKOUT.md` and `WALLET_PAYMENTS.md`. Callback authentication/signature validation remains mandatory where configured, and provider callback payloads are reconciled against authoritative provider/local state rather than trusted as the sole source of truth.

## 2. Production deployment

Preferred release path is the production GitHub workflow. It resolves an exact `main` SHA, requires the release checks to be green, creates and validates a pre-migration PostgreSQL custom-format dump, runs Alembic, recreates runtime services including `backup-worker`, and verifies health/release metadata.

The pre-deploy archive must be non-empty, parse through `pg_restore --list`, and receive a SHA-256 sidecar before migration proceeds.

Manual recovery deployment:

```bash
git fetch origin main
git checkout main
git reset --hard origin/main
cp .env.example .env   # only for first-time setup; fill secrets separately
chmod 600 .env

docker compose up -d postgres redis
docker compose build app generation-worker media-worker prompt-tool-worker payment-worker creator-partnership-worker
docker compose run --rm app alembic upgrade head
docker compose up -d app generation-worker media-worker prompt-tool-worker payment-worker creator-partnership-worker backup-worker
```

Never deploy from a feature branch. Never hard-code a historical Alembic revision as the deployment target.

Current migration chain reaches:

```text
0001_initial
...
0023_roxy_one_ruble_denomination
0024_creator_partnership
0025_partner_wallet_transfers
0026_referral_antifraud
```

Always use:

```bash
alembic upgrade head
```

## 3. Core environment

```dotenv
APP_ENV=production
PUBLIC_BASE_URL=https://api.example.com
DATABASE_URL=postgresql+asyncpg://ksu:<password>@postgres:5432/ksu
REDIS_URL=redis://redis:6379/0
BOT_TOKEN=...
TELEGRAM_WEBHOOK_URL=https://api.example.com
TELEGRAM_WEBHOOK_SECRET=<random-secret>

DB_BACKUP_INTERVAL_SECONDS=10800
DB_BACKUP_RETENTION_COUNT=16
DB_BACKUP_ON_START=true

# Public economy: 1 ROX = 1 RUB.
INTERNAL_CREDIT_RUB=1
START_BALANCE_ROX=50
INVITE_BONUS_ROX=30
PROMPT_REPEAT_BONUS_ROX=5
REFERRAL_FIRST_PERCENT=30
REFERRAL_SECOND_PERCENT=5
PARTNER_MIN_WITHDRAWAL_RUB=3000

ADMIN_SECURITY_KEY=<dedicated-random-secret-32+-chars>
ADMIN_REQUIRE_MFA=true
```

`.env.example` must contain placeholders only for secrets. Never commit live provider/payment credentials.

## 4. Referral admission anti-fraud

New-user referral attachment is a server-side admission boundary, not a client-side trust decision.

```dotenv
REFERRAL_ANTIFRAUD_MAX_PER_HOUR=30
REFERRAL_ANTIFRAUD_MAX_PER_DAY=120
REFERRAL_ANTIFRAUD_BURST_WINDOW_SECONDS=10
REFERRAL_ANTIFRAUD_BURST_MAX=6
REFERRAL_ANTIFRAUD_BURST_AUTOBAN=true
```

Rules:

- existing users are never rebound to a new inviter;
- self-referral is rejected and recorded;
- missing or inactive inviters are rejected and recorded;
- inviter admission is serialized under a PostgreSQL row lock;
- hourly/day limits reject only the new attachment and do **not** deactivate the inviter;
- the burst threshold blocks the attempt that would reach the configured threshold;
- with autoban enabled, a burst violation also sets the inviter inactive;
- the referral relation and invite bonus are created only after admission passes;
- invite bonus remains idempotent through `invite-bonus:<visitor-id>`;
- every admission outcome is auditable in `referral_events`.

Default burst semantics therefore block the sixth qualifying attempt inside 10 seconds when `REFERRAL_ANTIFRAUD_BURST_MAX=6`.

### Referral incident checks

Recent anti-fraud decisions:

```sql
SELECT
  created_at,
  visitor_telegram_id,
  inviter_telegram_id,
  reason,
  attached,
  metadata
FROM referral_events
ORDER BY created_at DESC
LIMIT 200;
```

Current inviter state:

```sql
SELECT id, telegram_id, is_active, created_at
FROM users
WHERE telegram_id = <inviter_telegram_id>;
```

Recent accepted relations:

```sql
SELECT inviter_id, invitee_id, created_at
FROM referral_relations
WHERE inviter_id = <inviter_user_uuid>
ORDER BY created_at DESC
LIMIT 200;
```

Do not reactivate an autobanned inviter or delete audit rows until traffic is reviewed. Hour/day-limit rejections are not bans and should not be treated as account-disable incidents.

## 5. Generation reliability

```dotenv
KIE_API_KEY=...
KIE_BASE_URL=https://api.kie.ai
KIE_UPLOAD_BASE_URL=https://kieai.redpandaai.co
KIE_UPLOAD_MAX_BYTES=104857600
KIE_WEBHOOK_HMAC_KEY=...
GENERATION_PRICING_JSON={}

GENERATION_WORKER_POLL_SECONDS=5
GENERATION_OUTBOX_LEASE_SECONDS=90
GENERATION_SUBMISSION_MAX_ATTEMPTS=5
GENERATION_SUBMISSION_UNKNOWN_TIMEOUT_SECONDS=900
GENERATION_HARD_TIMEOUT_SECONDS=7200
NEIRONYCH_GENERATION_RECONCILE_MAX_AGE_SECONDS=7200
GENERATION_RECONCILE_INTERVAL_SECONDS=60
GENERATION_RECONCILE_STALE_SECONDS=60
GENERATION_RECOVERY_BATCH_SIZE=50
```

Generation + wallet debit + PostgreSQL outbox commit together. Redis wake-up is latency optimization only.

Recovery contract:

- terminal `succeeded` / `failed` states are monotonic;
- permanent validation/auth rejection fails/refunds immediately;
- explicit provider `429` is retryable;
- timeout, transport, 5xx, malformed success or missing provider task id are uncertain;
- uncertain submission remains `submitting` and is not blindly resubmitted;
- callback/reconciliation may bind the provider task later;
- unresolved uncertain submission fails/refunds once after the unknown-submission timeout;
- accepted provider work beyond `GENERATION_HARD_TIMEOUT_SECONDS` remains in reconciliation, without assuming failure;
- an accepted Neironych video polls only for its total processing window measured from the recorded provider submission: 30 minutes for Seedance and other video models, two hours for HappyWan. These are the current gateway processing limits, not guaranteed result times. The first due read at or after the budget fences the active outbox (`manual_review`) and sets `generations.parameters._neironych_manual_review_required=true` before the final GET; a verified success completes normally, an uncertain result retains generation, debit and original external task binding without further automatic polling or resubmission. An upstream `expired`/`timeout` means an uncertain accepted task and parks immediately, without refund or fallback. Previously parked and terminal tasks remain unchanged;
- the authenticated admin runtime setting `neironych_generation_reconciliation` retains its existing schema: `max_age_seconds` is now an absolute cap from submission, not an additional window. The actual limit is the smaller of this cap and the gateway model processing limit (old large values cannot extend it). Read the current revision and submit `max_age_seconds` and `revision` to `POST /runtime/neironych-generation-reconciliation` with confirmation, fresh MFA and the standard idempotency header. An absent DB override uses the 7200-second bootstrap; invalid legacy overrides use the model processing limit. Changing the budget does not reopen already-parked jobs;
- no automatic request, fallback or refund is triggered by parking. Review the existing external status with the saved task ID (GET only). Internal `sync_video(..., allow_manual_review=True)` can finalize verified success using the current asset/terminal paths; unknown or unsuccessful outcomes stay in review for a separately authorized decision. Do not clear the markers or requeue solely because the budget expired;
- provider success without usable result media is not finalized as a charged empty success.

Do not manually call provider `createTask` for an uncertain generation.

Generation state overview:

```sql
SELECT id, status, provider, external_id, created_at, updated_at, error
FROM generations
WHERE status IN ('queued','retry','submitting','generating')
ORDER BY created_at ASC
LIMIT 100;
```

Outbox overview:

```sql
SELECT status, count(*)
FROM generation_outbox
GROUP BY status;
```

## 6. Durable media storage

Successful generation state, `media_assets` and `media_ingest_jobs` commit durably in PostgreSQL. Provider result URLs are temporary ingestion sources.

```dotenv
S3_BUCKET=ksu-production-media
S3_REGION=us-east-1
S3_ENDPOINT_URL=
S3_ACCESS_KEY_ID=
S3_SECRET_ACCESS_KEY=
S3_SESSION_TOKEN=
S3_ADDRESSING_STYLE=auto
S3_MULTIPART_THRESHOLD_BYTES=8388608
S3_MULTIPART_CHUNK_BYTES=8388608
S3_MAX_CONCURRENCY=4

MEDIA_WORKER_POLL_SECONDS=5
MEDIA_INGEST_LEASE_SECONDS=600
MEDIA_INGEST_MAX_ATTEMPTS=5
MEDIA_INGEST_MAX_BYTES=1073741824
MEDIA_INGEST_CONNECT_TIMEOUT_SECONDS=10
MEDIA_INGEST_READ_TIMEOUT_SECONDS=180
MEDIA_INGEST_MAX_REDIRECTS=5
MEDIA_PRESIGN_TTL_SECONDS=900
MEDIA_LEGACY_RECONCILE_SECONDS=60
```

Keep the bucket private and expose owned media through short-lived presigned capabilities after ownership checks. See `MEDIA_STORAGE.md`.

Queue check:

```sql
SELECT status, count(*)
FROM media_ingest_jobs
GROUP BY status;
```

A media-copy failure alone is not a reason to manually fail/refund a successfully generated provider result.

## 7. Payments

```dotenv
PAYMENT_RECONCILE_INTERVAL_SECONDS=60
PAYMENT_RECONCILE_STALE_SECONDS=30
PAYMENT_RECONCILE_BATCH_SIZE=100

CARD_API_KEY=...
CARD_API_BASE_URL=https://gate.lava.top
CARD_WEBHOOK_KEY=...
CARD_OFFER_ID=...
CARD_PACKAGES_JSON={}
CARD_PAYMENT_ROUTE_BY_CURRENCY_JSON={}

CRYPTOPAY_API_TOKEN=...
TBANK_TERMINAL_KEY=...
TBANK_PASSWORD=...
YOOKASSA_SHOP_ID=...
YOOKASSA_SECRET_KEY=...
PAYMENT_RETURN_URL=https://app.example.com/payment-result
```

Failure log checks:

```bash
tail -n 200 logs/errors.log
docker logs --since 1h ksu-app-1 2>&1 | grep -E 'ERROR|CRITICAL|Traceback|status=5[0-9][0-9]'
docker logs --since 1h ksu-generation-worker-1 2>&1 | grep -E 'ERROR|CRITICAL|Traceback|status=5[0-9][0-9]'
docker logs --since 1h ksu-payment-worker-1 2>&1 | grep -E 'ERROR|CRITICAL|Traceback|status=5[0-9][0-9]'
```

Primary hosted-card recovery contract:

- invoice creation uses the current hosted-checkout create route;
- authoritative single-contract lookup is `GET /api/v1/invoices/{id}`;
- do not depend on arbitrary ROXY metadata being returned by the provider webhook;
- when a verified webhook references an unknown local contract, authoritative invoice data is fetched first;
- recovery requires authoritative contract id, amount, currency and buyer email;
- local binding is allowed only when exactly one unresolved card intent matches amount + currency + normalized email;
- zero/multiple candidates or identity mismatch fail closed with no ROX credit;
- successful binding completes the durable payment request and then uses ordinary authoritative reconciliation;
- `creation_unknown` must not trigger a blind second remote invoice.

Creation-intent check:

```sql
SELECT user_id, request_key, provider, package_id, payment_id, status, last_error, created_at
FROM payment_requests
ORDER BY created_at DESC
LIMIT 100;
```

Never manually mark a payment successful or credit the wallet as an incident shortcut.

## 8. Creator partnership

```dotenv
CREATOR_PARTNERSHIP_GRANT_INTERVAL_SECONDS=3600
```

Creator/influencer grants are spend-only ROX and remain separate from withdrawable referral earnings. The worker is idempotent per agreement/period.

## 9. API/resource abuse protection

```dotenv
ABUSE_PROTECTION_ENABLED=true
ABUSE_FAIL_CLOSED=true
GENERATION_RATE_LIMIT_PER_MINUTE=10
GENERATION_MAX_ACTIVE_PER_USER=3
GENERATION_DAILY_SPEND_LIMIT_CREDITS=0
UPLOAD_RATE_LIMIT_PER_MINUTE=12
UPLOAD_DAILY_BYTES_LIMIT=1073741824
PAYMENT_CREATE_RATE_LIMIT_PER_MINUTE=6
KIE_SUBMIT_RATE_LIMIT_PER_MINUTE=60
KIE_CIRCUIT_FAILURE_THRESHOLD=5
KIE_CIRCUIT_FAILURE_WINDOW_SECONDS=60
KIE_CIRCUIT_OPEN_SECONDS=60
```

With fail-closed enabled, inability to verify an expensive mutation through Redis blocks/delays it rather than allowing unmetered spend. Durable PostgreSQL business state remains authoritative.

Do not routinely delete anti-abuse Redis keys to bypass throttling.

## 10. Health and smoke checks

```bash
BASE=https://api.example.com
curl -fsS "$BASE/health/live"
curl -fsS "$BASE/health/ready"
curl -fsS "$BASE/health/operational"
curl -fsSI "$BASE/mini-app/"
curl -fsS "$BASE/api/v1/generations/models"
curl -fsS "$BASE/api/v1/payments/packages"
docker compose ps backup-worker
```

Then verify through Telegram/Mini App:

1. authentication and onboarding;
2. one model quote;
3. one small upload;
4. one budgeted generation;
5. product-owned media delivery;
6. one low-value test payment;
7. referral link registration in staging with an isolated test inviter.

For referral staging smoke, temporarily lower limits and verify rejected attempts do not create `referral_relations` or invite bonuses. Restore production values immediately after the test.

## 11. Backup and restore

PostgreSQL contains wallets, payments, generation/outbox state, media metadata/jobs, partner/admin/feed state and referral audit state.

ROXY has two database-backup layers on the application host:

1. the production deploy creates a pre-migration custom-format archive, requires it to be non-empty, validates it with `pg_restore --list`, and writes a SHA-256 sidecar before Alembic runs;
2. the long-running `backup-worker` creates verified/checksummed periodic archives in the private `db_backups` volume (default every 3 hours, newest 16 retained, backup on worker start enabled).

Verify the periodic latest archive:

```bash
docker compose exec -T backup-worker sh -c 'cd /backups && sha256sum -c latest.dump.sha256'
docker compose exec -T backup-worker pg_restore --list /backups/latest.dump >/dev/null
```

Local Docker-volume retention is **not** off-host disaster recovery. Production operations must copy/snapshot verified database backups to dedicated encrypted off-host storage. Never transmit dumps through Telegram/chat.

Regularly restore a verified archive into an isolated disposable database and run application-level integrity checks. A successful checksum/catalog listing is not a restore drill.

The media bucket is a separate durability domain; a PostgreSQL restore does not restore deleted object bytes.

Full procedures and incident handling: `DATABASE_BACKUPS.md`.

## 12. Release procedure

1. release only an exact `main` SHA;
2. require green CI, Batch Generation and Admin Console checks for that SHA/PR;
3. inspect migrations and config changes;
4. confirm maintained docs and `.env.example` changed with runtime behavior;
5. require the production workflow's pre-migration PostgreSQL archive to pass non-empty + `pg_restore --list` + checksum publication;
6. build application/worker images;
7. run `alembic upgrade head`;
8. recreate current runtime services including `backup-worker`;
9. verify `backup-worker` is running plus API/product/payment/generation/media/referral smoke checks;
10. verify Mini App release metadata resolves the expected SHA;
11. confirm periodic backup freshness/off-host durability operationally;
12. monitor logs, worker heartbeats and provider dashboards.

Do not automatically downgrade Alembic after a failed production release. Prefer a reviewed forward fix or controlled restore.

## 13. Monitoring priorities

Prioritize:

- API readiness / 5xx ratio;
- generation/media/payment/creator worker health;
- `backup-worker` running state, last verified backup age and repeated backup failures;
- off-host backup freshness and restore-drill evidence;
- generation outbox oldest pending age;
- generations stuck in `submitting` / `generating`;
- media ingest oldest pending age and failures;
- generation refund/failure spikes;
- payment reconciliation failures and `creation_unknown` age;
- referral rejection/burst spikes and newly inactive inviters;
- Redis availability;
- PostgreSQL capacity/locks;
- provider 429/5xx/circuit state.

## 14. Operational invariants

- PostgreSQL is the durable business source of truth.
- Redis is never the only copy of wallet/payment/generation/media/referral business state.
- Local database backups are verified before publication; off-host copies remain a separate required durability layer.
- Wallet credit/debit/refund paths remain idempotent.
- Provider callbacks are authenticated where configured and reconciled against authoritative state.
- No blind duplicate provider generation or payment create is permitted after an uncertain response.
- Referral attachment is immutable after user creation and admitted under server-side controls.
- Secrets never belong in `.env.example`, docs, logs or issue/PR bodies.
- Runtime-affecting PRs update maintained docs/config examples in the same PR.

### Seedance Neironych recovery

Customer Seedance 2.0/2.5 default to Nexus -> Neironych -> Kie and retain the
provider route stored when the request was created. The dedicated admin/test
Seedance queue uses Neironych directly and remains separate from customer routing. A lost video POST response or interrupted worker is recovered
with the same provider idempotency key. While the submission outcome is unknown,
an open provider circuit delays recovery; it must never launch a cross-provider fallback.
Recovery is bounded by `GENERATION_SUBMISSION_UNKNOWN_TIMEOUT_SECONDS`. An
unrecoverable request receives the existing idempotent customer refund and does
not trigger another paid provider request.

`expired` is a terminal provider state. Confirmed fallback-safe technical
failures/expiry can advance to the next provider in the saved route. Generic `provider_generation_failed` and policy errors
fail closed instead of trying another provider. Attempt metadata retains the
previous external request ID and timestamp for reconciliation. Operator diagnosis
must distinguish provider expense from customer ROX: refunding a lost result does
not prove the upstream provider did not charge.

Before rolling back the adapter, drain accepted Neironych tasks; changing routes
for new requests must not move already accepted work to another provider.

### Provider routes and Neironych fallbacks

New Nano Banana Pro requests remain Nexus-primary, with Neironych and Kie as
configured fallbacks. Explicit fallback-safe Nexus failures may advance to
Neironych. Once on Neironych, definite no-task rejections may advance to Kie;
ambiguous synchronous image outcomes (transport/5xx/409) never create a second
request on another provider.

The same default Nexus -> Neironych -> Kie route covers Nano Banana 2,
Nano Banana 2 Lite and both GPT Image 2 modes. Grok Imagine Video 1.5 keeps Kie
primary and uses Neironych as fallback. Its provider ID is
`grok-imagine-video-1.5`; both GPT modes use provider ID `gpt-image-2` and select
images/generations or images/edits according to their references. Other models
are unchanged. All Neironych synchronous images share the `neironych:image`
circuit, isolated from accepted video jobs.

When expanding the complete prior route registry, only the four historical
Nexus -> Kie image defaults above gain Neironych. Existing nondefault routes,
including Kie-primary Seedream and shorter Seedance routes, remain intact.
After saving the expanded registry, Nexus -> Kie remains an explicit admin
opt-out. Existing generations always retain their original route/body/key.

Fallback preserves provider capabilities: Nano 2/Lite accept only five fixed
ratios and at most three references; Lite only 1K. GPT maps fixed ratio plus
1K/2K/4K to `size=WIDTHxHEIGHT`. Automatic GPT ratio combined with an explicit
resolution cannot be represented without guessing and skips Neironych before
POST; `auto` with no resolution uses provider `size=auto`. Grok supports 1–15
seconds, fixed ratios and at most seven references; image references cannot
use 1080p. Automatic ratio or a requested configurable content filter skips
this provider. Unsupported combinations never silently clamp duration, remove
references or replace automatic composition with square output.

Image results may contain base64 or a temporary URL even when base64 was
requested. URL downloads use the existing bounded public-HTTPS ingestion
checks and a separate client with no provider credentials. Images are verified
and encoded to the declared storage MIME. Invalid/unavailable results retain
an uncertain outcome and never cause another paid request. All accepted videos,
including Grok, reconcile an interrupted submission with the original saved
wire body and idempotency key.
Existing jobs retain their saved route. For a saved Nexus -> Neironych route,
Explicit Nexus HTTP 401/402/404/429 before a task is accepted, an open circuit
before submission, or a confirmed terminal technical failure can use the saved
fallback. Transport/5xx uncertainty is recovered on Nexus using its original
idempotency key; a later availability rejection cannot erase that uncertainty.
Generic failures and content-policy rejections do not start another provider.
The generation keeps one customer debit and one final idempotent refund.

In the web admin runtime settings, choose **Провайдеры генерации**. Supported
choices include the default ordered route and approved subsets/single-provider
routes. Seedance 2.0/2.5 and Nano Banana Pro default to Nexus -> Neironych -> Kie. Saving requires `runtime.manage`, a fresh MFA
step-up and confirmation. `GET /api/v1/admin/runtime` returns
`generation_provider_routes` with `revision`, `routes` and allowed `options`.
`POST /api/v1/admin/runtime/provider-routes` accepts `routes` and
`expected_revision`, with `Idempotency-Key` and `X-Admin-Confirm`. Stale revisions
are rejected; reload before retrying. The existing admin command ledger records
actor, request, target, revision and chosen routes. No secrets belong here.

Seedream 5 Pro text/image modes also allow **Kie -> Nexus**. Select that route
for both `seedream-5-pro-t2i` and `seedream-5-pro-i2i` to make Kie primary.
The existing catalog defaults send `nsfw_checker=false` to Kie in both modes.
An open provider circuit before submission or an explicit Kie HTTP/envelope
401/402/404/429 rejection can advance to the saved Nexus fallback. Accepted tasks,
timeouts, 5xx, malformed responses and content/validation rejections do not start
another provider. A response carrying a task ID alongside an error code is
uncertain and waits for reconciliation. Nexus still rejects controls it cannot
represent (including Seedream Pro 21:9) without submitting a different request.
Before rolling back to code without this route option, save Kie-only for new work;
already saved job routes remain intact.

Routes are stored in `AdminRuntimeSetting`; no migration is needed. Until the
first admin save, the defaults above apply. Each new generation snapshots the
route and revision. Changes are effective on the next admission without a
restart and cannot move existing work, even if it has not submitted yet. For an
operational rollback, select a single provider for new work and let already
accepted jobs drain. Keep both provider credentials/adapters until they finish.

### Neironych cash-balance alert

The notification worker performs one partner-authenticated, read-only
`GET /v1/balance` every `NEIRONYCH_BALANCE_ALERT_POLL_SECONDS` (300 seconds by
default). It compares the provider's cash `balance_rub`, not ROX, customer
wallets, the credit limit or available credit. One warning is queued when cash
is at or below the threshold, one recovery is queued after it rises above, and
the next drop re-arms the warning. Provider errors never fabricate a zero.

In web admin **Настройки**, choose **Алерт Нейроныча** to enable/disable the
monitor or change the exact RUB threshold. Saving requires `runtime.manage`, a
fresh MFA step-up, confirmation and an idempotency key. The policy is audited in
`AdminRuntimeSetting`; revision conflicts require a reload. Before its first
save, `NEIRONYCH_BALANCE_ALERT_THRESHOLD_RUB=1000.00` is the bootstrap default.
Do not disable the monitor by removing `NEIRONYCH_API_KEY`, because generation
also uses that partner credential.

Warnings go only to an active `owner` whose Telegram ID remains in
`ADMIN_BOOTSTRAP_TELEGRAM_IDS`. The delivery path rechecks that authorization,
uses the durable Telegram outbox and ignores optional customer marketing/mute
preferences for these operational messages. Logs classify auth, missing route,
rate-limit, upstream, transport, timeout and invalid-response failures without
including credentials or response bodies.

The complete balance poll has a 10-second deadline, including its PostgreSQL
lock wait and transaction, so a stuck provider cannot indefinitely block customer
delivery. Every poll gets a correlation ID and logs `duration_ms` on completion
or failure. `category=deadline` identifies the whole-operation deadline. Delivery
also streams the provider JSON through a 16 KiB cap, so a compromised upstream
cannot exhaust worker memory with an oversized response. Compression is refused
and raw bytes are bounded before JSON parsing. Exact provider balances are never
written to shared logs; operators receive state, policy revision and notification ID.
Delivery holds the balance-state lock through the Telegram send, suppresses stale
retries, and re-arms a low notice after owner authorization is restored. Inbox and
profile reads hold the same owner authorization rows through disclosure, so a
concurrent demotion/deactivation cannot commit first. Delivery
suppresses older low/recovery retries after a newer observation
(`balance_episode_superseded`). Disabling the policy stops new alerts; already
queued current notices remain durable. Revoked owners cannot read or receive
balance notices, and those notices do not contribute to their profile unread badge.

Activation prerequisite: provider PR `Bambale0/ooo#133` must be deployed and the
authenticated `GET /v1/balance` must be verified available. A merged upstream PR
alone does not clear that gate.
