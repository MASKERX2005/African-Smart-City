# Security notes (prototype)

| Threat | What the code does | Where |
|---|---|---|
| Fake bin sends false data | HMAC-SHA256 signature per device, 256-bit secret each | `security.require_device`, `crypto.py` |
| Message captured and replayed | one-time nonce stored per device + timestamp window (5 min) | `security.require_device` |
| Message edited in transit | the body hash is inside the signature | `crypto.canonical_string` |
| Fake server answers a bin | response is signed with the same key | `ingest._signed` |
| Stolen database | device secrets stored encrypted (Fernet/AES), passwords hashed with scrypt | `crypto.SecretBox`, werkzeug |
| One bin reports for another | each bin belongs to one device; others are rejected and logged | `ingest.py` |
| Lost or stolen device | admin revokes its key; refused immediately | `/api/devices/<id>/revoke` |
| Someone edits the log afterwards | hash-chained audit log, verified on the Devices page and by `manage.py verify-audit` | `audit.py` |
| Password guessing | per-IP rate limit, account lock after 5 failures, uniform timing for unknown users | `security.try_login` |
| Cross-site request / script injection | CSRF token on every change, strict CSP (no inline script or style), text set with `textContent` | `security.py`, `app.js` |
| Collector touches another company's job | company check on every state change | `views.alert_state` |
| Leaked backups | backups are encrypted with the master key | `manage.py backup` |
| Plain-text traffic | Caddy serves HTTPS, secure cookies, HSTS | `deploy/Caddyfile` |
| Compromised container | non-root, read-only filesystem, all capabilities dropped | `Dockerfile`, `docker-compose.yml` |

## Known limits (honest list)
* Rate limiter and escalation thread live in one process (run one worker). Several workers need Redis.
* SQLite is fine for a demo, not for a city. Use PostgreSQL for real.
* Secrets in `.env` or the data volume; a real deployment would use a secret manager.
* Demo accounts use a public password. `seed-demo` is for the hackathon only.
* No second factor, no password reset flow, no fine-grained permissions.
* Email and SMS are simulated (outbox table); the webhook is the integration point.
* Not independently audited. Static scans (bandit, pip-audit) are clean as of the build date.
