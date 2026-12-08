LuminaReader public deployment
==============================
Host: 39.105.35.222, Ubuntu 24.04, 2 logical CPUs.
Origin: https://reader.owenw.me
Main runtime: full-book-capable V1 harness; no local/private novel is deployed.

Layout
  /opt/luminareader/app             application and cloud-only Vite build
  /opt/luminareader/venv            Python runtime
  /var/lib/luminareader             private identities, tenant books and ledgers
  /etc/luminareader/service.env     root-only runtime secrets (0600)
  /etc/systemd/system/luminareader.service
  /etc/nginx/sites-available/luminareader
  /etc/nginx/conf.d/luminareader-limits.conf

Nginx serves static files and proxies /api to 127.0.0.1:5017. The unprivileged
service uses one Gunicorn worker with eight threads and two bounded chat workers.
One process owns the async job registry; do not increase Gunicorn workers without
introducing a shared queue/job-state store. CPU is capped at one core, memory at
900 MB, BLAS/OpenMP threads at two. Other ECS sites remain independent.

Email setup (required before registration opens)
Edit /etc/luminareader/service.env directly on the server. Never paste credentials
into chat, source control, shell arguments, screenshots or diagnostic output.
  LUMINA_SMTP_HOST      SMTP server hostname
  LUMINA_SMTP_PORT      465 for implicit TLS; other ports require STARTTLS
  LUMINA_SMTP_FROM      sender address accepted by the SMTP provider
  LUMINA_SMTP_USERNAME  login name, if authenticated SMTP is used
  LUMINA_SMTP_PASSWORD  provider password/authorization secret
Then: systemctl restart luminareader
Check: curl https://reader.owenw.me/api/healthz
registration_ready must become true. This checks configuration availability,
not successful email delivery. The owner should register their own email to
confirm delivery. No production test message or paid model call is automated.

Account and data boundary
Open registration requires email verification before login. Verification/reset
tokens are high-entropy, hashed, expire after one hour and are single-use. Email
links carry fragments, not query parameters. Passwords use scrypt hashes. Opaque
sessions use Secure/HttpOnly/SameSite cookies with a __Host- prefix; state changes
require the exact origin and a per-session CSRF token. Password reset revokes
existing sessions. Registration, mail and login attempts have persistent limits.

Books, discussions, workflow/answer caches, jobs and spending are rooted under
the authenticated user's tenant directory. No shared default novel exists.
Cloud discussions and spending previews are not stored in browser localStorage.
Per-user document quota is ten documents / 200 MB (uploads stop at the quota);
uploads stop if server free space falls below 1 GB. Document input is limited to
64 MB, workspace JSON to 4 MB, most other API bodies to 16 KB.

BYOK API keys are authenticated-encrypted with Fernet and never returned by GET.
The encryption master key and session secret are generated on the ECS and kept
outside the repository. Back up this restricted environment file separately
with the private data; losing the encryption key makes saved API keys unreadable.
Settings travel into jobs via a dedicated context variable, not process-global
environment mutation. Changing a profile creates a new cache identity. Switching
provider/base URL requires a fresh key. Cloud jobs never fall back to a shared
server key. One user can have one active question; global queued/running jobs
are bounded at sixteen. The last 200 in-memory results are retained; durable
results remain in their owner's directory.

API compatibility
OpenAI Responses and OpenAI-compatible Chat Completions are supported. Qwen
Chat uses enable_thinking=false for its JSON workflow. DeepSeek Chat and other
approved compatibility endpoints use the same bounded JSON decision protocol.
Responses/Chat payload and usage normalization are tested with synthetic
receipts, not paid provider calls. API settings can be saved without calling
the model. Source excerpts are sent to the user's configured provider when
they ask a question.
  https://developers.openai.com/api/docs/api-reference/responses
  https://api-docs.deepseek.com/guides/json_mode/
  https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope

User-provided USD-per-million rates optionally price returned usage. Without
rates, cloud usage is unpriced, not zero-cost, and only call/output/source limits
apply. No provider prices or exchange rates are invented. The existing local
Reader's pricing behavior is unchanged.

Endpoints must be HTTPS, with no URL credentials, query or fragment, and use
approved provider hosts. Redirects and non-public resolved destinations are
rejected. Extra trusted domains can be added administratively through
LUMINA_ALLOWED_API_HOSTS; arbitrary internal endpoints are not accepted.

Operations
  systemctl status luminareader
  journalctl -u luminareader --since today
  nginx -t && systemctl reload nginx
Certbot renews the reader certificate; the supplied deploy hook reloads Nginx.
Never serve /var/lib/luminareader or /etc/luminareader through Nginx.

Build and updates
  .venv/bin/python -m unittest discover -s tests -q
  VITE_API_BASE=/api npm run build -- --mode cloud
Copy src/, dist/, requirements.txt and deploy/ only; exclude .env, data/, local
databases, model credentials, private reports and Python bytecode. Install pinned
requirements into the server venv. Restart the service after a successful update.
Cloud builds omit historical comparison pages. Existing local V1 remains opt-in
to the original private environment and full local book.
