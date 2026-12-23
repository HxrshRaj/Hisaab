# Hisaab

**GST invoices and UPI payment links for Indian freelancers and small agencies. You ask Claude for them.**

**Live:** https://hisaab-88sd.onrender.com · **Connect Claude:** https://hisaab-88sd.onrender.com/connect · **Status:** [`/readyz`](https://hisaab-88sd.onrender.com/readyz)

A freelancer types *"Invoice Meridian Robotics, Pune, ₹45,000 for November brand work, SAC 998391, due in 15 days, 18% GST"* into Claude. Claude calls Hisaab's MCP tools and an invoice numbered `HSB-2026-27-0001` appears. It is a proper tax invoice: the freelancer is in Karnataka and the client in Maharashtra, so it charges **IGST 18%** instead of CGST + SGST, and the total is also written out in words. The client opens the public link, sees the invoice, downloads a PDF and pays by scanning a UPI QR code or tapping **Pay ₹53,100.00 via UPI**. Hisaab emails a reminder before the due date and again if it's late. When the money arrives, the freelancer marks the invoice paid.

Hisaab contains no AI. Claude, on the customer's own Claude plan, understands the request and writes the invoice. Hisaab stores it, checks it, renders it, hosts it and tracks it.

## Connect Hisaab to Claude in 3 steps

1. **Copy the connector URL:** `https://hisaab-88sd.onrender.com/mcp`
2. **In Claude** (claude.ai, Desktop or mobile), open **Settings → Connectors → Add custom connector**, name it Hisaab, paste the URL and save. Leave the advanced OAuth fields empty.
3. **Click Connect.** Claude opens Hisaab in a browser window: sign in or sign up, then press **Allow**. Now ask Claude *"Who owes me money?"*

Claude registers itself with Hisaab (OAuth dynamic client registration) and gets a token that only works for your account. You can disconnect it at any time in Settings. Which Claude plans can add custom connectors is up to Anthropic; check Claude's help pages.

The free server sleeps after 15 idle minutes, and the first request after that takes about a minute. Open the site before you start, so Claude's first call doesn't time out.

**Demo account:** on the login page, open *Log in with a password* and use `demo@hisaab.app` / `hisaab-demo-2026`. It is shared with other visitors and holds sample data. Its UPI ID, `studioasha@hisaabdemo`, deliberately points at no real bank, so nobody can pay a stranger by scanning a demo QR code.

**Clients without OAuth** (older Claude Desktop setups, scripts) can use a secret link from Settings → Secret links instead:

```json
{ "mcpServers": { "hisaab": { "command": "npx", "args": ["-y", "mcp-remote", "https://hisaab-88sd.onrender.com/mcp/<secret>"] } } }
```

### Prompts to try

1. *"Invoice Meridian Robotics Pvt Ltd (GSTIN 27AAACM1234A1Z8) ₹45,000 for November brand work, SAC 998391, 18% GST, due in 15 days."*
2. *"Who owes me money right now? Anything overdue? Send a reminder for the oldest one."*
3. *"Bill Kettle & Clove Cafe ₹17,700 for social media management on the 1st of every month, starting next month."*

## Features

**GST that holds up**
- GSTINs are checked against the official check-character rule, not just the 15-character shape. The supplier's state is taken from its first two digits.
- Every line can carry an HSN or SAC code (4, 6 or 8 digits).
- Place of supply decides the tax. A client in the same state is charged CGST + SGST; one in a union territory without a legislature, CGST + UTGST; another state, IGST; abroad (`96`), IGST with an export note. Each half is rounded half-up to the paisa, so the two halves always match.
- Invoice numbers run per user per financial year (April–March): `HSB-2026-27-0001`. That is 16 characters, the GST limit.
- Amount in words in the Indian system (lakh, crore). "Tax Invoice" is printed when a GSTIN is set and GST applies.

**Accounts**
- Sign up or log in with a one-time email link (15 minutes, single use) or **Continue with GitHub**. The demo account also keeps a password login.
- Every query is scoped to the signed-in user. The tests check that one user can never read or change another's invoices, clients, schedules, links or OAuth grants.
- MCP access comes either from **OAuth grants** (one per connected app, full or read-only, each revocable in Settings) or from **secret links**. Links are labelled, stored only as SHA-256 hashes, shown in full once, and can be revoked one at a time or regenerated all at once.

**MCP server**
- Remote MCP over Streamable HTTP at `/mcp`, following the [2025-06-18 authorization spec](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization):
  - Discovery: protected-resource metadata (RFC 9728) and authorization-server metadata (RFC 8414); a `401` carries a `WWW-Authenticate` header that points to it.
  - Sign-in: dynamic client registration (RFC 7591), then the authorization-code flow with PKCE S256 and a consent page.
  - Tokens: bound to `/mcp` through the resource indicator (RFC 8707) and revocable (RFC 7009). Refresh tokens rotate, and reusing an old one revokes the whole grant.
- 12 tools (below), each with a full description and MCP annotations (read-only, destructive, idempotent). Pydantic checks every input. Mistakes come back as tool errors Claude can act on, for example `gst_rate: Input should be 0, 5, 12, 18 or 28 (got 15)`.
- `create_invoice` is idempotent. Claude can pass an `idempotency_key`; a retry with the same key returns the same invoice with `duplicate: true`. Without a key, an identical invoice to the same client created by Claude within the last two minutes is also treated as a retry.

**Invoicing**
- **Dashboard:** outstanding, overdue, collected this month and paid this financial year; filters; payments clients say they've made, waiting for you to confirm.
- **Invoice editor:** client and place of supply, HSN/SAC per line, GST. The total previews as you type (including IGST) and the server recalculates it on save. Mark as sent, Mark as paid, Cancel, Download PDF, Email reminder. An activity timeline shows who did what: Claude, you, the client or Hisaab. If Claude changes an invoice while you have it open, your save is refused rather than silently overwriting Claude's change.
- **PDF invoices** made on the server with fpdf2 and DejaVu Sans, so ₹ prints correctly. Download from the editor or from the public page.
- **Address book:** clients with email, GSTIN, state and address, and what each one owes. A client with invoices can't be deleted.
- **Recurring invoices:** weekly, monthly, quarterly or yearly, either issued and sent or saved as drafts. Each period is issued exactly once, even if the job runs twice.
- **Overdue reminders** by email (Brevo's free plan): 2 days before the due date, 1 day after and 7 days after, each sent once per invoice, with replies going to your own email address. Each user can switch them off. A manual reminder can be sent at most once in 20 hours.
- **Public invoice page** at `/i/<slug>`: works on a phone, prints well, shows a UPI QR code made on the server and a `upi://pay` link, and has an **I've paid** button for the client. Payments are never automatic: "paid" is what you mark.

**Production hygiene**
- **Migrations:** Alembic runs automatically on start. A database from before migrations existed is detected and stamped, so the live data upgraded in place.
- **CSRF:** a per-session token on every form, plus a check that refuses cross-site POSTs.
- **Security headers:** a strict CSP with no inline scripts, HSTS, `X-Frame-Options: DENY`, COOP and a Permissions-Policy.
- **Rate limits and audit log:** limits on login, sign-in links, sign-ups, MCP, OAuth, public pages and PDFs, answered with `429` and `Retry-After`. An audit log records sign-ins, links and OAuth grants, and users see theirs in Settings.
- **Logs and health checks:** JSON logs with a request ID that also goes to the browser as `X-Request-ID`. `/healthz` is for liveness and `/readyz` checks the database and the schema version.
- Operator notes (backups, the daily job, rotating secrets) are in [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Mobile app

An Expo and React Native app (TypeScript) for the same account and invoices, in [`mobile/`](mobile).

**[Download the Android APK](https://github.com/HxrshRaj/Hisaab/releases/tag/mobile-v1.0.0)** (Android 7 or later; your phone will ask you to allow installs from the browser). It talks to the live demo. Sign in with `demo@hisaab.app` and `hisaab-demo-2026`.

<p>
<img src="docs/mobile/dashboard.png" width="180" alt="Dashboard: outstanding, overdue and paid this month">
<img src="docs/mobile/invoices.png" width="180" alt="Invoice list with search and status filters">
<img src="docs/mobile/detail.png" width="180" alt="Invoice detail with mark as paid and share buttons">
<img src="docs/mobile/new-invoice.png" width="180" alt="New invoice form with a live total">
<img src="docs/mobile/dark-invoices.png" width="180" alt="Invoice list in dark mode">
</p>

Screenshots from the end-to-end test, on an Android 14 emulator.

- **Sign in** opens Hisaab's own page in the browser, using the same OAuth 2.1 + PKCE flow as Claude. The app never sees the password, and keeps its tokens in the phone's secure storage.
- **Invoices:** search, filter, create, edit, mark as sent or paid (it asks first), and share the public link or the PDF from the phone's share sheet.
- **Dashboard:** outstanding, overdue and paid this month.
- **Offline:** invoices you have loaded stay readable. Changes show at once and roll back if the server refuses them.
- **Typed end to end:** the client's types are generated from the backend's OpenAPI schema, and CI fails if they drift.
- **Dark mode** follows the phone, and controls have screen-reader labels.
- **Overdue notifications** go through Expo's free push service. They are off until the server has `PUSH_ENABLED=1` and the app is built with an Expo project ID.

```
cd mobile
npm ci
npm test && npm run lint && npm run typecheck
adb reverse tcp:8000 tcp:8000                                     # lets the emulator reach a server on this computer
EXPO_PUBLIC_API_URL=http://localhost:8000 npx expo run:android   # leave the variable out to use the live demo
```

CI builds the app, starts an Android 14 emulator and runs [this Maestro flow](mobile/.maestro/invoice.yaml) against a local server: sign in, create an invoice, send it, mark it paid, then find it by search and filter.

**iOS has not been run.** It needs a Mac. CI generates the iOS project from the config to check it is valid, but nothing has compiled or opened it.

## MCP tools

| Tool | Annotations | What it does |
| --- | --- | --- |
| `create_invoice` | idempotent with a key | Creates and sends an invoice, adding the client if new. Takes client GSTIN, state or place of supply, HSN/SAC per line and an `idempotency_key`. Returns tax lines, total, amount in words, public, PDF and edit links, and warnings (for example "no UPI ID set"). |
| `list_invoices` | read-only | Filter by status (including `overdue`) or client. |
| `get_invoice` | read-only | Everything about one invoice, including CGST/SGST/UTGST or IGST. |
| `update_invoice` | idempotent | Changes only what is passed: lines, due date, notes, GST rate, place of supply. Refused once paid or cancelled. |
| `mark_invoice_paid`, `cancel_invoice` | destructive | Status changes; Claude asks before calling them. |
| `send_payment_reminder` | destructive | Emails the client now (at most once in 20 hours). |
| `get_summary` | read-only | Outstanding, overdue, collected this month and this financial year, top clients. |
| `list_clients`, `save_client` | read-only / idempotent | The address book. |
| `create_recurring_invoice` | — | A schedule that issues the invoice every week, month, quarter or year. |
| `update_business_profile` | idempotent | Business name, GSTIN, state, address, and the UPI ID if none is set. Replacing a UPI ID needs the user, signed in. |

Every tool call writes an activity-log row with `actor=claude`.

## Architecture

```mermaid
flowchart LR
    U([Freelancer]) -- "Invoice Meridian ₹45,000, 18% GST" --> C[Claude]
    C -- "OAuth 2.1 + PKCE<br/>/authorize, /token, /register" --> H
    C -- "MCP tools/call<br/>POST /mcp (Bearer)" --> H[Hisaab<br/>FastAPI, one process]
    H --- DB[(Neon Postgres<br/>Alembic migrations)]
    U -- "dashboard, editor, settings" --> H
    H -- "sign-in links, reminders" --> B[Brevo email API]
    G[GitHub Actions cron<br/>09:00 IST] -- "POST /tasks/daily" --> H
    K([Client]) -- "/i/&lt;slug&gt;, PDF, UPI QR" --> H
```

```
app/
  main.py          App setup: middleware (security headers, request IDs, access log), /healthz, /readyz, /tasks/daily, routing
  mcp_server.py    FastMCP tools and the /mcp endpoint (Bearer or secret link, rate limited)
  oauth.py         OAuth authorization server for MCP clients, built on the MCP SDK's auth routes, state in Postgres
  api.py           JSON API for the mobile app (/api/v1), same OAuth tokens
  push.py          Overdue notifications through Expo's push service (off by default)
  accounts.py      Email-link and GitHub sign-in, sign-up, welcome step
  web.py           Pages: dashboard, editor, clients, recurring, settings, consent, public invoice, PDF
  services.py      Invoice, client, token and recurring logic, shared by the web app and the MCP tools
  gst.py           GSTIN checksum, state codes, place of supply rules, financial years, amount in words
  money.py         Paise maths: CGST/SGST halves and IGST, ₹ formatting
  pdf.py           Invoice PDFs (fpdf2 + bundled DejaVu fonts)
  reminders.py     Reminder schedule and sending; the daily job
  mail.py          Brevo client (swapped for an outbox in tests)
  migrate.py       Runs Alembic on start, stamping pre-migration databases
  audit.py, ratelimit.py, logs.py, auth.py, validation.py, upi.py, models.py, db.py, seed.py
migrations/        Alembic: 0001 is the original schema, 0002 adds everything above, 0003 adds phones for push,
                   0004 "sign out everywhere"
mobile/            Expo + React Native app (see Mobile app)
```

- **One process** serves the website, the OAuth server and the MCP server. MCP is stateless (JSON responses, no in-memory sessions), so Claude's next call still works after the free instance sleeps and restarts.
- **The server is the source of truth for money.** Amounts are integer paise, never floats. Totals are computed from line items and never stored. The browser preview does the same maths in BigInt paise.
- **Secrets at rest are hashes.** Connector links, OAuth codes and tokens, and sign-in links are stored only as SHA-256 hashes. The exception is OAuth client secrets, which the MCP SDK compares in plain text. Public invoices use unguessable 22-character slugs and are `noindex`.

## Local stack and security testing

```
docker compose up --build   # app + PostgreSQL 17 on http://localhost:8000
```

The repository includes a full security assessment of the app (OWASP Top 10 / WSTG) in
[docs/pentest-report.md](docs/pentest-report.md): scope, methodology, findings with CVSS,
fixes and retests. A GitHub Actions workflow ([.github/workflows/zap.yml](.github/workflows/zap.yml))
runs the OWASP ZAP baseline scan against the booted app on every push.

The [threat model](docs/security/threat-model.md) (data flow diagram, STRIDE per component) is written for readers who don't
code. The [design review](docs/security/design-review.md) covers authentication, least privilege, encryption and secrets,
with a prioritised fix list and the test that proves each fix.

## Tests

```
pytest -q                                   # in-memory SQLite
TEST_DATABASE_URL=postgresql://... pytest -q # against Postgres
ruff check . && ruff format --check .
```

**297 tests** (10 of them need Postgres). They cover:
- **GST:** checksums, place of supply in every case (same state, union territory, other state, export), rounding and the FY rollover.
- **Money:** amount in words up to crores.
- **Accounts:** email-link and GitHub sign-in (GitHub is mocked), the CSRF token, rate limits and the audit log.
- **Isolation:** users can't see each other's data across pages, MCP tools and OAuth grants.
- **OAuth:** the full flow, including PKCE failure, wrong resource, refresh rotation and reuse detection, and revocation.
- **MCP:** every tool over real HTTP JSON-RPC, idempotent create, tool annotations, revoked links.
- **Features:** recurring invoices (each period issued once, catch-up), reminders (schedule, once per kind, opt-out) and PDFs (they open and include ₹ and IGST).
- **Mobile API:** sign-in tokens, isolation between users, edit conflicts, partial updates that never wipe client details, and push notices sent once per invoice.
- **Migrations:** a pre-migration database upgrades with its tokens and invoices still working; the models match the migrations; a downgrade and re-upgrade round trip works.
- **Security design:** every fix in the [design review](docs/security/design-review.md), and what the restricted database role can and can't do.
- The no-AI scan.

CI (`.github/workflows/ci.yml`) runs ruff and the suite on SQLite and on PostgreSQL 17. A second job then boots the app and runs both smoke scripts against it. A third checks the [mobile app](#mobile-app): lint, types, tests, and that its API client matches the backend.

### What was verified with real MCP clients

These checks were run by hand against a local server, not against the live deployment:

- **[MCP Inspector](https://github.com/modelcontextprotocol/inspector) CLI 2.20.0**, connected over `--transport http` with a secret link:
  - `tools/list` returned all 12 tools.
  - `create_invoice` with an `idempotency_key`, called twice, returned the same `HSB-2026-27-0005` with IGST ₹4,500.00 and a total of ₹29,500.00 both times; the first answer had `duplicate: false`, the second `duplicate: true`.
  - `gst_rate: 15` came back as a tool error.
  - `get_summary` returned the totals.
  - A wrong token got `401`.
- **`scripts/oauth_smoke.py`** uses the official MCP Python SDK's `OAuthClientProvider`: a `401`, then discovery, dynamic registration, PKCE, consent, the token, `initialize`, `tools/list` and `get_summary`. All passed.
- **`scripts/mcp_smoke.py`** creates an invoice, checks the public page and its UPI link, and checks that a wrong token is refused. All passed.
- **Not verified:** connecting from claude.ai itself, the Inspector's browser OAuth UI, real email delivery through Brevo, and a real GitHub sign-in. Those need the production keys.

## Run it locally

Requires Python 3.12.

```
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Open http://localhost:8000. With no `DATABASE_URL`, data goes in `./hisaab.db` (SQLite) and migrations run on start. Without Brevo keys, sign-in links are shown on the page instead of being emailed (in local development only). See `.env.example` for all the settings. All of them are optional locally.

## Deploy (Render + Neon, both free, no card)

1. **Neon:** create a project and copy its connection string.
2. **Render:** **New → Blueprint**, pick this repository. Render reads `render.yaml`. Paste the Neon string into `DATABASE_URL`. `SECRET_KEY` is generated for you.
3. Optional, in Render's **Environment**:
   - `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`, from a GitHub OAuth app with callback `https://<host>/auth/github/callback`
   - `BREVO_API_KEY` and `MAIL_FROM`, a sender address you verified in Brevo
   - `CRON_SECRET`, shared with the GitHub Actions daily job
4. Open `https://<host>/readyz`. It should return `{"status":"ok", ... "migrated":true}`.
5. Check MCP from outside: `python scripts/oauth_smoke.py https://<host> demo@hisaab.app hisaab-demo-2026`.

Backups, migrations on an existing database and the daily job: [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Known limitations

- **Payments are manual.** Hisaab doesn't see bank transactions: "paid" is what the freelancer marks, and "I've paid" is the client's word until confirmed. A payment-gateway webhook would close this gap.
- **UPI links depend on the payer's app.** `upi://` links open only on a phone with a UPI app. Some apps limit payments made from links, and person-to-person UPI is usually capped (often ₹1 lakh a day).
- **No e-invoicing (IRN), e-way bills or GST returns.** Those are for businesses above the e-invoicing turnover threshold, or would need a GSP. Hisaab doesn't check GSTINs against the GST portal either; the checksum catches typos, not cancelled registrations.
- **Details are live, not snapshotted.** Changing your business profile or a client's details changes old invoices too, paid ones included.
- **One currency (INR).** An export invoice is still in rupees.
- **Free-tier limits.** The server sleeps after 15 idle minutes, so the first request takes about a minute. Rate limits live in memory and reset on restart. Reminders are sent once a day by GitHub Actions, whose scheduled runs can start late.
- **Email depends on Brevo's free plan.** It has a daily sending limit; without Brevo keys, email sign-in and reminders are off in production.
- **The demo account is shared.** Anyone can edit its data, and its password is public on purpose.
