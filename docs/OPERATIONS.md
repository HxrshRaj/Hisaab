# Running Hisaab in production

Hisaab runs on one free Render web service with a free Neon Postgres database. This page covers
what the operator (you) does: deploys, migrations, backups, the daily job, logs and incidents.

## Endpoints for monitoring

| Path | What it checks | Use it for |
| --- | --- | --- |
| `GET /healthz` | The process is up. It never touches the database, so it doesn't keep Neon awake. | Render's health check |
| `GET /readyz` | `SELECT 1` on the database and that the schema is at the latest Alembic revision. `503` with a reason otherwise. | Uptime monitors, the daily job, after a deploy |

## Deploys and migrations

The schema is managed by Alembic (`migrations/`). On every start, `app/migrate.py`:

1. stamps a database created before Alembic existed (it has a `users` table but no
   `alembic_version`) as revision `0001`, the original schema, and then
2. runs `alembic upgrade head`.

Set `MIGRATE_ON_START=0` to switch that off and run migrations by hand instead:

```
DATABASE_URL=<neon url> alembic upgrade head
alembic current          # shows the revision the database is at
```

Migration `0002` only adds tables and columns and copies data. Each user's old connector token
becomes a hashed "Original link" in Settings, so MCP URLs already pasted into Claude keep
working. It never drops a column. `alembic downgrade 0001` reverses it, but loses everything
created after the upgrade (OAuth grants, reminders, recurring schedules, GST fields).

Migration `0003` adds one column, `users.session_epoch` ("Sign out everywhere").

If `MIGRATION_DATABASE_URL` is set, migrations use it and the app itself runs as the restricted
role in `DATABASE_URL`. Setup steps: [design review, R8](security/design-review.md#finishing-r8-on-the-live-database).

**Before deploying a release with a new migration, take a backup** (next section).

## Backups

Neon's free plan keeps a short restore window (history) for the project. To keep a copy you
control:

- **Before a migration: make a Neon branch.** Neon console → your project → **Branches → New
  branch** from `main`, named for the date (for example `backup-2026-12-21`). A branch is an
  instant copy-on-write snapshot and costs nothing until data diverges. To roll back, point
  `DATABASE_URL` at the branch's connection string, or restore `main` from it.
- **A file you keep:** with PostgreSQL client tools installed,

  ```
  pg_dump --format=custom --no-owner "<neon url>" -f hisaab-YYYY-MM-DD.dump
  pg_restore --no-owner --dbname "<empty database url>" hisaab-YYYY-MM-DD.dump
  ```

  Store dumps somewhere private: they contain client names, emails, addresses and OAuth client
  records. Secrets in the database (connector links, OAuth tokens, sign-in links) are stored as
  SHA-256 hashes, so a leaked dump does not hand out working tokens.

## The daily job

Render's free plan has no cron, so `.github/workflows/daily.yml` runs at 03:30 UTC (09:00 IST).
It waits for `/readyz` (waking the service if it was asleep), then calls `POST /tasks/daily` with
`Authorization: Bearer <CRON_SECRET>`. That issues recurring invoices that are due and sends
payment reminders (2 days before the due date, 1 day after, 7 days after; each once per invoice).

Set it up once:

1. Pick a long random string, for example from `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. Render → the hisaab service → **Environment** → add `CRON_SECRET` with that value.
3. GitHub → the repository → **Settings → Secrets and variables → Actions** → add
   `HISAAB_URL` (`https://hisaab-88sd.onrender.com`) and `CRON_SECRET` (the same value).

Without those secrets the workflow skips itself. You can also run it from the Actions tab
(**Run workflow**). Recurring invoices are also issued whenever their owner opens the dashboard,
so a missed run doesn't lose an invoice. It only delays it.

## Optional features and their environment variables

| Feature | Variables | Without them |
| --- | --- | --- |
| Continue with GitHub | `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | The button is hidden |
| Emailed sign-in links, payment reminders | `BREVO_API_KEY`, `MAIL_FROM` (a sender verified in Brevo) | Email sign-in is unavailable in production (links are shown on the page only in local development); reminder buttons are hidden |
| Daily job | `CRON_SECRET` (+ the GitHub secrets above) | `/tasks/daily` refuses every call with `401` |
| Log format | `LOG_FORMAT=json` or `text` | JSON in production, text locally |

GitHub OAuth app settings (github.com → **Settings → Developer settings → OAuth Apps → New**):
homepage `https://hisaab-88sd.onrender.com`, callback
`https://hisaab-88sd.onrender.com/auth/github/callback`. Hisaab asks only for `read:user` and
`user:email`, and accepts only an email address GitHub reports as verified.

## Logs

Each request writes one JSON line to stdout (Render → **Logs**): `method`, `path`, `status`,
`ms` and a `request_id`. The same ID is returned to the browser as `X-Request-ID`, so a user's
error report can be matched to the log line. Secrets in URLs (MCP links, invoice
links, every query string) are replaced with `[hidden]`, and SQL errors don't include bound parameters.

Security events (sign-ins, failed password logins, new MCP links, revoked links, OAuth
approvals and disconnections) go to the `audit_events` table. Each user sees their last 15 in
Settings → Security log.

## Rate limits

Limits are per process and kept in memory, so they reset on restart. That is enough for one
free instance; with several instances they would need a shared store such as Redis.

| Bucket | Limit |
| --- | --- |
| Password login | 10 per 5 minutes per IP |
| Sign-in link requests | 5 per 15 minutes per IP and per email address |
| New accounts | 5 per hour per IP |
| MCP calls | 120 per minute per IP |
| OAuth endpoints | 30 per minute per IP |
| Public invoice pages | 60 per minute per IP |
| PDF downloads | 20 per minute per IP |
| Reminder emails | 25 per day per account (counted in the database, so it survives a restart) |

Over the limit, the response is `429` with a `Retry-After` header.

## If a secret leaks

- **An MCP link:** the user revokes it in Settings → Secret links (or **Regenerate**, which
  revokes all of them).
- **An OAuth grant:** Settings → Connected apps → **Disconnect** revokes its access and refresh
  tokens. A refresh token that is used twice revokes its whole grant automatically.
- **A browser session:** the user presses Settings → **Sign out everywhere**.
- **`SECRET_KEY`:** change it in Render. Every session cookie and pending OAuth consent becomes
  invalid, so everyone has to sign in again. Stored data is unaffected.
- **`GITHUB_CLIENT_SECRET` / `BREVO_API_KEY`:** rotate it at GitHub or Brevo, then update Render.

## Cold starts

A free Render service sleeps after 15 minutes without traffic, and the first request then takes
about a minute while it wakes. While it wakes, the answer comes from Render, not Hisaab: a
quick `curl` of `/healthz` during one wake-up got `502` before it got `200`. Claude's first tool call after a long idle period can time out. Open the site (or
`/readyz`) first, then retry in Claude.
