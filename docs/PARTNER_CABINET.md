# Partner cabinet and withdrawal workflow

**Status:** synchronized with current runtime on 2026-08-26.

The partner cabinet lives inside the existing Profile shell. The server uses the configured first-line percentage for new payment commissions. Second-line invitations are counted in the cabinet. The current payment accrual path issues first-line commissions only. The browser never computes earnings, decides referral admission or determines withdrawal eligibility.

## Cabinet data

Authenticated endpoints:

```text
GET  /api/v1/referrals/stats
GET  /api/v1/referrals/invitations?line=1|2&limit=&offset=
GET  /api/v1/referrals/rewards?status=&limit=&offset=
GET  /api/v1/referrals/withdrawals?limit=&offset=
POST /api/v1/referrals/withdrawals
POST /api/v1/referrals/withdrawals/{id}/cancel
```

The cabinet shows:

- total earned partner income;
- available-to-withdraw balance;
- pending rewards;
- pending/processing withdrawal amount;
- first- and second-line counts;
- referral payload/link;
- invitations;
- accrual history;
- withdrawal request history.

## Sharing from the browser

The web partner cabinet copies `/login?startapp=ref_<telegram_id>` on the configured public HTTPS origin (https://roxyaistudio.online in production). The login page offers **Принять приглашение в Telegram**, which opens the legacy bot `start` link with the same code. The native cabinet continues to copy the bot link. Existing bot and Main Mini App URLs still work.

Google, Yandex, email and browser Telegram sign-in preserve launch parameters for navigation. An ordinary referral requires a qualifying first registration through the Telegram bot or a signed Mini App launch. A web session, a browser query, or later linking of a Telegram identity never reassigns an existing account. Partner promo codes are submitted explicitly and have their own eligibility and payment rules.

## Registration-time referral admission

Referral attachment happens only while a **new Telegram user** is created. Existing accounts are not re-parented by a later `/start` payload.

The server serializes admission for one inviter with `SELECT ... FOR UPDATE` on the inviter row, then evaluates the current accepted `ReferralRelation` count. This prevents concurrent registrations from each seeing the same pre-limit count and both earning a bonus.

Current defaults:

```dotenv
REFERRAL_ANTIFRAUD_MAX_PER_HOUR=30
REFERRAL_ANTIFRAUD_MAX_PER_DAY=120
REFERRAL_ANTIFRAUD_BURST_WINDOW_SECONDS=10
REFERRAL_ANTIFRAUD_BURST_MAX=6
REFERRAL_ANTIFRAUD_BURST_AUTOBAN=true
```

Semantics:

- hour/day limits reject the new referral relation and inviter bonus, but **do not** deactivate the inviter account;
- burst threshold counts the current attempted registration, so with `BURST_MAX=6` the sixth registration inside the 10-second window is rejected;
- when burst autoban is enabled, that burst attempt also sets the referrer account `is_active=false`; the ordinary Mini App account-restriction path then applies;
- when burst autoban is disabled, the same attempt is rejected with `burst_limit` but the account remains active;
- self-referrals, missing inviters and already-restricted inviters never create a relation or invitation bonus;
- the +30 invite bonus is credited only **after** successful relation admission and remains idempotent per referred user.

Every evaluated referral attempt is written to the durable `referral_events` audit table. Current reasons include:

```text
attached
self_ref
inviter_not_found
blocked_referrer
hourly_limit
daily_limit
burst_limit
burst_autoban
```

The database column is named `metadata`; the SQLAlchemy model intentionally exposes it as Python attribute `details` because Declarative reserves `metadata`.

## Withdrawal accounting

`PartnerWithdrawal` is a reservation against partner income, not a wallet debit.

Server calculation:

```text
net_earned = available/reversed rewards - reward reversals
reserved_or_paid = withdrawals with pending | processing | paid
available_to_withdraw = max(0, net_earned - reserved_or_paid)
```

Therefore:

- `pending` reserves the requested amount immediately;
- `processing` keeps it reserved;
- `paid` remains permanently consumed from available partner income;
- `rejected` and `canceled` are excluded from the reservation total and release the amount automatically.

Creation locks the partner `users` row with `SELECT ... FOR UPDATE`, calculates available income under that lock, and inserts the pending request before commit. Two concurrent requests for the same partner cannot both pass against the same available balance.

The user may cancel only a `pending` request. Once admin moves it to `processing`, all further transitions remain inside the privileged admin contour with MFA step-up through `/api/v1/admin/withdrawals/{id}/status`.

## Minimum withdrawal

Current approved default:

```dotenv
PARTNER_MIN_WITHDRAWAL_RUB=3000
```

With the public denomination `1 ROX = 1 RUB`, this is the approved 3,000-RUB/ROX partner withdrawal threshold. The API returns the configured threshold in `/referrals/stats`; the Mini App validates it for UX and the backend repeats validation authoritatively.

If business configuration intentionally changes the threshold, deployment config and maintained economy/partner documentation must change together.

## Requisites privacy

The user submits a generic `requisites` string because the current product does not constrain the payout rail. It is stored inside the existing JSON requisites field.

Security boundary:

- user withdrawal list does **not** echo requisites;
- referral/invitation APIs do not expose Telegram numeric IDs;
- ordinary admin withdrawal readers receive `[restricted]` requisites;
- only admins with `withdrawals.manage` may see requisites in the existing admin API;
- changing withdrawal status requires the existing privileged step-up contour.

If payout rails are later fixed to a concrete scheme, replace the generic string with a typed provider-specific schema/migration instead of browser-only validation.

## Referral link

Configure:

```dotenv
BOT_USERNAME=KsuBot
TELEGRAM_MINI_APP_SHORT_NAME=
```

ROXY public partner links use Telegram Direct Mini App links only when the BotFather short name is configured. Without it they fall back to bot `/start` links with the same payload:

```text
profile_link / author_profile_link     https://t.me/KsuBot?start=profile_<telegram_id>_ref_<telegram_id>
referral_link / referral_mini_app_link https://t.me/KsuBot?start=ref_<telegram_id>
direct link when short name exists     https://t.me/KsuBot/<short_name>?startapp=profile_<telegram_id>_ref_<telegram_id>
```

The primary author-facing share link is `profile_link`: it opens the public author profile with their works and subscription button, while preserving referral attribution. `referral_link` remains the plain invite link for registration-only sharing. The backend still accepts legacy `/start ref_<telegram_id>` links and can fall back to them when `TELEGRAM_MINI_APP_SHORT_NAME` is not configured.

When `BOT_USERNAME` is absent the server still returns the existing `ref_<telegram_id>` payload and `referral_link=null`; the Mini App falls back to copy behavior instead of inventing a bot URL.

Copy uses `navigator.clipboard` with the legacy hidden-textarea fallback. Share uses Telegram's `https://t.me/share/url` route from a direct user click.

## Mini App

`partner.js` mounts into the existing `#partnerPreview` target inside Profile. It does not add another bottom-navigation tab.

The browser:

- loads all accounting from server endpoints;
- validates minimum/available amount before submit for immediate UX feedback;
- submits only requested amount and requisites;
- refreshes all partner server state after create/cancel;
- never stores earnings, withdrawal state or requisites in local/session storage;
- never decides whether a referral is admitted or whether an inviter should be restricted.

The server remains authoritative for referral admission, monetary checks and status transitions.
