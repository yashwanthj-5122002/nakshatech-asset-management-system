# ERP sign-in and session security

Both ERP sign-in screens use `POST /api/auth/login`. Email and Employee ID share the same account state. Five wrong passwords start a 90-second cooldown. Rejected passwords during the cooldown leave the deadline and counter unchanged. Five more wrong passwords after cooldown lock the account until email verification and password reset. A successful sign-in before lockout clears both rounds. An existing signed-in session is still usable after a password lockout until it expires, signs out, or is revoked by a password reset.

Use **Forgot password?** and enter the verified company email on the account. Recovery uses that saved address and preserves the account's status, roles, and first-time Authenticator requirements. The same screen remains available for ordinary forgotten-password resets. A reset grant issued before lockout cannot unlock the account. Resetting invalidates previous sessions and any outstanding recovery codes.

## Defaults

| Setting | Default |
| --- | --- |
| `LOGIN_MAX_FAILED_ATTEMPTS` | 5 per round |
| `LOGIN_LOCKOUT_SECONDS` | 90 seconds for the first-round cooldown |
| `SESSION_IDLE_MINUTES` | 30 minutes |
| `SESSION_EXPIRY_MINUTES` | Existing 480-minute access-token lifetime |
| `EMAIL_OTP_EXPIRY_MINUTES` | 10 minutes |
| `EMAIL_OTP_RESEND_SECONDS` | 60 seconds |
| `EMAIL_OTP_MAX_ATTEMPTS` | 5 per code |
| `EMAIL_OTP_MAX_REQUESTS_PER_HOUR` | 5 codes per email |

The shared database limits sign-in and current-password checks to 120 requests per IP and 30 per submitted identifier per minute, plus the account-level lockout. Per hour, password recovery allows 60 requests per IP and 20 per email for code requests, 120 per IP and up to the product of the configured issue and attempt limits per email for verification, and 60 per IP for reset submission. Limits group IPv6 clients by /64. At the proxy, overwrite client-supplied forwarding headers and trust headers only from the last proxy. With Cloudflare or another upstream proxy, configure the ingress to establish the real client IP from that trusted upstream. Otherwise clients can share a rate bucket.

## Email and sessions

Configure `EMAIL_DELIVERY_MODE=smtp` and the existing `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, and TLS or SSL settings for your SMTP relay. `ALLOWED_EMAIL_DOMAINS` defaults to `nakshatech.com`. Console and log delivery modes suppress recovery email bodies. The API returns the same acknowledgment even when SMTP delivery fails, so check the backend delivery error log when diagnosing mail. Tests capture the message through a mock.

The ERP warns up to two minutes before a session expires. Clicks, key presses, and deliberate scrolling notify the server. Background reads and polling leave the idle deadline unchanged. Tabs using the same session share activity and sign-out. The browser's existing Remember Me setting continues to control whether new tabs can automatically reuse the session. The ERP has no refresh-token route and rejects access tokens without a server-side session.

The application creates the rate-limit table through its normal metadata initialization and upgrades existing user columns through its startup schema migration. The equivalent SQL migration is `backend/migrations/20261211_auth_security.sql`. Legacy cooldown timestamps are preserved as first-round cooldowns. Any in-progress password-reset grants issued before this upgrade must be requested again.
