# Hisaab

**Invoices and UPI payment links for Indian freelancers and small agencies. You ask Claude for them.**

A freelancer types *"Invoice Acme Pvt Ltd ₹45,000 for November logo and brand guide work, due in 15 days, 18% GST"* into Claude. Claude calls Hisaab's MCP tools, and an invoice numbered `HSB-2026-0001` appears with a public link. The client opens the link, sees a clean, printable invoice with CGST and SGST split out, then scans a UPI QR code or taps **Pay ₹53,100.00 via UPI**. The freelancer can change anything in the dashboard: line items, GST, due date, notes. When the money arrives, they mark the invoice paid. A client can also press **I've paid**, which flags the invoice for the freelancer to check. The dashboard shows what is outstanding, what is overdue and what came in this month.

Hisaab contains no AI. Claude, on the customer's own Claude plan, understands the request and writes the invoice. Hisaab stores it, checks it, renders it, hosts it and tracks it.

```mermaid
flowchart LR
    U([Freelancer]) -- "Invoice Acme ₹45,000, 18% GST" --> C[Claude<br/>claude.ai or Desktop]
    C -- "MCP tools/call create_invoice<br/>POST /mcp/&lt;token&gt;" --> H[Hisaab<br/>FastAPI + Postgres]
    H -- "HSB-2026-0001, ₹53,100.00,<br/>public link" --> C
    U -- "edits, marks paid" --> D[Dashboard]
    D --- H
    H --- P["/i/&lt;slug&gt;<br/>invoice + UPI QR"]
    K([Client]) -- "opens link, pays in UPI app,<br/>taps I've paid" --> P
```

*Claude thinks. Hisaab keeps it live.*

## Try it

- **Live app:** https://hisaab-88sd.onrender.com (free Render instance: the first visit after 15 idle minutes takes about a minute to wake)
- **Demo login:** `demo@hisaab.app` / `hisaab-demo-2026`
- **MCP URL format:** `https://<host>/mcp/<connector-token>`. Each user's own URL is in **Settings**.

The demo account has 3 clients and 4 invoices: one paid, one overdue, one the client says they've paid, and one sent. Its UPI ID, `studioasha@hisaabdemo`, deliberately points at no real bank, so nobody who scans a demo QR code can pay a stranger. To try a real payment, change it in Settings to a UPI ID of your own.

The demo account is shared, so other reviewers can see your changes, and anyone who regenerates the demo connector link breaks everyone else's copy.

## Features

- **8 MCP tools** that Claude can use: create, list, read, update, mark paid, cancel, summarise, update the business profile.
- **Public invoice page** at `/i/<slug>`. It is printable (print CSS), works on a phone, shows a QR code generated on the server and has a `upi://pay` deep link. A banner shows the status: Due in N days, Due today, Overdue, Payment reported, Paid or Cancelled. Clients get an **I've paid** button.
- **Dashboard:** Outstanding, Overdue and Collected-this-month cards; a table with status pills and filters by status and client; a recent-activity feed.
- **Invoice editor:** client details (picking a known client fills in the rest), line items you can add, remove and reorder, GST, due date and notes. The total updates as you type, and the server recalculates it on save. Mark as sent, Mark as paid, Cancel, Copy public link. An **activity timeline** shows "Created by Claude", "Edited by you" and "Marked as paid by the client".
- **Safe editing alongside Claude:** if Claude changes an invoice while you have it open, your save is refused, so it can't silently overwrite Claude's change.
- **Settings:** business name, UPI ID (checked to look like `name@bank`), GSTIN (checked against the 15-character format), address, your personal MCP URL with a copy button, and **Regenerate link**.
- **Money is exact:** amounts are integer paise and never floats. Rupees are shown with Indian digit grouping (`₹1,23,456.00`).

## Connect Hisaab to Claude

### claude.ai (web, desktop or mobile app)

1. Log in to Hisaab, open **Settings** and copy your connector link (`https://<host>/mcp/<token>`).
2. In Claude, go to **Settings → Connectors → Add custom connector**.
3. Give it a name (`Hisaab`), paste the link and leave the OAuth fields empty. Then save.
4. In a chat, turn on Hisaab from the tools menu if it isn't on already, and try one of the prompts below.

The token in the URL is the credential, so there is no sign-in step. Which Claude plans can add custom connectors is up to Anthropic; check the current Claude help pages.

### Claude Desktop through `mcp-remote` (fallback)

Edit `claude_desktop_config.json` (**Settings → Developer → Edit Config**):

```json
{
  "mcpServers": {
    "hisaab": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<host>/mcp/<token>"]
    }
  }
}
```

Restart Claude Desktop. For a local server, use `http://localhost:8000/mcp/<token>` and add `"--allow-http"` to `args`.

### Prompts to try

1. *"Invoice Acme Pvt Ltd ₹45,000 for November logo + brand guide work, due in 15 days, 18% GST. Their email is ap@acme.example."*
2. *"Who owes me money right now? Anything overdue?"*, then *"Push the Meridian invoice's due date to the 31st and add a note that a 2% late fee applies after that."*
3. *"Bill Nila Skincare for 12.5 hours of retouching at ₹1,200 an hour plus a ₹6,000 rush fee, 5% GST, due in a week. Then show me the summary for this month."*

## MCP tools

| Tool | What it does |
| --- | --- |
| `create_invoice(client_name, line_items[{description, quantity, unit_price_rupees}], due_in_days=15, gst_rate=0, notes=None, client_email=None)` | Creates the invoice (status `sent`, so the link is live), adding the client if they're new (names match case-insensitively). Returns the number, line amounts, subtotal, CGST, SGST, total, `public_link` and `edit_link`. Warns if no UPI ID is set. |
| `list_invoices(status=None, client_name=None)` | A short list: number, client, total, status, due date and an overdue flag. `status` can also be `overdue`. |
| `get_invoice(invoice_number)` | Everything about one invoice. |
| `update_invoice(invoice_number, line_items=None, due_date=None, notes=None, gst_rate=None)` | Changes only what is passed. Refused once an invoice is paid or cancelled. |
| `mark_invoice_paid(invoice_number)` / `cancel_invoice(invoice_number)` | Status changes. Marked destructive, so Claude asks before calling them. |
| `get_summary()` | Outstanding, overdue, collected this month, payments to confirm, top clients. |
| `update_business_profile(business_name=None, upi_id=None, gstin=None, address=None)` | Changes the details printed on every invoice. |

Pydantic validates every input. Mistakes come back as tool errors Claude can act on, for example `Please fix and try again. gst_rate: Input should be 0, 5, 12, 18 or 28 (got 15)` or `HSB-2026-0001 is paid, so it can no longer be edited.` Every tool call writes an activity-log row with `actor=claude`.

## Architecture

```
app/
  main.py         FastAPI app: sessions, security headers, cross-site POST check, /healthz, mounts
  mcp_server.py   FastMCP tools and the /mcp/<token> endpoint (Streamable HTTP, stateless, JSON responses)
  web.py          Pages: landing, login, dashboard, editor, settings, public invoice
  services.py     All invoice logic; the web app and the MCP tools share it
  money.py        Paise maths, GST, ₹ formatting
  upi.py          upi://pay links and SVG QR codes (qrcode library, generated locally)
  validation.py   Pydantic models and rules (UPI ID, GSTIN, line items)
  models.py, db.py, auth.py, seed.py, clock.py
  templates/, static/   Jinja2, one CSS file, one small JS file, no build step
```

- **One process** serves the website and the MCP server. `/mcp` is mounted into FastAPI. The rest of the path is the user's token, which is checked against the database before the request reaches the MCP SDK. An unknown token gets `401`.
- **Stateless MCP** (`stateless_http`, JSON responses): no session lives in memory. When the free Render instance sleeps and restarts, Claude's next call still works. `GET` returns `405`, because the server never pushes messages.
- **Tool calls run in a worker thread** with their own database session, so a slow Neon wake-up doesn't block other requests.
- **The server is the source of truth for money.** Each line is `quantity × unit price`, rounded half-up to the paisa. CGST and SGST are each the subtotal × (rate ÷ 2), rounded half-up, so the two halves always match, as they would on a GST invoice. The JS preview does the same sums in BigInt paise.
- **Security:** bcrypt passwords and a signed `SameSite=Lax` session cookie (`Secure` in production). Form posts from other sites are refused. A Content-Security-Policy with no inline scripts. Every query is scoped to the logged-in user, so another user's invoice is a 404. Public pages are looked up by an unguessable 22-character slug, drafts are hidden from everyone but their owner, and `noindex` is set. Tokens are redacted from the access log (`/mcp/[hidden]`), and SQL errors hide bound parameters.

## Data model

```mermaid
erDiagram
    User ||--o{ Client : has
    User ||--o{ Invoice : issues
    Client ||--o{ Invoice : receives
    Invoice ||--|{ LineItem : contains
    Invoice ||--o{ ActivityLog : records
    User {
      string email
      string password_hash
      string business_name
      string upi_id
      string gstin
      string connector_token
    }
    Invoice {
      string number "HSB-2026-0001, per user and year"
      string slug "random, public"
      date issue_date
      date due_date
      string status "draft, sent, client_marked_paid, paid, cancelled"
      int gst_rate "0, 5, 12, 18, 28"
      string created_by "claude or human"
      datetime paid_at
    }
    LineItem {
      string description
      decimal quantity "stored as thousandths"
      bigint unit_price_paise
      int position
    }
    ActivityLog {
      string actor "claude, human, client"
      string action
      string detail
    }
```

Totals are never stored. They are computed from the line items whenever they're needed. `ActivityLog.invoice_id` is empty for account-level events, such as Claude reading the summary.

## Why there's no AI inside

The assignment, and the business model, is that Claude does the thinking on the customer's own plan. Hisaab has no model calls, AI SDK, API key or AI environment variable. `tests/test_no_ai.py` and a CI step scan the shipped code, the requirements and the deploy files for AI packages and keys on every push. A manual check before submission:

```
$ grep -rniE "openai|anthropic|generativeai|genai|langchain|mistralai|cohere|ollama|litellm|_API_KEY" \
    app scripts requirements*.txt Dockerfile render.yaml .env.example
(no output)
```

Across the whole repository, those words appear only in this README, the CI step and the test that forbid them. None of the installed packages is an AI SDK.

## Cost per customer

Hosting only. Render's free web service plus Neon's free Postgres cost ₹0 for a demo. Each invoice is a few rows, so the free 0.5 GB of Neon storage holds hundreds of thousands of them. Hisaab pays nothing per invoice and nothing per Claude request, because Claude's work is billed to the customer's own Claude plan. At real scale, a paid Render instance and a paid Neon plan cost the same no matter how many invoices Claude writes.

## Run it locally

Requires Python 3.12.

```
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
```

Open http://localhost:8000 and log in with `demo@hisaab.app` / `hisaab-demo-2026`. With no `DATABASE_URL`, data goes in `./hisaab.db` (SQLite). Settings shows your local MCP URL.

Environment variables (all optional locally, see `.env.example`):

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Postgres connection string. `postgres://` and `postgresql://` both work. |
| `SECRET_KEY` | Signs the session cookie. Required in production. |
| `DEMO_PASSWORD` | Demo account password. The default is `hisaab-demo-2026`. The demo password is reset to this value on every start. |
| `PUBLIC_BASE_URL` | Used in links handed to Claude. Falls back to Render's `RENDER_EXTERNAL_URL`, then `http://localhost:8000`. |

## Tests

```
pytest -q                               # 108 tests, in-memory SQLite
ruff check . && ruff format --check .
```

The tests cover:
- paise maths and GST rounding (half-up, equal halves)
- Indian digit grouping
- UPI link building and encoding (spaces, `&`, `+`, `@`, Unicode)
- QR output
- UPI ID and GSTIN validation
- invoice numbering per user and per year
- every MCP tool over real HTTP JSON-RPC: happy path, bad input, wrong or missing token, unknown tool, regenerated token
- that every tool logs `actor=claude`
- permissions: user A can't read or change user B's invoices; a public slug shows only that invoice and no account details; drafts are private
- status transitions, including that a paid or cancelled invoice can't be edited
- client "I've paid" followed by confirm or reject
- stale-edit protection, cross-site POST refusal, token redaction in logs, and the no-AI scan

CI (`.github/workflows/ci.yml`) runs ruff and the whole suite twice: once on SQLite and once on a real PostgreSQL 17 service (`TEST_DATABASE_URL`).

**End-to-end MCP check** against a running server, using the official MCP Python client:

```
python scripts/mcp_smoke.py http://localhost:8000/mcp/<token>
```

It connects, checks all 8 tools are listed and calls `create_invoice` (₹45,000 + 18% GST). It then checks that bad input is refused and that `list_invoices` finds the new invoice. Finally it opens the public link like a client would, checks that the page shows `₹53,100.00`, a QR code and a `upi://pay?...am=53100.00` link, and confirms a wrong token gets `401`. Note that the script really creates an invoice. You can also point the MCP Inspector at the same URL: `npx @modelcontextprotocol/inspector --cli <url> --transport http --method tools/list`.

## Deploy (Render + Neon, both free, no card)

1. **Neon:** sign up at neon.tech and create a project, picking the region nearest your Render region (for example AWS Singapore). On the dashboard, click **Connect** and copy the connection string. The pooled one is fine. It looks like `postgresql://user:pass@ep-xxx-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
2. **Render:** sign up at render.com with GitHub. Choose **New → Blueprint**, pick this repository and Render reads `render.yaml`. When asked, paste the Neon string into `DATABASE_URL`. Leave `PUBLIC_BASE_URL` empty, or set it to your final URL. `SECRET_KEY` is generated for you. Click **Apply**.
3. Wait for the build (about 2 minutes), then open `https://<service>.onrender.com/healthz`. It should return `{"status":"ok","database":"postgresql"}`; `sqlite` there means `DATABASE_URL` is missing. On start-up the app creates the tables and the demo account.
4. **Check MCP is reachable from outside:** log in as the demo user, copy the MCP URL from Settings, then from your own machine run:
   ```
   python scripts/mcp_smoke.py https://<service>.onrender.com/mcp/<token>
   ```
   Every line should say PASS. Then add the URL in claude.ai (**Settings → Connectors → Add custom connector**) and ask *"What's my Hisaab summary?"*. Claude should call `get_summary`.

Free Render services sleep after 15 minutes without traffic, and the first request after that takes about a minute. Open the site once before a demo so Claude's first tool call doesn't time out. `/healthz` deliberately doesn't touch the database, so Render's health checks don't keep Neon awake and use up its free compute hours.

With Docker instead: `docker build -t hisaab . && docker run -p 8000:8000 -e SECRET_KEY=change-me hisaab`.

## Known limitations

- **No payment reconciliation.** Hisaab doesn't see bank transactions. "Paid" is whatever the freelancer marks, and "I've paid" is the client's word until confirmed. A payment-gateway webhook (Razorpay, Cashfree) would close this gap.
- **The UPI link depends on the payer's UPI app.** `upi://` links only open on a phone with a UPI app installed; on a desktop the payer must scan the QR code. Some UPI apps limit or block payments made from links, and person-to-person UPI transfers are usually capped (often ₹1 lakh a day), so very large invoices may need a bank transfer instead.
- **Intra-state GST only.** The tax is always split into CGST and SGST; there is no IGST for clients in other states, no HSN/SAC codes and no e-invoicing (IRN).
- **Demo-grade auth.** There is no sign-up page, password reset, login rate limiting or 2FA. The connector token is stored in plain text so Settings can show it. Treat the MCP URL as a password, and regenerate it if it leaks. Render's own edge logs may record request paths.
- **Details are live, not snapshotted.** Changing your business profile or a client's address changes old invoices too, paid ones included.
- **No migrations.** Tables are created with `create_all`. A schema change on an existing database would need Alembic.
- **One currency (INR)** and no PDF file. Use the browser's Print → Save as PDF; the page has print styles.
