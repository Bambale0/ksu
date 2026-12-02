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
