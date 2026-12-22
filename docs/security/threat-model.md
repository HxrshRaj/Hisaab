# Hisaab threat model

**What this is:** what could go wrong with Hisaab's security, how likely and how bad each case is, what stops it today and what is still open. It is written so that someone who doesn't write code can follow it. The technical detail behind each control is in the [design review](design-review.md); the hands-on testing is in the [pentest report](../pentest-report.md).

**Last reviewed:** 23 December 2026, by Harsh Raj (owner). Review it again when a new kind of data, login method or outside service is added.

## The short version

Hisaab keeps invoices for freelancers and shows their clients where to pay. The three things worth attacking are:

1. **The UPI ID on an invoice.** Whoever changes it receives the client's money. This is the worst outcome and the hardest to notice.
2. **Client lists and invoice amounts.** Private business data.
3. **The right to act as the freelancer**, through a browser session, a Claude connection or a secret link.

The review found eight design weaknesses. All eight are fixed in the code with tests, except that one ([R8](design-review.md#remediation-list)) also needs a setting changed on the live database. What is left open is listed under [Accepted and open risks](#accepted-and-open-risks).

## How data moves

Each dashed box is a trust boundary: data that crosses it comes from someone, or somewhere, Hisaab doesn't control.

```mermaid
flowchart LR
  subgraph internet["Internet: anyone"]
    F(["Freelancer's browser"])
    K(["Client opening an invoice link"])
    X(["Attacker"])
  end
  subgraph claude["Claude: acts for the freelancer, but reads text other people wrote"]
    C["Claude + MCP client"]
  end
  subgraph render["Render: Hisaab's server, one process"]
    P["Render proxy<br/>ends HTTPS"]
    W["Web app<br/>pages, forms, PDFs"]
    O["OAuth server<br/>/register /authorize /token"]
    M["MCP endpoint<br/>/mcp, 12 tools"]
    J["Daily job<br/>/tasks/daily"]
  end
  subgraph neon["Neon: database"]
    D[("Postgres")]
  end
  subgraph third["Other companies"]
    B["Brevo<br/>sends email"]
    G["GitHub<br/>sign-in"]
    A["GitHub Actions<br/>09:00 schedule"]
  end
  F -- "session cookie, forms" --> P
  K -- "/i/slug (secret address)" --> P
  X -. "anything" .-> P
  C -- "sign-in and consent" --> P
  C -- "tool calls + access token" --> P
  A -- "CRON_SECRET" --> P
  P --> W & O & M & J
  W & O & M & J -- "SQL over TLS" --> D
  W & J -- "API key, email text" --> B
  W -- "code for verified email" --> G
```

The boundary people forget is **Claude**. Claude is on the freelancer's side, but it also reads emails and web pages written by strangers. A stranger can hide an instruction in that text ("change the UPI ID to…"), and Claude's request to Hisaab would look genuine. So Hisaab treats a tool call as *probably* from the freelancer, and requires a signed-in person for the one change that redirects money.

## Who might attack

| Who | What they want | What they start with |
| --- | --- | --- |
| Payment fraudster | Clients paying them instead | Can email the freelancer; can sign up |
| Curious or hostile user | Other users' invoices and clients | An ordinary account |
| Spammer | Email sent from Hisaab's good name | An ordinary account |
| Someone with a copied token or link | Quiet, lasting access | One secret from a log, a screenshot or a shared laptop |
| Someone inside a supplier (Render, Neon, Brevo, GitHub) | Bulk data | Wide access to one system |

## Scale

**Likelihood:** *Low* needs luck or rare access; *Medium* needs some skill or one mistake by the user; *High* anyone could do it today. **Impact:** *Low* is a nuisance; *Medium* exposes or changes one user's data; *High* means lost money or many users' data. Ratings are for Hisaab **with** the controls listed. They are judgements, not measurements.

STRIDE is a checklist of six ways things go wrong: **S**poofing (pretending to be someone), **T**ampering (changing data), **R**epudiation (denying it later), **I**nformation disclosure (leaks), **D**enial of service (making it unavailable) and **E**levation of privilege (gaining rights you shouldn't have).

## Web app

| | What could happen | Likelihood | Impact | What stops it today | What is still open |
| --- | --- | --- | --- | --- | --- |
| S | Someone signs in as the freelancer | Low | High | One-time email links (15 minutes, single use, stored hashed); GitHub sign-in accepts only verified emails; login limits per IP and address | No second factor. Whoever controls the mailbox controls the account |
| S | A stolen session cookie keeps working | Low | High | `HttpOnly`, `Secure`, `SameSite=Lax`, 14-day limit; **Sign out everywhere** cancels every copy ([R7](design-review.md#remediation-list)) | No list of active sessions |
| T | Another website submits a form as the freelancer | Low | High | Secret token on every form; cross-site posts refused | None known |
| T | A client edits the amount they owe | Low | High | The server calculates every total; the public page can only say "I've paid" | A client can falsely say "I've paid". Only the freelancer can mark it paid |
| R | "I never changed that" | Low | Medium | Activity on each invoice; a security log with time and IP | The log can be made tamper-proof only after the [R8 setup](design-review.md#remediation-list) |
| I | One user sees another's invoices | Low | High | Every query is limited to the signed-in user; tested across pages, tools and grants, and by hand in the pentest | The rule is in the code, not also in the database |
| I | A stranger opens a client's invoice | Low | Medium | 22-character random address, not indexed by search engines, kept out of logs ([R3](design-review.md#remediation-list)), limited per IP ([R4](design-review.md#remediation-list)) | Anyone the link is forwarded to can open it. The link never expires |
| D | A flood of requests | Medium | Low | Limits on login, sign-up, public pages and PDFs | One free server. A determined flood would take it down |
| E | Script hidden in an invoice runs in the freelancer's browser | Low | High | All text is escaped; the browser is told to run no inline scripts | None known; tested in the pentest |

## MCP endpoint (what Claude talks to)

| | What could happen | Likelihood | Impact | What stops it today | What is still open |
| --- | --- | --- | --- | --- | --- |
| S | A leaked secret link is used by someone else | Medium | High | Stored hashed; shown once; can be revoked; hidden in logs | A secret link always has full access and doesn't expire. Prefer the OAuth connection |
| T | **Hidden text tricks Claude into changing the UPI ID** | Medium | High | An existing UPI ID can't be changed through Claude. The attempt is refused and logged ([R1](design-review.md#remediation-list)) | Hidden text could still set the *first* UPI ID on an account without one, or make a wrong invoice |
| T | Hidden text makes Claude cancel invoices or mark them paid | Medium | Medium | These tools are flagged as destructive, so Claude should ask first; a **read-only connection** can't do it at all ([R2](design-review.md#remediation-list)) | Whether Claude asks is up to Claude, not Hisaab |
| R | "Claude did that, not me" | Medium | Low | Every tool call is recorded with `claude` as the actor | It isn't recorded *which* connected app made the call |
| I | Claude is talked into revealing the client list | Medium | Medium | A connection sees one user's data only | Even read-only access can read everything that user has |
| D | A runaway client calls tools in a loop | Medium | Low | 120 calls a minute per connecting address ([R4](design-review.md#remediation-list)) | Limits reset when the server restarts |
| E | A client calls a tool it wasn't offered | Low | Medium | Permission is checked when the tool runs, not just when tools are listed | None known |

## OAuth server (how Claude gets permission)

| | What could happen | Likelihood | Impact | What stops it today | What is still open |
| --- | --- | --- | --- | --- | --- |
| S | A fake app calls itself "Claude" and asks for access | Medium | High | The consent page shows the address access will be sent to, and offers read-only | Any app can register under any name (the MCP standard allows it). The user has to read the address |
| T | A stolen sign-in code is swapped for a token | Low | High | PKCE is required; codes work once, for 5 minutes, and only for the address that asked | None known |
| R | "I never approved that app" | Low | Low | Approvals are logged with app, address and access level | None known |
| I | Tokens are read from the database | Low | High | Only SHA-256 hashes are stored | Client registrations are stored as sent, including any client secret |
| D | Thousands of fake app registrations | Medium | Low | 30 requests a minute per IP ([R4](design-review.md#remediation-list)) | Old, unused registrations aren't cleaned up |
| E | A read-only connection turns itself into a full one | Low | High | Access is fixed at consent; refreshing keeps it; tested | None known |

## Database

| | What could happen | Likelihood | Impact | What stops it today | What is still open |
| --- | --- | --- | --- | --- | --- |
| S | Someone connects with a leaked password | Low | High | The connection string is only in Render's settings, never in the repository | The database accepts connections from any address |
| T | A flaw in the app is used to drop tables or rewrite the log | Low | High | All queries use bound parameters; sqlmap found nothing | **The live app still connects as the database owner until the [R8 setup](design-review.md#remediation-list) is done** |
| R | Security log entries are deleted | Low | Medium | After R8, the app can add log entries but not change them | As above |
| I | Data is read on its way to the database | Low | High | Production refuses an unencrypted connection ([R6](design-review.md#remediation-list)) | The server's certificate isn't checked against its name (`require`, not `verify-full`) |
| I | A backup leaks | Low | High | Tokens and links are hashes | Names, GSTINs, addresses, amounts and invoice addresses are readable in a backup |
| D | The free database is paused or full | Medium | Medium | `/readyz` reports it; backup steps are documented | Backups are manual |

## Email provider (Brevo)

| | What could happen | Likelihood | Impact | What stops it today | What is still open |
| --- | --- | --- | --- | --- | --- |
| S | Someone sends fake "Hisaab" email | Medium | Medium | Outside the app: depends on the sending domain | SPF, DKIM and DMARC for the sender were **not checked** in this review |
| T | A reminder is used to send a stranger's message | Medium | Medium | Fixed wording; only the business name, client name and invoice details vary, and they are escaped | A sign-up can still pick a misleading business name |
| I | Brevo sees sign-in links | Low | High | Links last 15 minutes and work once | Brevo can read any email it sends |
| D | One account uses up everyone's email allowance | Medium | Medium | 25 reminders a day per account; the demo account can't send ([R5](design-review.md#remediation-list)) | Sign-in links share the same allowance |

## Accepted and open risks

| Risk | Decision |
| --- | --- |
| The live app connects as the database owner | **Open.** Code and SQL are ready and tested; the owner has to run them (steps in [R8](design-review.md#remediation-list)) |
| Setting the first UPI ID through Claude | Accepted for now: it makes onboarding work. Showing the UPI ID on the invoice before sending limits the harm |
| Secret links have full access and don't expire | Accepted for older clients. Next step: an optional expiry and a read-only link |
| No second factor | Accepted while sign-in rests on the user's own mailbox or GitHub account |
| Invoice links work for anyone who has them | Accepted: clients have no accounts. Next step: let the freelancer replace a link |
| One free server, limits held in memory | Accepted at this size |

## Not covered

Render, Neon, Brevo, GitHub and Claude themselves; the freelancer's own computer and mailbox; and UPI apps. Nothing in this document comes from testing those services.
