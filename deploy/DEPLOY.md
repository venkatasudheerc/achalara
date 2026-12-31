# Running Achalara on one server

Everything runs on a single Ubuntu server as three containers: the database, the backend, and
the web front (the built app plus HTTPS). The app and its API share one address, so there is
one certificate and no cross-site cookie to configure.

```
browser ──https──> web (Caddy) ──/api, /health──> backend (FastAPI + daily jobs) ──> db (Postgres)
                       └── everything else: the built app
```

Files here:

| File | What it is |
|---|---|
| `docker-compose.yml` | The three containers |
| `web.Dockerfile`, `Caddyfile` | Builds the app and serves it over HTTPS |
| `.env.example` | The settings the server needs; copy to `.env` there |
| `setup-server.sh` | One-time preparation of a fresh server |
| `backup.sh`, `restore.sh` | Nightly database backup, and putting one back |

## Rules that must hold

- **Two app containers, two job sets.** `backend` runs the website and the client-data jobs
  (brokerage sync, capture, alerts). `md-worker` runs only the market-data jobs (index membership;
  later prices and fundamentals) and never runs migrations. Run one of each.

- **Run one backend, never two.** The daily jobs run inside it; a second copy runs each twice.
- **Only one place may run the daily jobs against the brokerage.** Once the server is live, set
  `SCHEDULER_ENABLED=false` in the `.env` of any development machine that holds the same
  brokerage keys. Two schedulers would spend the brokerage's daily limits twice.
- **`deploy/.env` holds the secrets.** It exists only on the server, readable by its owner
  (`chmod 600`), and is never committed.
- **The database is not reachable from outside.** It is offered on the server's own address
  only (`127.0.0.1:5432`), which is what an SSH tunnel connects to. Never drop the
  `127.0.0.1:` from that line and never open 5432 in the Lightsail firewall.

## First deployment

### 1. Create the server (AWS console)

1. Lightsail → Create instance → Linux, **Ubuntu 24.04 LTS**, in a US region.
2. Size: **2 GB memory** (the $12 plan).
3. After it starts: Networking → **attach a static IP**. Note the address.
4. Networking → firewall: keep **SSH (22)**, add **HTTP (80)** and **HTTPS (443)**. Restrict SSH
   to your own IP address if it is stable.
5. Snapshots → turn on **automatic snapshots**.

### 2. Point the name at it (Cloudflare)

DNS → Records, both with the proxy **off** (grey cloud, "DNS only"), so the server can obtain
its own certificate:

| Type | Name | Content |
|---|---|---|
| A | `@` | the static IP |
| A | `www` | the static IP |

### 3. Prepare the server

Connect with SSH (the Lightsail console has a browser terminal), then:

```sh
sudo mkdir -p /srv && sudo chown "$USER" /srv
git clone https://github.com/<owner>/achalara.git /srv/achalara
sudo sh /srv/achalara/deploy/setup-server.sh
sudo usermod -aG docker "$USER" && newgrp docker
```

### 4. Settings

```sh
cd /srv/achalara/deploy
cp .env.example .env && chmod 600 .env
nano .env
```

Fill in `DOMAIN`, a long random `POSTGRES_PASSWORD` (`openssl rand -hex 32`; letters and digits only, since it becomes part of an address), and the
market-data and brokerage keys. Use keys issued for production, not ones that have been in a
development file.

### 5. Start

```sh
docker compose up -d --build      # the first build takes several minutes
docker compose ps                  # db and backend should say "healthy"
curl -s https://<your domain>/health
```

The certificate is issued on the first request; allow a minute.

### 6. Data and the first login

Either start empty, or bring an existing database across.

**Start empty:** create the first advisor login.

```sh
docker compose exec backend python -m app.cli create-admin --email you@example.com --name "Your Name"
```

**Bring a database across:** on the machine that has it,

```sh
pg_dump -Fc -U <user> <database> > achalara.dump
scp achalara.dump <server>:/srv/achalara-backups/
```

then on the server,

```sh
cd /srv/achalara/deploy && ./restore.sh /srv/achalara-backups/achalara.dump
```

Logins come across with the data. Delete the dump from both machines afterwards.

### 7. After it is live

- Set `SCHEDULER_ENABLED=false` on the development machine (see the rules above).
- Add a free uptime monitor on `https://<your domain>/health` that emails you.

## Alerts on your phone (optional)

The app can message you on Telegram when something starts needing a look (a brokerage link
stops sharing data, a daily job fails, a backup is missed) and again when it clears. The
messages never name a client or an account.

1. In Telegram, open a chat with **@BotFather**, send `/newbot`, and follow the two questions.
   It replies with a **token**. Treat it as a password.
2. Open a chat with your new bot and send it any message, so it is allowed to write to you.
3. Find your chat id: open `https://api.telegram.org/bot<token>/getUpdates` in a browser and
   read the number at `"chat":{"id": ...}`.
4. On the server, add both to `deploy/.env`:

   ```
   TELEGRAM_BOT_TOKEN=<token>
   TELEGRAM_CHAT_ID=<chat id>
   ```

   then `docker compose up -d` in `deploy/`.
5. In the app, open **System status** and press **Send a test**.

The app looks every ten minutes, and at once when the brokerage source reports a link breaking
or mending. It cannot tell you that the server itself is down; use an outside uptime monitor
for that.

## Emailing a client their link (optional)

With a mail service set up, the "Client login" section on a client's page gains **Email it**
beside **Copy**: the invite or reset link is sent to the client's sign-in address. Without one
nothing changes and links are passed on by hand. The message carries the link and nothing
about the client's accounts.

1. Create an account at **resend.com** and add a domain. A subdomain kept for this, such as
   `mail.<your domain>`, leaves the main name free for ordinary mailboxes later.
2. Resend lists the DNS records it needs (for SPF and DKIM). Add each one at Cloudflare exactly
   as shown, with the proxy **off** ("DNS only"), then press **Verify** in Resend.
3. Add a DMARC record at Cloudflare if there is none: type `TXT`, name `_dmarc`, content
   `v=DMARC1; p=none;`. Tighten it to `p=quarantine` once mail is arriving as it should.
4. In Resend, create an **API key** with sending access only. Treat it as a password.
5. On the server, add to `deploy/.env`:

   ```
   RESEND_API_KEY=<the key>
   MAIL_FROM=Achalara <no-reply@mail.<your domain>>
   ```

   then `docker compose up -d` in `deploy/`.
6. Test with a login of your own: on a client's page create a link, press **Email it**, and
   confirm the address. Check it arrives, is not in spam, and that the link opens.

A link is a way in: the app shows the address and asks before sending, and sends only to the
login's own sign-in email. If a send fails the page says so and the link can still be copied;
the reason is under **System status → Recent warnings**.

## Linking with Plaid (clients add their own accounts)

One Plaid developer account serves every client; each client signs in to their own
institutions in Plaid's window, and each login uses one of the plan's places (the trial:
10 in all, never freed). In `deploy/.env`:

- `PLAID_CLIENT_ID`, `PLAID_SECRET` from Plaid's dashboard, and `PLAID_ENV` (`sandbox` or
  `production`).
- `PLAID_TOKEN_KEY`: encrypts each login's access key in the database. Make one with
  `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
  and keep a copy with the backups: without it the stored logins cannot be used and every
  client must link again.
- `PLAID_MAX_LOGINS`: the plan's limit (10 on the trial).

`docker-compose.yml` builds the return address for banks that sign in by redirect,
`https://<DOMAIN>/home/plaid-return`; add it under Allowed redirect URIs in Plaid's
dashboard. With the keys empty, "Link with Plaid" says linking is not set up.

## The fresh start (2026-11-14, once)

The deploy that brings Plaid also starts Achalara afresh. When the backend starts, the
migration `d1e5c3a8b2f6` removes every client, client login, account and everything recorded
for them (transactions, cash, the daily record, holdings, groups, sharing, feed links); advisor
logins, strategies, prices, recorded splits, market data and invitation requests stay. Nothing
asks first, and there is no undo but a backup, so **take one just before that deploy**
(`deploy/backup.sh`) and keep it.

Afterwards: add each client again (and invite their login), link their accounts through Plaid
("+ Add an account"), and upload each account's history from the custodian's files ("Update
from a file"). The `SNAPTRADE_*` settings can be deleted from `deploy/.env`, and the webhook
removed from SnapTrade's dashboard.

## Google Sheets retired

Google Sheets is no longer a source: the Imports page, the daily sheet sync (it ran at 16:00
UTC and was listed on System status as "Sheet sync") and the admin routes behind them are gone.
When the backend starts, the migration `a3f8c1e6d2b9` drops the `sheet_sync_configs` table;
trades keep the column saying which sheet row they came from. `GOOGLE_SHEETS_*` settings, if any
are in `deploy/.env`, are no longer read and can be deleted.

## Routine

**Times.** The server's clock is US Eastern. Security updates install themselves, and when one
needs a restart the server restarts at 2:30am Eastern; the site is back within about a minute.
The app's own daily jobs keep their UTC times (price history at 23:30 UTC on weekdays), except the Plaid refresh, which runs at 6:30 AM
Eastern Tuesday to Saturday and records the day before. A server down at that time makes the
run up when it starts, if it is back by 9:30 AM Eastern (after that the balances are no longer
where the day before ended, and that day's record for Plaid accounts is missed; the next run
brings their transactions up to date). A second Plaid run at 7:30 PM Eastern, Monday to Saturday,
brings new transactions and balances in and records no day. The other daily jobs are made up the same way for most of
a day. System status keeps each job's last run across restarts. Ticker changes
market data has seen are copied at 6:15 AM Eastern every day; one it has not seen is confirmed on
System status ("Ticker changes to confirm") or entered with
`docker compose exec backend python -m app.cli add-ticker-change --from OLD --to NEW --date YYYY-MM-DD`.
The sector of each symbol held is copied from market data at 6:20 AM Eastern every day (the Analysis
tab's "What the stocks are in" reads that copy); a failed run leaves the copy as it was.
To run the Plaid refresh by hand: `docker compose exec backend python -m app.cli plaid-refresh`.

**Market data (the `md` worker)**

`md-worker` runs the market-data jobs, all US Eastern and listed on System status as "Market
data: …": identifiers at 5:00 (Webull ids, SEC companies, FIGIs), held securities at 6:45, index
membership at 7:00 Tuesday to Saturday, daily closes at 8:30 PM on weekdays (the day's prices as
traded; a day missed is lost, so the worker catches up once after a restart), adjusted history at
9:00 PM, US index levels at 9:15 PM and 6:15 AM, Indian index levels on weekdays at 6:00 PM India time
(7:30 AM Eastern in winter, 8:30 AM in summer), the history limit at 9:45 PM (off unless
`MD_HISTORY_YEARS` is set), the return tables at 9:50 PM and 6:30 AM, the macro series from FRED at 7:00 PM on weekdays, and sectors and industries
at 10:30 PM. Set
`SEC_CONTACT_EMAIL` in `deploy/.env` (the SEC requires a contact in each request; without it SEC
lookups are skipped). `OPENFIGI_API_KEY` is optional. `FRED_API_KEY` (free, from fred.stlouisfed.org) lets the macro series job (7:00 PM on weekdays) run; without it the job is skipped. The backend applies market data's migrations
at start too (`alembic -n md upgrade head`, a history of their own). `MD_DATABASE_URL` is only for
giving market data a database of its own; left empty, it shares the app's.

**The read-only login for research (once per server).** The Research page reads market data
through a login that may read the `md` schema and nothing else: `MD_READER_USER` in
`deploy/.env` (`md_reader` unless you change it), beside the owner login `POSTGRES_USER`. Until it
exists, research still runs in read-only sessions, but as the owner login. Its name and password
go in `deploy/.env`; `docker-compose.yml` builds the address (`MD_READ_DATABASE_URL`) from them.
Use letters and digits only, since the password sits inside that address:

```sh
cd /srv/achalara/deploy
echo "MD_READER_PASSWORD=$(openssl rand -hex 24)" | sudo tee -a .env > /dev/null
sudo sh create-md-reader.sh
sudo docker compose up -d backend
```

**The portfolio engine's login (once per server, when the engine is first used).** The engine
(`saa/`) runs as a login of its own that owns the `saa` schema and can read nothing in `public` or
`perf`: `SAA_ENGINE_USER` (`saa_engine` unless you change it) and `SAA_ENGINE_PASSWORD` in
`deploy/.env`. `docker-compose.yml` builds its address and hands the engine's container that
address alone, never the rest of `.env`. The container is never started by `up`; each run starts
it and it exits:

```sh
cd /srv/achalara/deploy
echo "SAA_ENGINE_PASSWORD=$(openssl rand -hex 24)" | sudo tee -a .env > /dev/null
sudo sh create-saa-login.sh
sudo docker compose run --rm saa migrate
sudo docker compose run --rm saa status      # fails if the login can read client data
```

The engine's macro reading calls Claude with its own key, `SAA_ANTHROPIC_API_KEY` in `deploy/.env`,
which `docker-compose.yml` hands the engine's container alone. Nothing calls it yet, so it can stay
empty.

**Turning the engine on, the first time, in this order.** The engine reads what market data has
loaded, so the loads come first. Commands that start with `docker compose exec backend` run inside
the running backend.

1. Take a backup (`sudo sh backup.sh`).
2. In `deploy/.env`: `FRED_API_KEY` (free, from fred.stlouisfed.org) and `SAA_ENGINE_PASSWORD` (above).
3. Update to the latest code (below), including `docker compose build saa`.
4. The funds the engine and the Asset classes tab read: `docker compose exec backend python -m app.cli
   md-track-fund --file app/md/tracked_funds.txt` shows what it would track; run it again with
   `--apply`.
5. Their history: `md-adjusted-history`, then `md-backfill` (the older closes from Yahoo, checked
   against Webull's and the fund companies' figures). Read which funds joined: a fund that did not
   join keeps only Webull's five years, and "Since 2010" on the Asset classes tab then starts later.
6. The macro series: `md-macro-series` and `md-shiller`. The first FRED load is about 1.5 million
   rows (about 170 MB with its index): check `df -h /` first.
7. The engine's login and tables: `create-saa-login.sh`, `run --rm saa migrate`, `run --rm saa status`
   (above).
8. The page: `run --rm saa publish-macro --since 2016-01-01`, open Macro view, then add the evening
   line below.

To go back, redeploy the earlier commit and leave the tables in place: the old code works with them.

**Macro view (Research → Macro view) is the engine's.** Each weekday evening, after market data
loads the macro series (7:00 PM Eastern), the engine scores them and publishes the result; Achalara
only displays it. Once the engine's login is set up, add its line beside the backup's (the server's
clock is US Eastern, so it runs at 7:45 PM Eastern, Monday to Friday, 45 minutes after the load, at
the same hour all year; after midnight the engine would file a day's scores under the next day), and
fill in past months once:

```sh
echo "45 19 * * 1-5 root cd /srv/achalara/deploy && docker compose run --rm saa publish-macro >> /srv/achalara-backups/saa-publish.log 2>&1" | sudo tee /etc/cron.d/achalara-saa > /dev/null
sudo docker compose run --rm saa publish-macro --since 2016-01-01
```

Until the engine has published, the page says so and the rest of Research is unchanged.

**After a new version of the engine's macro rules** (a decision in `smriti/decisions/`), migrate the
engine and score the past again under it, once; the older version's scores stay on file, and the
page shows the new version, with its number, from the moment its first day is published:

```sh
sudo docker compose build saa
sudo docker compose run --rm saa migrate
sudo docker compose run --rm saa publish-macro --since 2016-01-01
```

After a restore, run `create-saa-login.sh` again: `restore.sh` restores without owners, which
hands the engine's tables to the owner login, and the script gives them back. The backend never
runs the engine's migrations, and Achalara works whether or not the engine is set up.

To change the password, edit `MD_READER_PASSWORD`, run the script again (it only resets the
password) and restart the backend.
Its state is on the **Market data** page in the advisor workspace (`/app/market-data`). To run it by
hand, for example right after the first deploy:

```sh
docker compose exec backend python -m app.cli md-index-membership
docker compose exec backend python -m app.cli md-identifiers
docker compose exec backend python -m app.cli md-classification
docker compose exec backend python -m app.cli md-daily-closes
docker compose exec backend python -m app.cli md-adjusted-history   # first time ~7 min, ~330 requests
docker compose exec backend python -m app.cli md-index-levels       # first time loads from 1927
docker compose exec backend python -m app.cli md-refresh-returns    # after the two above, ~30 s
docker compose exec backend python -m app.cli md-track-fund    # list; --symbol XYZ --group gold to add
docker compose logs --tail 50 md-worker
```

**Update to the latest code**

```sh
cd /srv/achalara && git pull
cd deploy && docker compose up -d --build
docker compose build saa
```

`up` never builds the engine's container (it has a profile of its own, `saa`, and starts only for a
run), and `run` builds it only when no image exists. Without `build saa` every later
`run --rm saa …` runs the **old** migrations and the **old** rules, with no error.

Database changes are applied by the backend as it starts. The site is unavailable for under a
minute while the containers restart.

**Look at what is happening**

Sign in as an advisor and open **System status**: it shows whether the daily jobs ran, each
brokerage account's state, the last backup and recent warnings. For the full log, on the server:

```sh
docker compose ps
docker compose logs --tail 100 backend
tail -3 /srv/achalara-backups/backup.log
df -h /        # disk space
```

**Look inside the database from your own machine** (pgAdmin, or any other tool that can
tunnel over SSH). Register a server with:

| Where | Field | Value |
|---|---|---|
| Connection | Host | `127.0.0.1` (the tool connects from the server's end of the tunnel) |
| Connection | Port | `5432` |
| Connection | Database, user, password | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` from `deploy/.env` |
| SSH tunnel | Host, port | the server's address, `22` |
| SSH tunnel | User, key | `ubuntu`, your Lightsail key file |

That login can change anything. For browsing, make a user that can only read, once, from
`docker compose exec db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"'`:

```sql
CREATE ROLE viewer LOGIN PASSWORD '<a long random password>';
GRANT pg_read_all_data TO viewer;
```

and connect as `viewer`.

**Backups** run nightly at 3:15am Eastern into `/srv/achalara-backups`, keeping 14 days. The
server's automatic snapshots carry those files off the disk. Every few months, prove one
restores: copy a dump to another machine and load it into a scratch database.

**Restore**

```sh
cd /srv/achalara/deploy && ./restore.sh /srv/achalara-backups/achalara-<date>.dump
```

This replaces the whole database and asks you to confirm first. The backend and the market-data
worker are stopped meanwhile and started again however it ends, even if it is interrupted (the
connection drops, Ctrl-C). If `pg_restore` reports errors, the script says which of two cases it is:

- **Only grants to a login this server does not have yet** (`role "md_reader" does not exist`, the
  usual one on a new server): it says the data has restored. Create the logins
  (`create-md-reader.sh`, `create-saa-login.sh`) and run the restore again to bring the grants back.
- **Any other error** (a dump cut off part way, a table that would not load): it says the restore
  failed and lists what `pg_restore` said. The database may be incomplete: restore another backup.

## If something is wrong

| What you see | Likely cause | What to do |
|---|---|---|
| Site does not load at all | Server stopped, or the name no longer points at it | Lightsail console: is the instance running? Cloudflare: do the A records still hold the static IP? |
| Browser warns about the certificate | The name was not pointing here when the server started, or the proxy is on | Fix the DNS record (proxy off), then `docker compose restart web` |
| Page loads but sign-in fails for everyone | Backend or database is down | `docker compose ps`, then `docker compose logs --tail 100 backend` |
| A day's figures are missing | The server was down at the daily capture | It catches up when the backend starts; restart it the same day |
| Disk is full | Old images from many rebuilds | `docker image prune -af` |

**The server is lost entirely:** create a new instance from the latest snapshot in the
Lightsail console and attach the same static IP to it. Nothing else changes.
