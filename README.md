# cloudtab

What your cloud actually costs you, month by month, from the invoices your providers already email you.

cloudtab is a small self-hosted dashboard for people who run their own servers. It collects the invoice
emails from Hetzner, AWS, Cloudflare and others, reads the totals and line items (from the email or the
attached PDF), converts everything to one currency, and warns you when a card payment fails, an invoice
doesn't arrive, or a month costs more than usual.

- **Monthly view**: stacked by provider, with estimates for the months whose invoices haven't arrived yet.
- **Invoice detail**: line items, tax, the original PDF and email, and a timeline of everything that happened.
- **Where the money goes**: line items across all providers, optionally grouped with your own rules.
- **Alerts**: payment failed or past due, expected invoice missing, unusual spike, a data source gone quiet.
  Sent through [Apprise](https://github.com/caronc/apprise), so Telegram, ntfy, email, Discord etc. work.
- **Read-only by design**: no provider API keys with write access, and no need to hand it your main mailbox.
- One container, SQLite, ~60 MB RAM. English and Turkish UI.

It is not a FinOps tool: no rightsizing advice, no teams, no tagging. If you want to track subscriptions you
pay by hand, [Wallos](https://github.com/ellite/Wallos) is great at that; cloudtab tracks what was actually billed.

## Quick start

```bash
mkdir cloudtab && cd cloudtab
curl -LO https://raw.githubusercontent.com/atomdeniz/cloudtab/main/docker-compose.yml
curl -L https://raw.githubusercontent.com/atomdeniz/cloudtab/main/.env.example -o .env
# set AUTH_PASSWORD and at least one way in (below)
docker compose up -d
```

Open http://localhost:8080. Drop a few invoice PDFs or `.eml` files on the page to see it working.

## Getting invoices in

Use any combination. Duplicates are recognized, so overlapping sources are fine.

### Upload

Drag PDFs or `.eml` files onto the dashboard. Good for backfilling: in Gmail, open an invoice email,
⋮ → *Download message*.

### IMAP

```env
IMAP_HOST=imap.gmail.com
IMAP_USER=you@gmail.com
IMAP_PASSWORD=app-password
IMAP_FOLDER=Invoices
```

cloudtab opens the folder read-only (it never marks mail as read) and scans the last `IMAP_LOOKBACK_DAYS`.
Prefer a dedicated label filled by a filter, e.g. in Gmail
`from:(hetzner.com OR aws.com OR cloudflare.com OR oracle.com) {invoice billing payment}` → label *Invoices*,
then `IMAP_FOLDER=Invoices`. For Gmail use an [app password](https://myaccount.google.com/apppasswords).

An app password still opens the whole mailbox. If that's more than you want to keep on a server, use forwarding.

### Forwarding (no mailbox credentials on the server)

Forward invoice emails to an address that posts them to cloudtab:

```
POST /api/ingest/email
Authorization: Bearer <INGEST_TOKEN>
Content-Type: message/rfc822

<raw email>
```

With Cloudflare Email Routing this is a free Email Worker, see [`worker/cloudflare-email`](worker/cloudflare-email):

1. `INGEST_TOKEN=$(openssl rand -hex 32)` in `.env`, and make cloudtab reachable over HTTPS
   (only `/api/ingest/email` needs to be public; it is the one path that skips the dashboard login).
2. `cd worker/cloudflare-email && wrangler deploy`, then `wrangler secret put CLOUDTAB_URL` and `CLOUDTAB_TOKEN`.
3. Email Routing → *Routing rules* → e.g. `bills@yourdomain.com` → *Send to a Worker* → `cloudtab-email`.
4. In your mail client, forward invoice mail to that address with a filter. Gmail first sends a confirmation
   code to the new address: it shows up in cloudtab under **Sources → Recent documents**.

Any other inbound-mail service (Mailgun routes, Postmark inbound, a sieve script, …) works the same way.

## Supported providers

| Provider | From email | Line items | Payment problems |
|---|---|---|---|
| Hetzner | invoice email + PDF | yes, per project | card expired, failed debit |
| AWS | billing statement + VAT invoice PDF | total (per service: planned via Cost Explorer) | payment failed, past due |
| Cloudflare | "Your invoice is available" | total | failed payment |
| anything else | generic reader: total, number and date from the email or PDF | no | no |

Invoices read by the generic reader are marked *check* in the list.
New providers are a small Python class in `app/providers/`: a sender-domain match and a `parse()` that returns
invoices and events. Tests use synthetic emails in `tests/conftest.py`. Please never commit real invoices.

## How amounts are counted

- **Period** is the month of usage, not the invoice date: Hetzner's invoice of 19 November covers October.
- **Estimates**: for monthly providers, months with no invoice yet show the average of the last three
  invoices, hatched in the chart and marked *estimated* everywhere.
- **Currency**: each invoice is converted at the ECB rate of its invoice date. The original amount is always kept.
- **Line items** are scaled to include tax, so the breakdown adds up to what you paid.

## Configuration

All settings are environment variables, see [`.env.example`](.env.example). Data (SQLite database, original
emails and PDFs) lives in `/data`; back that directory up.

Grouping line items: copy [`rules.example.yml`](rules.example.yml) to `data/rules.yml`.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
DATA_DIR=./data AUTH_PASSWORD= .venv/bin/uvicorn app.main:create_app --factory --reload
```

The UI is plain HTML/CSS/JS in `app/static`, no build step.

## Roadmap

- Provider APIs for the running month: AWS Cost Explorer (per service), Cloudflare billing history,
  Hetzner Cloud servers × pricing, Oracle usage.
- Free-tier usage meters (R2, Oracle Always Free).
- More providers: DigitalOcean, Vultr, Linode, OVH, Scaleway, Netcup.

## License

MIT
