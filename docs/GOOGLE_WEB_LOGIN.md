# Google web login

Create a Web application OAuth client at https://console.cloud.google.com/auth/clients.
Use the canonical public site as the authorized origin and the exact callback URI:
`https://roxyaistudio.online/api/v1/web-auth/google/callback`.

Set the server-only environment variables `WEB_AUTH_GOOGLE_CLIENT_ID`,
`WEB_AUTH_GOOGLE_CLIENT_SECRET`, and `WEB_AUTH_GOOGLE_REDIRECT_URI`. The latter
must match `PUBLIC_BASE_URL` and the Google client configuration. Leave the
credentials empty to disable Google. Never commit the secret.

The flow uses authorization code, PKCE, a one-use Redis state, a host-only
state cookie and signed ID token validation with issuer, audience and nonce.
Google identities use the stable subject, not email; linking requires an
active web session and never merges existing wallets. No new database migration
is required beyond existing web identity schema. Verify a new login and an
explicit link to an existing Telegram account before enabling public traffic.

Google and Yandex preserve supported referral and launch parameters through
the verified OAuth callback. Cancelled consent returns to the login page with
the same tab's destination, so the visitor can retry or use another sign-in
method. The browser destination is navigation context. A valid ROXY referral link can also
select the inviter at first verified web registration. Existing identities and
explicit account linking never receive or replace this attribution. Telegram
registration, partner promo activation, and payment rewards keep their existing
eligibility and amounts.
