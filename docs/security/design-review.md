# Hisaab security design review

Reviewed 23 December 2026 against the code in this repository. It covers what the [threat model](threat-model.md) needs from the design: what we protect, who may do what, how little access each part can work with, encryption and secrets. It ends with a [prioritised fix list](#remediation-list).

## 1. Confidentiality, integrity, availability of invoice data

| Data | Confidentiality | Integrity | Availability |
| --- | --- | --- | --- |
| UPI ID | Low: printed on every invoice | **Critical**: a wrong one sends money to a stranger | Medium |
| Amounts, GST, status | High: business-sensitive | **High**: a legal tax document | Medium |
| Client names, emails, GSTINs, addresses | **High**: other people's personal data | Medium | Medium |
| Sign-in links, sessions, tokens | **Critical** | Critical | Low: can be reissued |
| Security log | Medium: contains IP addresses | **High**: worthless if it can be edited | Medium |

What follows from this:

- **Integrity of the UPI ID matters most**, yet it was protected no better than a postal address. That became R1.
- Totals are **never stored**. They are calculated from the line items in integer paise, so a stored total can't disagree with its lines.
- The supplier's state and tax type are fixed when an invoice is issued. **Gap:** name, address, GSTIN and UPI ID are read live, so a profile edit changes the look of old invoices (already listed in the README).
- Availability is modest by choice: one free server, one free database, manual backups. A paused service delays reminders but loses nothing.

## 2. Authentication and authorisation

*Authentication* is "who are you?". *Authorisation* is "are you allowed to do this?". Hisaab does them in separate steps, and each path below does both.

| Path in | Who are you? | Are you allowed? |
| --- | --- | --- |
| Browser | Email link (15 min, once), GitHub (verified email) or the demo password. Then a signed cookie holding the user's ID and a session number | Each query filters by the signed-in user; someone else's invoice answers 404, the same as one that doesn't exist |
| Claude over OAuth | An access token (1 hour), looked up by its hash; must be issued for this server and not revoked | Owner's data only. The scope is checked **when each tool runs**: `invoices:read` connections can call read-only tools only |
| Claude over a secret link | A secret in the URL, looked up by its hash | Owner's data only, full access |
| Client with an invoice link | None. Holding the 22-character random address is the permission | That invoice only: view, PDF, "I've paid" |
| Daily job | `CRON_SECRET`, compared in constant time | One endpoint, which takes no input |

Walkthrough, *"Claude, cancel invoice 12"*:

1. The token is hashed and looked up. Expired, revoked, or issued for another server: `401`. **That was authentication.**
2. The connection is read-only and `cancel_invoice` isn't: refused.
3. Invoice 12 is searched for *among this user's invoices*. Not there: "not found". **Steps 2 and 3 were authorisation.**
4. The invoice is already paid: refused by the business rules.
5. It is cancelled, and the activity log says `claude` did it.

## 3. Least privilege

### Database roles

| Role | Needs | Has today | After R8 |
| --- | --- | --- | --- |
| Running app | Read and write rows | **Everything**: Neon's owner role | Rows only. No `CREATE`, `ALTER`, `DROP`, `TRUNCATE`; the security log can be added to but not changed |
| Start-up migration | Change the schema | Shares the app's role | The owner role, used for seconds at start-up |

[`least-privilege.sql`](least-privilege.sql) creates the role. [`tests/test_least_privilege.py`](../../tests/test_least_privilege.py) runs that exact file on a real PostgreSQL 17 and checks what the role can do and eight things it can't. **It has not been applied to the live database.** One limit: the owner's connection string is still in the server's environment for migrations, so R8 contains a SQL-level flaw, not someone who controls the server itself.

### Tokens and keys

| Credential | Can do | Lifetime | Verdict |
| --- | --- | --- | --- |
| OAuth access token | One user, one server, read or full | 1 hour | Good |
| OAuth refresh token | Get a new access token, same access | 30 days, replaced on each use; reuse cancels the grant | Good |
| Secret link | One user, full access | Until revoked | Too broad; kept for older clients |
| Session cookie | One user, full access | 14 days, or until "Sign out everywhere" | Good after R7 |
| GitHub sign-in | `read:user`, `user:email` | Used once, not stored | Good |
| Brevo key | Brevo's keys cover the whole Brevo account | Until rotated | Can't be narrowed on our side |
| `CRON_SECRET` | Run the daily job | Until rotated | Good |

## 4. Encryption

**In transit.** Render serves HTTPS; the app adds HSTS for a year. Calls to Brevo and GitHub use HTTPS with certificate checks. The database connection was only *encouraged* to use TLS: the driver's default quietly falls back to plain text. R6 makes production refuse that. Still open: `verify-full`, which also checks the server's name, because it needs a root certificate set up on the host.

**At rest.** Neon and Render state that they encrypt their disks. That is their documentation, not something tested here. Hisaab doesn't encrypt fields itself, so whoever can query the database can read names, GSTINs and amounts. Field-level encryption wouldn't help much: the key would sit on the same server. Passwords use bcrypt; tokens, links and codes are stored as SHA-256 hashes, which is right for long random values.

## 5. Secrets handling

| Check | Result |
| --- | --- |
| Secrets in the repository | None found in the code or config. The demo password is public on purpose |
| Missing `SECRET_KEY` in production | The app refuses to start |
| Secrets in logs | **Failed.** The full URL was logged, including sign-in tokens and OAuth codes in the query string, and invoice links. Fixed in R3 |
| Secrets in error messages | SQL parameters are hidden |
| Rotation | Steps for each secret are in [OPERATIONS.md](../OPERATIONS.md#if-a-secret-leaks) |
| OAuth client secrets | Stored as sent, because the MCP library compares them in plain text. Claude registers as a public client without one |

## Remediation list

Ordered by what an attacker gains against how easy it is.

| # | Priority | Weakness found | Fix | Proof | Status |
| --- | --- | --- | --- | --- | --- |
| R1 | **High** | Claude could replace the UPI ID, so hidden text in an email could redirect every payment | Through MCP the UPI ID can only be set when empty. Changing it needs a signed-in person. Refusals are logged | `test_mcp_cannot_replace_a_upi_id`, `test_a_mixed_change_with_a_new_upi_id_changes_nothing` | Fixed |
| R2 | **High** | Every Claude connection had full access | "Read only" button on the consent page, enforced when a tool runs, kept on refresh | `test_read_only_connection_reads_but_cannot_write`, `test_refreshing_does_not_widen_a_read_only_connection` | Fixed |
| R3 | **High** | Sign-in tokens, OAuth codes and invoice links were written to the logs | Query strings and secret paths are hidden in both logs | `test_secrets_never_reach_the_access_log` | Fixed |
| R4 | **Medium** | Limits for OAuth and public pages were defined and documented but never applied; the MCP limit counted everyone behind Render's proxy as one address | Limits applied; all of them use the real client address | `test_client_registration_is_rate_limited`, `test_public_pages_are_rate_limited`, `test_mcp_limit_is_per_client_behind_the_proxy` | Fixed |
| R5 | **Medium** | Any account could send unlimited reminder emails to any address | 25 a day per account; none from the demo account | `test_reminder_emails_are_capped_per_user`, `test_the_shared_demo_account_cannot_send_email` | Fixed |
| R6 | **Medium** | The database connection could silently drop to plain text | Production requires TLS | `test_database_tls_is_required` | Fixed |
| R7 | **Medium** | Logging out didn't cancel a copied cookie | "Sign out everywhere" in Settings | `test_sign_out_everywhere_ends_other_sessions` | Fixed |
| R8 | **Medium** | The app runs as the database owner | Separate role plus `MIGRATION_DATABASE_URL` | `tests/test_least_privilege.py` | Code ready; **needs the steps below** |
| R9 | Low | Secret links don't expire and have full access | Optional expiry and read-only links | | Open |
| R10 | Low | Unused OAuth registrations pile up | Delete those never used after 30 days | | Open |
| R11 | Low | The log doesn't say which connected app made a change | Store the connection on each activity row | | Open |
| R12 | Low | The database's certificate name isn't checked | `sslmode=verify-full` with a root certificate | | Open |

### Finishing R8 on the live database

1. Make a Neon branch as a backup.
2. In Neon's SQL editor, run [`least-privilege.sql`](least-privilege.sql) with a new long password in place of `REPLACE_ME`.
3. In Render, copy the current `DATABASE_URL` into a new variable, `MIGRATION_DATABASE_URL`.
4. Change `DATABASE_URL` to the same address with user `hisaab_app` and the new password.
5. After the redeploy, check that `/readyz` says `"migrated": true`.

To undo it, put the old `DATABASE_URL` back.
