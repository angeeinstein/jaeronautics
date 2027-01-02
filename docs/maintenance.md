# Maintenance Notes

## Run Locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --require-hashes -r requirements.txt
Copy-Item .env.example .env
flask --app aeronautics_members.app:create_app db-init
flask --app aeronautics_members.app:create_app run --debug
```

## Update Translations

```powershell
.\.venv\Scripts\pybabel.exe extract -F aeronautics_members\babel.cfg -o aeronautics_members\messages.pot aeronautics_members
.\.venv\Scripts\pybabel.exe update -i aeronautics_members\messages.pot -d aeronautics_members\translations -D messages
.\.venv\Scripts\pybabel.exe compile -d aeronautics_members\translations -D messages -f
```

## Database Migrations

The schema is managed with Alembic (via Flask-Migrate). Migration scripts live
in `migrations/versions/`.

`db-init` is safe to run on every deploy and picks the right action
automatically:

- **Fresh database** – runs the migrations to build the whole schema.
- **Legacy database** created before migrations existed – reconciles legacy
  columns, creates any new tables, and stamps it at the baseline revision.
- **Already migrated** – applies any pending migrations.

```powershell
flask --app aeronautics_members.app:create_app db-init
```

`tests/test_migrations_match_models.py` builds the schema both ways — once by
running every migration from the baseline, once from `db.create_all()` — and
fails if they disagree on a table or a column. Every other test gets its schema
from the models, so without that comparison a model change shipped without its
migration would leave the suite green and the next *fresh* install missing a
column. It compares names rather than types, since SQLite reports types loosely
and a type comparison would fail on dialect differences while catching nothing
real.

`migrations/env.py` passes `disable_existing_loggers=False` to `fileConfig`.
The default is `True`, which switches off every logger that already exists — and
`db-init` runs the migrations in-process on every install and update, so
anything the application logged afterwards in that process would go nowhere.

To change the schema, edit the models in `db_models.py`, then autogenerate and
review a migration:

```powershell
$env:FLASK_APP = "aeronautics_members.app:create_app"
flask db migrate -m "describe the change"   # writes migrations/versions/<id>_*.py
# review the generated script, then apply it
flask db upgrade
```

On existing servers, apply new migrations during an update with
`flask db upgrade` (or simply re-run `db-init`, which upgrades to head).

## Log Retention

Audit logs and notification delivery records grow over time. A monthly
`cleanup-logs` timer (installed by `install.sh`) prunes only old rows. Retention
is generous by design and configurable via environment variables (0 = keep
forever):

- `AUDIT_LOG_RETENTION_DAYS` (default `0`) — audit logs are kept forever unless
  you set a positive number of days.
- `NOTIFICATION_RETENTION_DAYS` (default `365`) — notification delivery records
  older than a year are pruned.

Run it manually at any time (flags override the environment defaults):

```bash
flask --app aeronautics_members.app:create_app cleanup-logs
flask --app aeronautics_members.app:create_app cleanup-logs --audit-days 1095 --notification-days 365
```

## Run the Tests

The test suite runs against an ephemeral SQLite database (no MySQL, Redis, or
Stripe credentials required). Install the dev dependencies and run pytest:

```powershell
pip install --require-hashes -r requirements-dev.txt
python -m pytest -n auto
```

`-n auto` runs the tests on every core (pytest-xdist): about 3 minutes instead
of 11 on four cores. Every test builds its own app and database, so they do
not get in each other's way. While working on something, run the test files
that cover it (`python -m pytest tests/test_teams_flow.py`); before the last
commit of a piece of work, the whole suite. CI runs the whole suite, in
parallel, on every push.

The tests run on SQLite. `TEST_DATABASE_URL` runs them on MariaDB instead
(an empty database; with `-n`, `{worker}` in the address becomes each
worker's name, one database each). Two requests at the same moment only show
there: `tests/test_races_mariadb.py` fires the last administrator, a full
team, the last lead and two transfers against what is open, and is skipped on
SQLite. The portal connects to MariaDB with READ COMMITTED (`app.py`):
under MariaDB's own REPEATABLE READ a check made after waiting for a lock
read the state from before the other request -- each of those races went
wrong in the first round. (A MariaDB of one's own, not the one the installer
sets up, must not log in `binlog_format=STATEMENT`: it refuses writes under
READ COMMITTED. MariaDB's default, MIXED, is fine.) A handful of other tests are written for SQLite
(`PRAGMA`, microseconds in times) and fail on MariaDB whatever the setting.

```sh
TEST_DATABASE_URL='mysql+pymysql://user:password@localhost/test_{worker}' \
    python -m pytest -q -n 4 tests/test_races_mariadb.py
```

CI runs them in its MariaDB job (`migrations-mariadb`).

The tests of the old forum's one-off import (moving the board, the people,
BBCode, the MyBB converter) are skipped by default; the import is done.
`python -m pytest -m forum_import` runs them if it is ever needed again.

- `tests/test_membership_cycle.py` covers the proration / calendar-year billing
  math and date helpers with no database.
- `tests/test_webhook.py` drives the Stripe webhook end to end (signature
  verification and side-effecting helpers are stubbed) and verifies webhook
  idempotency.

Tests point the app at SQLite via the `DATABASE_URL` environment variable, which
`create_app` honors as an override for the default MySQL connection string.

## Updating and Rolling Back

Settings → Updates has the update button. The web process never installs
anything itself: it writes a request file, and a root-owned watcher acts on it.
The request carries no branch, remote or revision, so reaching that endpoint
cannot choose what gets deployed — which is the whole reason this is not a
sudoers rule.

Two folders, so root never writes where the web process can:
`/var/lib/jaeronautics/updates` is the portal's (the request, and
`step-plan.json`); `/var/lib/jaeronautics/update-runner` is root's, readable
by the portal's group (the runner's lock, the claimed request, `status.json`,
`last-run.log`). In a folder the portal could change, it could put a symbolic
link where the log goes, and root would write through it into any file. The
runner moves the request into its own folder and reads it only if it is a
plain file (no link), and refuses to run if its folder is a link, or someone
else's, or writable by others. Until the new runner has run once, the page
reads the old runner's status and log where it kept them.

While an update runs, the page lists its steps as the installer reaches them
(its `[STEP]` lines in `/var/lib/jaeronautics/update-runner/last-run.log`) --
done, under way, failed -- with any warning or error under its step, and the
steps still to come as the last successful update went (kept by the portal in
`step-plan.json` in its own folder). Below, folded away, is everything the
installer printed, as in a terminal; after the update the same list and output
stay under *Last update*. A step's name is the same on every update, so a
revision or a count it mentions goes on a line of its own.

### Automatic updates

Below the button, *Install new versions automatically* (docs/automatic-updates-plan.md,
part 2). Switched on, the job `automatic-updates` (03:30, one of the night's
steps below) asks for the newest version the way the button does -- it writes
the same request, nothing more -- when:

- the branch this installation follows has a newer version than the one running;
- CI passed for that very version (strictly: when GitHub cannot be asked,
  nothing is installed -- not unattended, and since the third hardening
  batch not by hand either, unless with `--build-locally`);
- no update is running;
- that version was not asked for automatically before. A version that failed
  and undid itself, or that somebody went back from, is not tried night after
  night; the next newer one is.

It installs what the button installs -- the newest version of the portal on
the branch this installation follows: changes merged there and updated
packages alike; on the live server, `main`. Ubuntu's own updates are
separate (below, "The night"); the page says so in one line. The page shows
what the last check came to. Off where the portal ran before
this setting existed, until an administrator switches it on; on for a new
installation (`install.sh` runs `flask automatic-updates on` once the new
database is there). A database moved from elsewhere or a restored backup keeps
its own setting. Like the other jobs, it stands down while background jobs are
paused after a restore.

### The night

The night's work runs one step at a time, in the portal's time zone
(`MEMBERSHIP_TIMEZONE`, Vienna by default; summer and winter time follow by
themselves), not the server's clock, which is usually UTC:

| | Step | Who |
|---|---|---|
| 03:15 | billing check with Stripe; forgotten check-outs closed | portal |
| 03:20 | forum check (after the billing check: a membership just found lapsed is recorded first) | portal |
| 03:25 | log cleanup, on the 1st of the month | portal |
| 03:30 | automatic-update check, and the update | portal, then root's runner |
| 03:40 | Ubuntu's security updates (unattended-upgrades) | Ubuntu |
| 04:00 | a restart, only if one of those needs it (`/run/reboot-required`) | root |

**One at a time:** each holds one lock while it runs
(`/var/lib/jaeronautics/update-runner/night.lock`) and one that finds it held
waits -- up to an hour, then it gives up for the night. The times only set the
order; a step that runs long makes the next one wait instead of overlapping.
Updates started with the button queue the same way, and so does `install.sh`
started in a shell (any mode but uninstall: it says it is waiting, and gives
up without changing anything after the hour); a nightly job that starts
during an update waits and then runs on the new code. The lock is the
kernel's, on an open file (`flock`): it goes with the process however that ends
-- finished, crashed, stopped by its time limit, the power gone --, so nothing
is ever left locked and there is nothing to clear by hand. Email delivery and
the forum queue (every 15 and every 2 minutes) are not in the queue: they are
short and must not stop for the night.

**Why from 03:15:** between 02:00 and 03:00 the clock changes -- that hour is
missing one night in spring and there twice one night in autumn --, and 03:15
is where an attendance day ends, which the billing step closes
(`services/attendance.py`); it also leaves Stripe's changes around midnight
time to arrive.

**Ubuntu** (parts 3 and 5): `deploy/server-night.sh`, which the installer runs,
makes sure unattended-upgrades is installed and on
(`/etc/apt/apt.conf.d/52<service>-unattended-upgrades`, after Ubuntu's own
files, so what is set there stays), adds Cloudflare's repository to what it
takes (`site=pkg.cloudflare.com`: cloudflared is updated with the security
updates, and its tunnel restarted when it was), and moves the run into the
night with drop-ins for `apt-daily-upgrade` (its timer and its command, queued
behind the lock; the command fetches the package lists first, so it never
works from a day-old list). Only the security updates: Ubuntu's ordinary ones
(`noble-updates`) wait for `sudo apt upgrade`. The restart is a step of its own
(`<service>-restart-if-needed`), not unattended-upgrades', so that it too
waits its turn: never in the middle of an update. The script keeps a copy of
itself in `/usr/local/lib/<service>/`, where only root may write, for the
timers. Uninstall removes all of it (`server-night.sh remove`); the system then
keeps installing its security updates at its own times.

**The forum's server** gets the same night from the same script, run there
once: System health shows the command (*Staying current*, with the forum),
fetched from this repository and branch, in the portal's time zone. Discourse
itself and Docker stay by hand, from Discourse's dashboard
(`docs/discourse-setup.md`, "The forum's server").

### Telling a person, when something is stuck

System health has a panel *Staying current* (part 4,
`services/staying_current.py`): automatic updates and when the night last
checked, Dependabot's updates waiting for a person (with links), Ubuntu's
release and support date, when its security updates were last installed, a
restart pending, the Node.js that builds the front end, and the forum's
Discourse (its version and the newest release, through its admin API,
`/admin/version_check.json`). Stuck -- and among the report's warnings -- is:
an update waiting over 14 days; the newest version failed its checks; no
nightly check for over a day while automatic updates are on; Ubuntu's updates
not installed for over 3 days; a restart pending over 3 days; Ubuntu's or
Node.js's support ending within a year; the forum not answering for over an
hour; a newer Discourse release not installed after 14 days (Discourse
publishes one a month and no longer marks security releases, so the age is
what counts). Each is emailed once
to whoever may install updates, from the email job (at most once an hour),
forgotten when it resolves. Read without root, from files Ubuntu keeps for
anybody (`/etc/os-release`, `/usr/share/distro-info/ubuntu.csv`,
`/var/lib/apt/periodic/upgrade-stamp`, `/run/reboot-required`); Dependabot's
pull requests from GitHub, at most hourly. The next Ubuntu release, step by
step: `docs/new-release.md`.

**Shell access**, on System health: the PowerShell lines that open a shell on
the portal's server and the forum's -- the login and addresses entered there
once (`services/shell_access.py`); the portal's own address found by itself
when none is entered (the one it reaches the internet from, as Cloudflare
sees it), and a warning when the two differ. The key file stays with the
person.

**A rollback restores the program only.** It does *not* restore the database.
The schema is deliberately left where it is, because every migration here adds
tables and columns that older code simply ignores, while undoing one would mean
dropping tables and destroying everything written since the update. Data added
after the update therefore stays. If you also need the data as it was, the
rollback point names the dump taken just before the update, and you restore it
by hand.

**An update that changes the database undoes itself if that fails**
(`docs/update-safety.md`). Before migrating, the installer asks the new code
whether it brings migrations the database has not had (`flask db-pending`).
If not, the update runs as described below. If so (or if that cannot be
told):

1. the portal is stopped, and its background jobs with it (not only their
   timers: one still running would write past the dump) -- visitors see the
   maintenance page (below), usually for under a minute;
2. the database is dumped (`/var/backups/jaeronautics/jaeronautics-db-before-migration-*.sql`,
   checked for completeness, with every table's row count);
3. the migration runs.

If the migration fails, every table is dropped (a migration that stopped part
way leaves its earlier steps done: MariaDB commits each table change at once),
the dump is loaded back and checked table by table, the rollback point's code
is put back with its packages and front end, and the portal starts again. The
update then ends as failed, saying it was undone (exit status 3, which the
installer that started it passes on without a page of diagnostics); the
Updates page shows the migration's error above. If the dump cannot be taken, nothing is migrated and
the previous code is put back the same way. If putting things back fails
itself, the portal stays stopped behind the maintenance page rather than run
half updated, and the log names the dump. Tested against MariaDB by
`tests/test_install_update_undo.sh` (in CI: `installer-mariadb`).

**While an update runs**, the portal keeps serving the old code until the
restart at the end -- unless it changes the database (above); usually that is
a few seconds, longer when new packages are installed. Meanwhile:

- **Background jobs are paused** (billing reconcile, notifications, log
  cleanup, forum drift, external work): their timers stop before the new code
  arrives, a job already running is let finish (up to three minutes), and they
  start again with the restart -- or straight away if the update fails. A job
  started halfway would run the new code against packages and a database not
  updated yet, and these talk to Discourse, send emails and change
  memberships.
- **During the restart** nginx answers with a page of its own,
  `static/maintenance.html` ("Back in a moment", in English and German,
  reloading itself every 20 seconds), instead of "Bad gateway" -- also when the
  portal is down for any other reason. It is sent as 503: Stripe sends a
  webhook it gets again later, and nothing is lost. Somebody paying on
  Stripe's checkout page is not affected; if they come back during the
  restart, they see this page and are told their payment is not lost. It
  cannot show when the whole server or the Cloudflare tunnel is down: then
  Cloudflare shows its own error page. A page already open, whose requests
  get that answer, says "Update in progress" instead of an error and loads
  again by itself every five seconds (`ErrorState`, `components/States.tsx`;
  a part with no way to ask again reloads the whole page, which then is
  nginx's page until the portal is back).

**Before starting one**, the Install panel says whether anybody else is using
the portal right now, on which pages, and whether somebody is typing
(`docs/presence.md`). A form being filled in lives in the browser and survives
the restart; what is sent during the restart is what fails. So with somebody
typing, wait a minute.

**An update from the admin page never asks anything.** The runner passes
`--yes`, and in update mode the installer does not offer to create an admin
account (a super admin counts as one anyway). Before 2026-10-09 an update
stopped after the migration -- with the old code still running -- because it
tried to ask that question with no terminal to ask on.

Two things about the timing are easy to trip over:

- `update` runs `install.sh` **from the current checkout**, and the rollback
  point is written *before* that checkout moves. So a change to how the
  rollback point is recorded takes effect one update after it is deployed.
- Running the update when there is nothing new still records a rollback point —
  of the revision already running. The panel then offers a rollback to the
  version you are on, and taking it does nothing ("already running ...").
  A meaningful rollback needs an update that actually changed the revision.

The rollback point lives at `/etc/jaeronautics/rollback.conf`, owned by
`root:jaeronautics` at mode 0640 so the admin page can read it. At 0600 the page
cannot, and — because a missing file is the normal state before the first
update — the panel silently showed nothing at all. It now says why it is empty,
and an unreadable file is logged.

## Marking a Test Server

`TEST_SERVER=true` in `.env` puts a red "Test server" bar under the header of
every page and every email, and `[TEST]` before each email's subject and the
browser tab's title. Leave it out (or `false`) on the live site. It is read at
start-up, so restart the portal after changing it
(`sudo systemctl restart jaeronautics`). The forum is not covered: Discourse
draws its own pages.

## Renewing on 1 January

Everybody renews on the same day, and the portal only records a year once its
payment is confirmed. A card is charged within the hour; a SEPA debit is
confirmed days later (usually about five business days). So that nobody paying
by SEPA stops being a member meanwhile, access continues while Stripe is still
collecting the renewal -- at most `RENEWAL_GRACE_DAYS` (35) after the year ends
-- while:

- the Stripe subscription is still running and not set to cancel,
- Stripe has already renewed it for the new year -- or tried to: a renewal
  declined at the first try, with the subscription `past_due`, counts too -- and
- the status is `paid`, `processing` or `failed`.

A declined card or a debit that bounced (`failed`) keeps it the same way while
Stripe tries again (since 2026-12-28; before, it ended the membership at
once, and the night's run then ended the person's paid teams too). The member
is shown *Payment failed* with a pointer to Manage billing, where a new card
or account helps; the admins' account list shows them as failed. A retry that
works records the new year, and nothing more happens. When Stripe gives up --
it cancels the subscription, or marks it `unpaid` or `paused`, as set in its
dashboard under Revenue recovery -- the cached end of the membership goes back
to the last recorded year and the membership ends with the next event; the
35 days are the limit either way. Then the night's run ends the teams. With
Stripe's settings below that is about 21 days for a card and about four weeks
for SEPA. (Until 2026-12-29 the limit was 21 days, which a SEPA retry's result
would often have missed.)

It never follows a revoked year, so a lost chargeback still ends access, and a
first payment that fails gets none: there is no year before it. Nor does a
rejoin (a new subscription; the year before was paid by the old one) or the
first charge after the free months from October, when it fails. A debit still
clearing after the free months is not refused.

Webhooks come late and out of order, so the grace is only started while Stripe,
asked at that moment, still collects the subscription (when Stripe cannot be
asked, it starts, and the night's check sets it right). Cancelled for any
reason during the grace, the year being collected is dropped too. When the 35
days run out without a final word from Stripe, the night's run ends it as if
Stripe had given up.

A Stripe customer **deleted in Stripe** (by hand, or a clean-up) ends its
subscriptions without the portal necessarily hearing of it. The portal only
acts on a deletion Stripe confirms -- "No such customer" alone is also what a
wrong key or the other mode answers, and then nothing changes. Confirmed, it
records first what missed webhooks would have (a paid year, the ended
subscription, the renewal year that is not coming), then drops the references
and notes it in the audit log (`stripe_customer_gone`): paid time still running
reads *Subscription ended*, anything else *Expired*, with *Rejoin* offered. The
nightly sync looks for it only for memberships still expecting Stripe to
collect; *Manage billing* finds it for anyone. The account page's *Paid until* and the cancel and delete
notes show what the ledger holds, not the year Stripe is still collecting.

The welcome email is only sent for somebody's first year, not when a renewal
clears.

### Stripe's settings for it (decided 2026-12-29)

Set in Stripe's dashboard, not readable through its API, so not checked by the
portal. The live account and the test sandbox are set the same. Why: the
membership terms in force (§ 12) promise 21 days of grace for a failed renewal,
and Stripe's settings decide how long it really is -- when Stripe cancels, the
membership ends that day. The portal's own limit (35 days) is only behind it.
Set on 2027-01-01 (the card and SEPA retries, the sandbox's emails); the sandbox
keeps "Payment method updates" on *Use a mix of both (Legacy)*, as switching it
cannot be undone and it only concerns the sandbox.

- **Card retries** (*Settings > Billing > Subscriptions and emails > Manage
  failed payments > Card payments*): Smart Retries **within 3 weeks**. It was
  2 weeks, which would have ended memberships a week before the terms say.
- **SEPA Direct Debit retries** (*Local payment methods*, same page): **on, one
  retry, 5 business days after the bounce** (Stripe offers 2 to 10 business
  days; 5 is a calendar week). Not sooner: a debit bounces mostly for lack of
  money, which two days later is usually still lacking ("if we try again on
  the 3rd of January and they still don't have money on there, it's kind of
  pointless"). One is enough -- whoever still wants to be a member rejoins. A
  SEPA debit takes up to ten days to bounce, so: bounce known about day 10,
  retry about day 17, its result about day 27, within the portal's 35 days.
  Stripe retries only when the account lacked funds; each failed debit may
  cost a fee, and 2027 is the first year with this, so look how many fail.
  Without retries Stripe cancels at once after a bounce, which broke § 12.
- **After the last retry**: *Cancel the subscription*.
- **A payment waiting for 3D Secure**: Stripe offers 1, 2, 3, 5, 7, 15, 30 or
  60 days -- not 3 weeks. **30 days** matches the rest: the portal waits while
  Stripe still collects (up to 35 days), so whoever confirms by then stays a
  member. (15 days, as before, would end these a week before declined cards.)
- **Emails** (Stripe's, in **English** like the portal): failed card payments
  and failed debits, expiring cards, the 3D Secure link with reminders, all
  linking to a Stripe page where the payment method can be changed; receipts
  for payments and refunds. The portal sends no email of its own about a
  failed payment.
- **Payouts: manual, on purpose.** Renewal money stays with Stripe until
  somebody pays it out.
- **Invoices** (unpaid ones stay *past due* 60 days): not used; set them to
  cancel if paying by invoice is ever switched on.

## Joining on 30 and 31 December

Stripe's payment page refuses a trial that ends less than 48 hours away, and a
membership's trial ends on 1 January. So for the last 49 hours of the year
(from 29 December, 23:00 Vienna time) the portal does not ask Stripe for a
payment page for a membership (`membership.checkout_closed_until`). Signing
up still works: the account and membership are saved, and the person is told
to finish with *Resume payment* on their account page from 1 January
(*Rejoin* for somebody rejoining). A payment page opened before is still
offered. Paying by invoice is not affected. Team fees have their own rule for
the days before a period starts.

## Changing a Fee

The same for the membership (Settings -> Billing) and for a team (its form,
*Fee*):

1. In Stripe, create a new recurring price **on the same product** as the old
   one, with the **same interval** (yearly for the membership). Leave "Trial
   period days" on the price empty.
2. Enter the new price ID and save. The portal checks it with Stripe and
   refuses one that does not fit.
3. New members pay the new fee at once. Every running subscription is moved
   to the new price in the background -- through the external-work worker,
   one item per subscription, within minutes -- with no proration: nothing is
   charged or refunded now, the next charge is the new amount. Subscriptions
   that are ending are left alone.
4. Each person moved is emailed the new fee, the old one, from when, and how
   to cancel or leave before then -- **14 days before their renewal**
   (`FEE_NOTICE_DAYS` in `services/payments.py`), or at once when the renewal
   is closer than that. The email waits in the same queue; whoever has
   cancelled or left by then is not sent it, and a fee changed again before
   it went out replaces it, so nobody is told twice.

Stripe itself never announces a price change. For SEPA debits it does email
the amount before every collection (two days ahead, under the mandate members
accept at checkout), which covers the banking rule; the portal's own email is
the real notice. Change a fee at least two weeks before the next renewal, so
the email still goes out on time -- and update the fee rules in the legal
texts (`legal/`, see "Legal Texts") for the membership. A move that keeps failing shows under the health check's failed
external work. Archive the old price in Stripe once nobody is on it.

## Legal Texts

The statutes, rules of procedure, membership terms, privacy policy, the
rest and each team's rules are Markdown. A new version is uploaded on Admin →
Legal Texts and published there (below, "Kept in the portal";
`docs/legal-texts-in-portal-plan.md`). Images in the Markdown are allowed
(also in team mailings), but only from the portal's `/static/` files or
from another site: an image pointing anywhere else on the portal is shown as
its text, because every reader's browser would fetch it with their session
(`services/markdown_images.py`). The versions from before are files in
the repository and stay there, read-only: one folder per text, one per
language, one file per version, named after the version's day. The portal
reads both; the newest published version whose day has come is in force,
wherever it is kept.

```
legal/
├── privacy-policy/
│   ├── de/2026-10-04.md
│   └── en/2026-10-04.md
├── membership-terms/{de,en}/2026-10-04.md
├── statutes/de/2019-03-17.md
└── rules-of-procedure/de/2020-02-26.md
```

Every file starts with YAML front matter. It is metadata and never shown:

```
---
title: "Membership Terms and Conditions"
document: "membership-terms"    # must match the folder
language: "en"                  # must match the language folder
version: "2026-10-04"           # must match the file name
effective_from: "2026-10-04"    # the day it applies from
status: "published"             # or "draft"
approved_by: "Vorstand"         # optional: who approved it, and when
approved_on: "2026-09-30"
---
```

**Under the title**, on the page and in the PDF, one line says when the
version applies and, if it is known, who approved it and when: "Gültig ab
01.12.2026 · genehmigt vom Vorstand am 10.11.2026" (`legal_texts.validity`;
"Vorstand" and "Generalversammlung" are phrased, anybody else is named in
brackets). The version's own day -- the day it was published, by which
acceptances are kept -- is in the PDF's footer ("Fassung vom …").

**Which version is shown:** for the text and language, files with `status:
"published"` whose `effective_from` has come; of those, the latest
`effective_from`. So a version can be committed early and switch over by
itself on its day, or wait as `draft` until it is approved. Drafts are not
shown, not even by their address. A published version whose day has not
come is readable at its own address already (`/legal/<text>/<language>/<version>`
and its PDF), marked "Not in force yet", and listed beside the others with its
day -- the members are told of it when it is published (below). Older
versions stay readable there too, marked "No longer in force".

**German applies; English is a translation.** A text is in force when its
German version is. `/legal/<text>` shows the English translation of the
version in force if there is one -- with a notice that it is a translation,
may contain mistakes, and that the German version applies where they differ
-- and the German text otherwise ("In German only", or "No English
translation of this version yet" when the English file is of an older
version: an outdated translation is never shown as the current text).
`/legal/<text>/de` and `/legal/<text>/en` pick the language. An English file
in `legal/` is the translation of the German file with the same `version`.

**The English is made by machine** for every version published in the portal
(`docs/legal-translation-plan.md`; `services/translation.py`,
`services/legal_translation.py`): only the German is written. Publishing --
and a correction -- queues outbox work that translates the German page block
by block (each paragraph, heading, list, table, as HTML: anchors, links and
tables stay) and keeps the result with the version, fixed: an English row of
`legal_text_versions` marked `machine_translated`, its body the cleaned HTML.
Each block's translation is kept by its exact text (`translations`), so a
version that differs in one paragraph costs that paragraph. Until it is made
-- no service set up, or none answering; the work is retried with the
outbox's backoff -- the English page says there is no English of this version
yet. The page and the PDF say it was made by machine. **Settings ›
Translation** (`settings.credentials`): DeepL (a Free key ends `:fx`), Azure
AI Translator (key, region) and a language model (Anthropic, OpenAI, or a
server of one's own with OpenAI's interface: model, key, address), any of them,
in a list dragged into the order they are tried in -- each the next one's
fallback --, *Try it*, DeepL's characters used, and the **glossary** (Verein →
association …): DeepL gets it as a glossary of its own, made anew when it
changes; a language model in its instructions; Azure the English word in place
for the German as written. The English is never corrected by hand -- the
glossary keeps terms right. Published English from before (the files of
04.10.2026) stays as it is. A paragraph's own number (`i)`) is taken off before
and put back after; each paragraph is translated on its own, told the whole
German text (DeepL and a language model; Azure takes no context).

**A version's English, again or away:** on Admin → Legal Texts, each version
published in the portal says what its English is -- made by machine, by hand
(uploaded before), being made, given up (with why), or none -- and, for
whoever may publish (`legal.publish`), *English* offers **Translate again**
(made anew from the German with the glossary as it is now; nothing kept is
used, so the services are asked again) and **Remove the English** (its English
page then says there is none; nothing makes it again by itself but *Translate
again* or a correction). Both are in the log. The page asks again every few
seconds while an English is being made. Saving a key under Settings ›
Translation makes the English that waits for one at once.

### Setting up a translation service

One is enough; the others are fallbacks, tried from the top of the list
(drag a row by its handle, or use its arrows). Keys go only into Settings ›
Translation -- never into a chat, an email or the repository. *Try it*
translates one sentence with the key as saved.

**A language model** (the best legal English: it reads the whole text and keeps
to instructions -- gender-neutral, British English, the glossary in every form
of a word; a few cents a text):

- **Anthropic:** console.anthropic.com → sign up (the association's account) →
  *Billing*: add a payment method and buy a few dollars of credits →
  *API keys* → create one, copy it. Settings › Translation → Language model →
  *Anthropic*, the key, and the **model**: its name from Anthropic's list of
  models (docs.anthropic.com → *Models*; one of the current ones -- a larger
  model translates better and still costs cents) → *Save* → *Try it*.
- **OpenAI:** platform.openai.com → *Billing* (credits) → *API keys* → a key;
  then *OpenAI*, the key, and a model from OpenAI's list. The model must
  support structured outputs (a JSON schema).
- **A server of your own, free:** Ollama (ollama.com) on the portal's server
  or another machine the portal reaches; `ollama pull <model>` for a model
  good at German and English with structured outputs. Then *Another server*,
  the model as Ollama names it, the address of its OpenAI interface --
  `http://localhost:11434/v1` on the same machine, else the machine's
  address (Ollama listens on all addresses only with
  `OLLAMA_HOST=0.0.0.0`; keep that port off the internet) -- and no key.
  llama.cpp's server and LM Studio work the same way, with their address.
  A local model is slower: a portion may take up to five minutes. Both the
  editor's English and a published version's are made in the background,
  so nothing waits on it but the English itself.

**DeepL API** (better legal English; British English):

1. Sign up at deepl.com for **DeepL API Free** -- the *API* plan, not the
   translator app's subscription (asks for a card; not charged on Free).
2. *Account* → **API Keys & Limits** → create a key, copy it. A Free key
   ends in `:fx`; the portal then uses `api-free.deepl.com` by itself.
3. Settings › Translation → DeepL → paste it → *Save* → *Try it*.
4. The characters used are shown under the key. The test and live servers
   may share one key: each makes and cleans up only its own glossaries at
   DeepL (named with its address). An account made in November 2026 showed
   1,000,000 characters "for its lifetime" rather than per month: once used
   up, the other service steps in.

**Azure AI Translator** (2 million characters a month free; one English,
`en`):

1. portal.azure.com, with the association's Microsoft 365 admin account; a
   subscription is needed (Pay-As-You-Go: a card at sign-up, nothing charged
   on the free tier -- past its 2 million it refuses, it does not bill).
2. Search **Translator** → *Create*: the subscription, a resource group
   (`rg-jaeronautics-prod`), **region West Europe**, a name
   (`jaeronautics-translator`), pricing tier **Free F0** (one per
   subscription) → *Review + create* → *Create*. Network: all networks
   (the portal's server calls it over the internet); identity: none.
3. The resource → *Resource Management* → **Keys and Endpoint**: copy
   **KEY 1** (KEY 2 is for renewing without a gap) and **Location/Region**
   (`westeurope`; empty for a *Global* resource). The endpoint is not
   needed: the portal uses Azure's global address.
4. Settings › Translation → Azure AI Translator → the key and the region →
   *Save* → *Try it*.

Azure's free tier takes about 33,000 characters a minute: a whole text is
sent in portions, paced, when it is published (`docs/legal-translation-plan.md`,
"Better English"). Which service made a version's English, and why the first
did not, is shown on Admin › Legal texts.

A key is renewed by making a new one there, saving it here, then deleting
the old one. *Remove the key* takes a service away; with none left, new
English waits (and is made once a key is saved).

**Changing a text:** upload the new version on Admin → Legal Texts and
publish it (below) -- in German; the English is made by machine.
A file in `legal/` is never edited; one may still be added there, committed
and installed with an update, as before. In the body, each `## ` heading becomes an entry in the contents list, and
`## §5. …` gets the address `#paragraph-5`. Raw HTML is shown as text, not
run; lists, bold, links and tables work.

**Checked by the tests:** `legal_texts.problems()` lists everything wrong
with the files -- a file in the wrong place, front matter missing or not
matching the folder and file name, an unknown status, two published
versions from the same day, a translation without its German file -- and
`tests/test_legal_texts.py` fails on any of it, so a mistake fails CI, not
the page. A broken file is also simply not shown.

**As PDFs:** every version is also a PDF (`/legal/<text>/pdf`, an earlier
one `/legal/<text>/pdf/<version>`), linked from its page and from `/legal`.
A4, with the association's logo, the title and version on the first page,
a contents list for longer texts, and the text, version and page number in
the footer. The German version comes first; where there is an English
translation of the same version, it follows on pages of its own, with the
notice that German applies. Made by WeasyPrint
(`legal_pdf.py`, layout in `templates/legal/pdf.html`) from the
same Markdown -- tables included -- when first asked for, then kept in
`storage/legal_pdf/` (not in backups) until the text, its translation or
the layout or a logo changes. `flask build-legal-pdfs` makes them all ahead
(`--again`: anew, even the ones that look current) and names any text that
cannot be laid out; the tests make every one, so that fails
CI first. WeasyPrint needs Pango from the system (`libpango-1.0-0`,
`libpangoft2-1.0-0`) and HarfBuzz-Subset (`libharfbuzz-subset0`, 4.1 or
later), with which it trims the fonts it embeds; `install.sh` installs them,
also on an update. Ubuntu 24.04 has all of them; an older release's
HarfBuzz is too old. Only
the fonts and the logo in `static/` are read while laying out; an image a
text points at elsewhere is left out. PDFs go without the pages'
Content-Security-Policy (`content_security.py`), whose `object-src 'none'`
would stop Chrome's PDF viewer from showing them.

**Opening one:** a PDF link (`frontend/src/components/PdfLink.tsx`)
first asks for the PDF to be made (`?prepare=1`), shows *Making the PDF…*
with a spinner meanwhile, and opens it once it is there -- in a new tab where
the browser still allows one after the wait, else in the same tab. The address
it opens carries the PDF's hash (`?v=…`), so a phone or browser holding an
earlier copy cannot show that one instead; the PDFs are sent `no-store` as
well. Without JavaScript the links are plain links.

**In the welcome emails** (Settings → General, *Attach the legal texts as
PDFs to welcome emails*, off until switched on): the association's welcome
email carries the PDFs of the texts the member accepted at signup, in the
version they accepted (for somebody who signed up before versions were kept,
the version in force on their signup day), with a line saying so; "Welcome to
<team>" carries the PDF of the team's rules they accepted, when the rules are
a file. A PDF that cannot be made is left out and logged; the email goes all
the same.

**Admin → Legal Texts** (permission *Legal texts*, `legal.texts`: writing
drafts; *Publish legal texts*, `legal.publish`: publishing and correcting;
both in the admin and super admin roles) lists every text and team's rules in force with
their PDFs; under *Not in force yet*, every draft and every published version
whose `effective_from` has not come, the association's and the teams', each
with a *Preview PDF* (a draft's in German; marked ENTWURF or VORSCHAU, kept
like the others until the text changes); *PDFs* --
*Make all PDFs again* removes the kept ones and makes each anew, one line per
PDF ticked off as it is done, with its size or why it failed (after an update,
or when a PDF looks out of date; nothing needs it otherwise); and whatever is
wrong with the files in `legal/` on this server (also a folder for a team that
does not exist).

**Kept in the portal** (`services/legal_uploads.py`, table
`legal_text_versions`, so in the backups):

- *Write a new version* opens the editor (below) with a new draft: a copy
  of the version in force, or the template.
- *Upload a file:* the German Markdown file, checked as CI checks a file in
  `legal/`; whatever is wrong is listed
  instead. The file's name does not matter. *Upload as draft* keeps it under
  *Not in force yet*, seen only by whoever has the permission; *Preview PDF*
  makes its PDF and keeps nothing (a temporary folder, deleted with it). A
  team's rules (`team:` in the front matter) get that team's logo.
- *Edit* opens a draft in the editor. A draft file in `legal/` is copied
  into the portal the first time (`imported_from`), and the file is no
  longer listed; delete it from the repository in the next batch.
- *Publish* (only with `legal.publish`; refused while the checks find
  something) can **tell the members by email** -- ticked by default for the
  texts accepted at signup and a team's rules, not for the legal notice and
  the webshop terms -- with an optional *What changed*: a notice to all
  active members (it cannot be switched off), or a mailing to the team's
  active members; it goes out with the mailings (Admin › Announcements,
  the team's Messages page), at the provider's pace. The email names the
  text, the day it applies from, the approval, what changed, and links to
  the version and its PDF; nothing to accept -- members are told, never
  asked. It also asks for the day it applies from (today or later) and, if there
  was one, who approved it and when -- a record, not checked; filled in from
  the file's `approved_by`/`approved_on`. It asks twice: it cannot be taken
  back. The version's day becomes today's; one version of a text a day, and
  one per `effective_from`.
- *Correct* (the editor) or *With a file:* a published version may be
  corrected for 24 hours after publishing, while nobody has accepted it (a member at signup,
  for the association's texts; a team member on joining, for a team's
  rules). The earlier wording is kept in the log. After that, a change is a
  new version.
- *Delete:* a draft only. A published version is never deleted.

**The editor** (`/admin/legal/drafts/<id>`; a team's leads
`/teams/<team>/manage/rules/drafts/<id>`; `services/legal_editor.py`,
`api/legal_editor.py`, `frontend/src/pages/legal/Editor.tsx`): title and
revision as fields, the German Markdown in CodeMirror; beside it *Preview* --
rendered and checked by the server as written, half a second after typing
stops --, *English* -- the draft as members will read it, translated by
machine three seconds after typing stops, only while that view is open --
and *Changes* -- the changed paragraphs against the version in force, word by
word. A draft saves itself two seconds after
typing stops; every save counts up `edit_count`, and a save naming an older
count is refused ("Somebody else saved this draft meanwhile"). Undo and redo;
*Discard changes* puts back the draft as it was when the editor was opened,
*History* an earlier state (`legal_text_snapshots`: one per editing session,
the last 20) -- both as a change undo takes back, saved like any other.
Correcting a published version: the same page, saved with *Save correction*.
**One person edits a draft at a time:** whoever opens it first holds it
(`lock_user_id` and its times on `legal_text_versions`), and their editor says
so every 30 seconds; anyone else sees it read-only, with "Anna Berger is
editing this draft (since 14:02)". The draft is free again at once when the
holder leaves the editor, or about a minute after their editor stops (the tab
closed, the laptop asleep) -- *Edit* then takes it, loading it as it is. After
10 minutes without typing the others get *Take over* (logged as
`legal_draft_taken_over`); the earlier holder's editor turns read-only and
says so -- what they wrote is saved already. Saving, correcting and
publishing are refused while somebody else holds it; the save count stays
behind the lock as a safety net.
*File* in the editor downloads the draft as saved as its German Markdown file,
front matter included -- the file an upload takes back -- and *Replace with a
file* reads an uploaded German file into the editor (checked as an upload is),
keeping the state before under *History*; undo takes it back. Every
row under *Not in force yet* (and on a team's Rules page) has its *Markdown*
too, a file in `legal/` as it is, and so has every row under *In force*
(`/admin/legal/version.md`, added 2026-11-22: "if, for example, I want to give
you ... a current text to make some modifications on this"). So a text kept in
the portal can be handed to someone -- or an AI agent -- who cannot reach the
server, and taken back as a new draft.

Starting, copying in, uploading, publishing, correcting and deleting are in
the log (category *legal*); a save is not. *Download a template* gives a Markdown file with every front matter
field explained and an example of everything a text can contain -- headings
and paragraph anchors, emphasis, links, lists, lettered points, tables,
quotes, parts -- dated today as a draft, so it previews as it is
(`templates/legal/template.md`).

**Which texts there are** is the list `LEGAL_TEXTS` in
`services/legal_texts.py`: folder, German and English name, and whether it
is accepted at signup. A registered text without a German file is not
shown. Adding a text is a line there and a folder here. Accepted at signup:
statutes, rules of procedure, membership terms, privacy policy. Also
registered: webshop and event terms, legal notice. There is no general
"Teamordnung": each team has its own, below.

**A team's own rules** are kept the same way, published by the association
like its own texts: uploaded with `document: "team-rules"` and `team: "<short
name>"` in the front matter (a file from before:
`legal/teams/<team's short name>/team-rules/<de|en>/<day>.md`); everything else --
versions, drafts, `effective_from`, English as a translation of the same
version, the checks in CI -- works as above. Shown at `/teams/<team>/rules`
(signed-in only), as a PDF at `/teams/<team>/rules/pdf` with the team's logo
beside the association's and its name (on white: the logo field asks teams for one visible on dark and on white), and ticked when applying or joining, read in a
window over the form. The membership keeps the version's day; when new rules
are published the team's members are emailed (above, *Publish*). **A team's
leads** (team permission *Rules*, `team.rules`) upload drafts of their own
rules on the team's *Rules* page (`/teams/<team>/manage/rules`) -- written in
the editor or uploaded, with a template set up for the team -- edit any
draft of their rules, also one an admin started, and see each draft's PDF to
pass round; the holders of *Publish legal texts* are emailed and publish it, and the leads are
emailed when it is published. They may delete their own drafts. A folder whose short name matches no team is reported by `flask
build-legal-pdfs`. A team without a file in force has no rules: joining it
asks for none.

**At signup** the one checkbox names every text accepted then, each a link.
A click opens the text in a window over the form (`GET /api/v1/legal/<text>`,
drawn by `frontend/src/pages/public/MembershipForm.tsx`); a click with Ctrl or
Cmd opens its page in a new tab. Either way nothing typed into the form is lost. The member keeps which version of each text was
accepted -- the version day, the same in both languages -- and when
(`legal_versions_accepted`, `legal_accepted_at`; in the member's data
export). Members who signed up before October 2026 have neither; for them
the signup date stands for the version.

**What is in `legal/`** (October 2026): statutes (Rev 1, 2019), rules of
procedure (Rev 3, 2020, and Rev 4, 2026), membership terms, privacy policy
(website and portal together), webshop and event terms, impressum -- all in
German; the membership terms and privacy policy also in English (a
translation of the same version, 04.10.2026). Newer versions get their
English by machine (above). `source_revision` in the front matter ("Rev 4") is shown next to
the date. A `# ` heading further down a text ("Teil B – Mitgliederportal") is a
part of it, listed in the contents. Points lettered "a." under a numbered one
need a line break (two spaces) at the end of the line before; the tests check.

**Footer:** Impressum, Privacy and Statutes lead to the portal's own texts
(`/legal/legal-notice`, `/legal/privacy-policy`, `/legal/statutes`), and *Legal
texts* to the list of all. `IMPRESSUM_URL`, `PRIVACY_URL` and `STATUTES_URL`
in `.env` send one somewhere else instead, the website say.

## Legal Notes

`docs/legal-notes.md` lists what the portal does with personal data and money,
for the privacy statement, terms and statutes. Update it in the same commit as
any change that collects, sends or keeps data differently, or changes how fees
are taken.

## Stripe Webhook Events

The endpoint (`https://<portal>/stripe-webhook`, in Stripe under Developers →
Webhooks) needs exactly these 14 events, on the test and the live account:

| Event | What the portal does with it |
|---|---|
| `checkout.session.completed` | A Checkout finished: membership, team subscription, team payment or credit top-up |
| `checkout.session.async_payment_succeeded` | A SEPA debit for a one-time payment cleared |
| `checkout.session.async_payment_failed` | A SEPA debit for a one-time payment failed |
| `checkout.session.expired` | A credit top-up left unpaid: the next one opens a new Checkout |
| `customer.subscription.updated` | Cancellation set or taken back, status changes |
| `customer.subscription.deleted` | A subscription ended |
| `invoice.paid` | A subscription payment, first or renewal |
| `invoice.payment_succeeded` | The same, as Stripe also reports it; a payment is recorded once |
| `invoice.payment_failed` | A renewal failed |
| `payment_intent.processing` | A SEPA debit is on its way |
| `payment_intent.succeeded` | A membership payment confirmed |
| `payment_intent.payment_failed` | A membership payment failed |
| `charge.refunded` | A refund, taken off what a team is owed, or off somebody's credit |
| `charge.dispute.closed` | A chargeback decided; a lost one on a top-up comes off the credit |

Any other event is accepted and ignored; leaving them out only spares the log
and Stripe's retries.

## Billing Shows Up in Stripe as a Trial

The association bills one shared calendar year, which is implemented by giving
the subscription `trial_end = 1 January` and charging the prorated remainder as
a separate one-off line item. Stripe takes that literally, so its customer
portal tells a member who has just paid that they are in a *free trial* until
31 December:

> Nach dem Ende Ihrer kostenlosen Testphase am 31. Dezember 2026 wird dieser
> Dienst nicht mehr verfügbar sein.

The invoice line directly beneath it does show the payment, so this is
confusing rather than untrue.

**The portal text itself cannot be changed.** Stripe's Customer Portal exposes
branding, the business name, links and which features are enabled — not the
copy. There is no setting that rewrites that sentence.

**Only half the cases are wrong.** `build_membership_cycle` splits on
`FREE_PERIOD_START_MONTH = 10`:

- Joining January–September charges the prorated remainder now, so "free trial"
  is simply wrong — the member has just paid.
- Joining October–December charges nothing until 1 January, so "free trial" is
  exactly right. Any fix must leave this case alone rather than replacing
  accurate wording with a construction that then has to be told not to charge.

**The tidier construction is now available.** When this was built, Checkout could
not anchor a billing cycle, which is why `trial_end` was used. It can now — in
`stripe==13.0.1` (API `2025-09-30.clover`), `subscription_data` accepts
`billing_cycle_anchor` and `proration_behavior`, alongside `trial_end`. Anchoring
to 1 January with `proration_behavior="create_prorations"` would leave the
subscription `active` rather than `trialing`, let Stripe compute the proration,
and make `build_prorated_line_item` unnecessary on the Checkout path.

Two things would have to be established in the sandbox first, and neither can be
settled by reading the parameter docs:

- **When the proration is collected.** The docs say what the anchor does, not
  whether `mode=subscription` charges the first invoice at the session or defers
  it to the anchor. If it defers, members would join without paying, which is far
  worse than confusing wording.
- **Whether the amounts agree.** Ours is day-based — `€10 × remaining/365`,
  half-up, verified against Stripe at €2,85. Stripe prorates by seconds. The
  checkout page prints the amount before the member pays, so a one-cent
  divergence would have the page and the charge disagree.

This is surgery on billing that currently works, is covered by tests, and has
been verified end to end against real Stripe. **Decision: left as it is.**
Revisit only if members actually ask, and test the two points above in the
sandbox before changing anything.

## Selling Anything Else Through the Same Stripe Account

The portal receives every event of the association's Stripe account, and it
used to take every paid invoice for a membership payment -- matched to a member
by customer or email. The teams' fees, or a payment link for an event, would
then have given the payer a year of association membership, and a team
subscription ending would have cancelled theirs.

`services/stripe_scope.py` sorts each event before anything acts on it:

| Verdict | When | What happens |
| --- | --- | --- |
| the membership | `purpose: membership` in the metadata (every checkout since this change), the old checkout metadata (`activation_mode`, `membership_starts_on`), a subscription the portal already knows, or the membership's price or **product** | handled as always |
| something else | `purpose` set to anything else, everything on it for another product, or a payment that paid no invoice | ignored, logged, answered 200 |
| Stripe unreachable | telling needed Stripe, and it could not be asked (no connection, outage, rate limit, key problem, anything unforeseen) | answered 503, so Stripe delivers the event again later -- for up to three days |
| nothing to go on | no metadata, no known subscription, no price or product -- or Stripe says what was asked about does not exist | ignored, and an administrator is told (`stripe_event_scope_unclear`) |

Only the first row is acted on. That costs the membership nothing: its
invoices and subscriptions always carry the portal's metadata in the event
itself, so they are recognised without asking Stripe and never come with
nothing to go on. What does need asking -- a payment, to find its invoice --
is reported a second time by the invoice event, which does the work. A
membership invoice made by hand in the Stripe dashboard is the one exception:
it arrives with nothing to go on, and the administrator notice is the prompt
to grant that member's period by hand.

The product counts rather than the price, so subscriptions from before a fee
change -- still on last year's price -- are still recognised. The same sorting
keeps a team subscription from being taken for the membership when the portal
looks one up (rejoining, the nightly reconcile, account deletion).

**Anything sold later must be recognisable as not the membership:** set
`purpose` (e.g. `team:drones`) in the metadata of its Checkout session,
subscription and payment intent, and give it a product of its own in Stripe --
not a second price under the membership's product. A payment link made in the
dashboard carries no metadata, so for those the separate product is what tells
them apart.

## Messages, announcements and team mailings

The plan and what was decided: `docs/messages-plan.md`. Code:
`services/messages.py`, `services/mailings.py`, `api/messages.py`,
`api/mailings.py`.

- **The contact form** (`/contact`, the footer's *Contact*) and *Message the
  leads* on a team's pages.
  - Each message is emailed to everybody who may answer it (`messages.answer`:
    admins and super admins, not the treasurer), or to whoever reads the
    team's messages there (`team.messages`: its leads; with nobody, the
    admins). The sender is the Reply-To, so answering the email
    answers them.
  - Messages are kept on Admin › Messages or the team's Messages page, to be
    marked done.
  - The contact form's are answered with *Reply* on Admin › Messages: sent
    from the account chosen in Settings › Email, *Senders* (*Replies to
    contact messages*; empty: the default), optionally with a blind copy to
    that account's own address. Answers to a reply arrive in that account's
    mailbox -- set it up in a mail program. A team's messages are answered
    by email.
  - An email that could not be sent -- a message or a reply -- is tried
    again by the notification timer, up to six times.
- **Spam:** a hidden field, a form sent within three seconds refused, and
  rate limits (`RATELIMIT_CONTACT`, 5 an hour per person or address;
  `RATELIMIT_CONTACT_PER_IP`, 30 an hour per network address).
- **Announcements** (Admin › Announcements, `announcements.send`) and **team
  mailings** (a team's Messages page, `team.messages`) go to active, paying
  members only, a team's to its active members.
  - Each recipient is a row in `mailing_recipients`, sent by the
    notification timer (every two minutes) within the limits on Settings ›
    Email, *What goes out* -- per hour and per day, at most 40 a run.
  - A send that fails is tried three times, then counted as failed and
    listed on the announcement's page.
  - Three failures in a row end the run: the server is refusing, and the
    next run tries again.
- **Which mail account sends what** is Settings › Email, *Senders*: a
  default (also the account emails: password reset, confirming an address),
  and for welcome emails, notifications, announcements and team mailings
  (with the contact form's messages), and replies to contact messages an
  account of their own -- each empty is the default
  (`services/mail_senders.py`). Mailings can go out through a different
  provider from the notifications'. Its limits belong
  there: Brevo's free plan sends 300 a day, so an invitation to more members
  takes more than a day -- send it early.
- **News and notices.**
  - News carries a "No more news by email" link and the `List-Unsubscribe`
    headers. The one-click POST (`/api/v1/news/unsubscribe/<token>`) is
    exempt from CSRF: the token is the authority.
  - Subscribing again is on the link's page and in My Account › Profile.
  - Notices, the general assembly's invitation among them, and team mailings
    ignore the setting.
- **The general assembly's invitation** is a notice to all members. Under
  two weeks before the date the server refuses it unless "send anyway" is
  ticked (statutes § 10 (3)).
- **Kept:**
  - messages a year after done (two years at most);
  - mailing recipients a year.

  Both are deleted by the nightly job. Erasure deletes what somebody wrote
  and takes their address off the recipient rows.

## Credit

A balance members top up and spend with the association (coffee, drinks),
prepared: nothing spends it yet. The plan and what was decided:
`docs/credit-plan.md`. Code: `services/credit.py`, `api/credit.py`; pages in
`frontend/src/pages/account/Credit.tsx` and `frontend/src/pages/admin/credit/`.

**Setting it up**

1. In Stripe (test account first): Product catalogue › Add product, named
   "Credit". Its price does not matter -- the portal sets the amount of each
   top-up -- but the product must stay active.
2. For EPS (Austrian online banking) beside cards: Settings › Payment methods
   › EPS on. Cards include Apple Pay and Google Pay without anything more.
3. Add `checkout.session.expired` to the webhook's events (see Stripe Webhook
   Events above); the others it needs are there already.
4. Admin › Settings › Credit: paste the product's ID (`prod_…`), set the
   limits (default: top-ups of at least 10 €, at most 20 € on one account,
   buttons for 10, 15 and 20 €), tick EPS if switched on in Stripe, and
   switch credit on.

**Who sees what.** Active members see *Credit* in My Account (a tile on the
overview, a page in the side menu) and may top up; somebody whose membership
ended keeps seeing their credit but cannot top up. Admins and the treasurer
(`credit.manage`) have Admin › Credit: every balance, the latest entries,
and per person booking cash handed over, credit paid out, corrections (with
a reason) and refunds. Admin › Settings › Credit is `settings.general`.

**Safe by construction.**

- Every change is a `credit_entries` row, never changed or deleted; the
  balance in `credit_accounts` is changed under its row lock in the same
  transaction. System health reports any balance that is not the sum of its
  entries.
- Money counts only once Stripe says it is there; a top-up reported twice is
  recorded once (by its payment intent).
- One top-up is open in Checkout per person at a time, so the most anybody
  holds is checked against what they hold now.
- A refund is made against the payment a top-up came from: Stripe refuses
  more than is left of it, and sends it nowhere but back to whoever paid.
  The refund is booked as it is made; the webhook reporting it afterwards
  books nothing more. A refund made in Stripe's dashboard comes off the
  credit through the webhook.

**Selling.** Admin › **Sales** (admins and the treasurer) shows what was
sold, by seller and by item -- how many and what each made, the last 30 days
and ever -- the association's price list and its sales points' menus; each
team has the same for itself on its *Sales* page (leads and team treasurer).
Admin › Credit keeps to members' money: the totals, balances, the latest
entries. A sale is booked by hand on
a person's credit page (Admin › Credit › the person › *Book by hand* ›
*Sale*) and taken back from its row. What a team sells counts in its money
like its fees and is transferred with the next payout; the association's
own sales stay with it. Card readers: "Cards and sales points" below.

**Switching it off** hides credit from members and stops top-ups. Balances
and history stay, Admin › Credit stays while anybody still has some, and a
top-up already paid is still added.

**Erasing an account** refunds its credit to the payments it came from,
newest first. What cannot go back through Stripe -- cash, or a payment too
old to refund -- the admins are emailed about (`credit_left_at_erasure`,
with the person's name and address, taken before the erasure: nothing else
says whom to pay); pay it out and book it as *Paid out* on the person's
credit page. If Stripe cannot be reached, nothing is erased; try again. A
top-up page still open is closed, and a top-up paid on one anyway is
refunded at once (`credit_paid_after_erasure` if Stripe refuses).

## Devices

Card readers and other devices that talk to the portal: Admin › Settings ›
Devices (admins: `devices.manage`). The plan, and what is decided:
`docs/devices-plan.md`; the code: `services/devices.py`,
`services/device_types.py`, `api/devices.py`.

- **Size of what a device sends:** its JSON reports are read before the
  device is known, so they are kept small: `DEVICE_MAX_BODY` (64 KB, in
  `config.py`, or the environment). It is set per endpoint (`max_body` in
  `api/_core.py`): an endpoint that one day takes pictures -- for a vending
  machine's screen, say -- gets its own, larger limit there. Crash dumps have
  their own (`device_crashes.MAX_SIZE`).

- **Adding one:** its type and its **owner** -- the association or a team --
  and, if wanted, a name (its random code, such as `K7MQ-2X9A`, stands in for
  one). A team's leads and treasurer run the team's from its *Devices* page:
  name, place, description, on or off, what it reported lately. **What a
  sales point sells** is chosen with the price list, on the owner's *Sales*
  page (Admin › Sales for the association's) -- never on a device's page, so
  changing a device's owner always saves and its menu starts empty. The key,
  the type, the owner and removing it stay with admins.
- **Its key is shown once,** with *Copy key*, *Download configuration* (a
  JSON file: the portal's address, the device's code, its type, the key) and
  *Download starter*: a Markdown file with everything firmware for it needs
  -- every request and answer of its type, the rules, an example sketch for
  an ESP32 (Arduino) with the key in place. Only a SHA-256 hash of the key is kept, and its last
  four characters to tell keys apart. On the device's page: *Rotate* (a new
  key; the old one stops at once) and *Revoke* (no key works until a new one
  is made) -- only for a device added by hand: a paired one is paired again
  for a new key.
- **Switching one off** refuses it whatever key it has. *Remove* deletes it,
  its key and its events.
- **Its page** (two tabs: *Device*, and *Activity* with its requests, events
  and what it can send) shows how many outputs it says it has (a sale can
  switch them: set on the owner's Sales page, `docs/devices-plan.md`,
  "Actions after a sale"), when it last spoke (written at most every 30 seconds),
  from where, its firmware (`X-Device-Firmware`), its board's MAC address
  (`X-Device-Hardware`; another board with the same key is noted as an event), its last 100 requests with
  their answers, its recent events (kept 90 days, by the nightly
  `cleanup-logs`) -- both refreshed every 5 seconds while open -- and *What
  the device can send* (folded away at the bottom, opened with *Show*): each
  request of its type, described, as a `curl`
  command, and with *Send* to send it from the page and see the device's
  answer (not counted as seen; never for a report that would really change
  something). A run of requests held back by the rate limit (429
  `rate_limited`) is listed once a minute, so a device asking far too often
  cannot fill the database; requests refused as malformed (400 before the
  device is known) are not listed.
- **The device API** (`/api/v1/device`), with `Authorization: Bearer <key>`
  over HTTPS, no session, no CSRF token:
  - `GET /api/v1/device`: its sign of life;
  - `GET /api/v1/device/resources/<name>`: what its type offers;
  - `POST /api/v1/device/events` with `{event_id, kind, data}`: what it
    reports. The same `event_id` again gets the first answer.
  - Refused: 401 (unknown key), 403 (switched off), 404 (not of its type),
    429 (`RATELIMIT_DEVICE`, 120 a minute per device;
    `RATELIMIT_DEVICE_PER_IP`, 600 a minute per address).
- **A new kind of device** is a type registered in
  `services/device_types.py` (or a module of its own it imports): its
  settings, what it may fetch, what it may report and the answers. There
  are *Test*, which answers what it is sent, and *Sales point* (below).
- **Pairing** (`services/device_pairing.py`): a device without a key shows
  a code and a QR code; *Pair a device* (or the waiting list on the Devices
  page) shows what it says it is, and an admin pairs it as a new device or
  as the new board of one -- the old board's key stops at once. The device
  fetches its key itself; nobody sees it. A code works ten minutes;
  `RATELIMIT_DEVICE_PAIR` (20 an hour per network) and at most 50 waiting.
  A device that missed its answer starts again and is paired as replacing
  itself.
- **What a device says it is,** with every request: `X-Device-Board` and
  `X-Device-Types` (the uses its firmware has). Only those types can be
  chosen for it. Its sign of life has an `ETag`; asked again with it, it is
  `304` while nothing changed, so a device asks every 10 seconds and sees a
  change within seconds (304s are not listed with its requests).
- **Its settings on the device** open with an admin's card
  (`POST /api/v1/device/manager`, asked each time, so a role changed counts
  at once) or, when the portal cannot be reached, its six-digit **backup
  code**, shown on its page with *New code*.
- **Firmware** (`services/device_firmware.py`, `services/firmware_image.py`):
  Devices › *Firmware*. An upload is checked from the file itself -- a whole
  ESP-IDF app image (its checksum and appended SHA-256), with an app
  description, of the same project as the files before (16 MB at most) --
  and kept in `storage/firmware/` (`FIRMWARE_DIR`). *Install on every device*
  chooses the version; a device's page can give it one of its own. Devices
  are offered it with their sign of life, download it with their key and say
  how it went; a version a device reports failed is not offered to it again
  until *Try again*. A version a device is to run cannot be deleted.
  Uploading a version again, or another file with a version already there,
  is refused: build it with a new version.
- **What the firmware has to do:** `docs/device-protocol.md`. The Firmware
  page's *Device protocol* button downloads it with the portal's address
  filled in, to hand to whoever writes the firmware.

## Cards and sales points

Paying for a drink by tapping a card (docs/cards-plan.md). The code:
`services/cards.py`, `services/sales_points.py`, `api/cards.py`.

- **A reader at the fridge:** Admin › Settings › Devices › *Add*, type
  *Sales point*, and its owner. Its owner chooses up to four **items**, in
  order, from their own price list, both on their *Sales* page (Admin › Sales
  for the association's); every item there has an icon, chosen from a
  fixed list when it is added. The sale counts for the owner. A card tapped
  is reported as `card` and answered with a menu -- the items, the first
  name, the balance and a ticket valid for 20 seconds; the item chosen is
  reported as `buy` with that ticket, which buys once. The messages, every
  answer and refusal: `docs/device-protocol.md`, section 8.1. Tickets are
  deleted after a day by the nightly clean-up.
- **Cards:** members see theirs on My Account › Cards (once a sales point
  exists) and link one by tapping it on a sales point: an unknown card gets
  a QR code on the reader's screen, and the phone that opens it links the
  card to the account signed in there (`services/card_links.py`; the link
  works once, for 10 minutes, on the first phone that opened it). That is
  the only way: Web NFC and the admins' ways were removed on 2026-10-14
  (`docs/cards-plan.md`). Admins (`cards.manage`) see every card under
  Admin › Cards and manage a person's on their account page, tab *Cards*:
  block and unblock, remove.
- **The card IDs are not kept:** only an HMAC of each, under a key made
  from `SECRET_KEY`, and its last four characters. **Changing `SECRET_KEY`
  makes every card unknown** (System health says so); keep it, or have the
  cards linked again. A backup carries it, so a restored portal knows the
  cards.
- **Rate limits:** `RATELIMIT_CARD_LINK` (20 an hour per account) for
  linking a card with a reader's QR code, `RATELIMIT_CARD_QR` (60 an hour
  per account, else per network) for opening one.

## Stripe's fees

Admin › Money › *Stripe's fees* (treasurer and admins); docs/money-ledger-plan.md:

- **Who carries them:** *The association* (the default) or *The teams*. With
  the teams, every team fee counts for its team less Stripe's fee for it,
  and every credit sale less its share of the fee of the top-up that paid
  for it -- oldest top-up first, credit handed over in cash carrying none
  (`services/credit_fees.py`). It counts for **all** money, past and future:
  switching changes what every team is owed at once. What Stripe keeps
  afterwards -- its fee on a refunded payment, a chargeback's fee -- comes
  off too, each as a line of its own.
- A fee comes from the copy of Stripe's book (below), seconds after the
  payment for a card; until it is known, the payment or sale shows as
  waiting and does not count, so nothing is transferred before the fee is
  known. A SEPA debit's fee is known once the money has arrived, days later.
- **Email differences** (on *On Stripe*): differences between Stripe and
  the portal are emailed to the admins and the treasurer, once each, when
  one has lasted an hour. On by default.

Every team's figure shows how it adds up (*How it adds up*, on the team's
Money page and on Admin › Money › the team): each kind of line added up,
then every line -- payment, refund, fee, sale, its fee share with the
top-up it came from, transfer.

The check against Stripe (Admin › Money › *On Stripe*) never reaches before
01.10.2026, the day the portal took over the association's payments:
Stripe's earlier bookings were the old site's (`PORTAL_STARTED_ON` in
`services/money_checks.py`; the tests set `MONEY_RECORDS_SINCE`).

## Renaming Somebody on the Forum

Approving a name change with *also change the forum username* ticked queues a
`forum_rename` job, run straight away and retried if the forum is down. It uses
Discourse's own rename, because the sync that carries every other change leaves
the username alone on purpose: `auth overrides username` is off so that
returning students keep the name their old posts are under. Until 2026-09-29
the approval relied on that sync, and the portal then followed the forum's
answer -- the old name -- straight back, so no rename ever happened.

- **Posts stay theirs.** A post belongs to the account, not to the name, so
  every post shows the new name at once. Discourse rewrites @mentions and
  quotes of the old name in the background.
- **A name the forum refuses** (taken there by an account the portal does not
  know, such as an archived one) is not retried: the portal goes back to the
  name the forum has and sends an administrator notice, `forum_rename_refused`.
- **Somebody not on the forum yet** simply arrives there under the new name.

## Keeping the Forum's Idea of a Membership Current

The forum holds its own copy of who may read what, as group memberships. Every
way a membership *changes* is an event somebody causes, and each of those syncs
the forum where it happens: a payment lands, an administrator switches an
account off, a photograph is approved, an email address changes. Those are
immediate and need nothing.

"Immediate" means: the change is saved together with a work item on the
outbox (`external_work_items`), and the moment the request or webhook that
saved it commits, a thread of the web process starts working through the
queue -- seconds, and no page waits for the forum (`services/outbox.py`,
"Started at once"). One pass handles at most 25 items and stops at the first
failure, so a forum that is down or asks us to slow down is left to the
retries. The `process-external-work` timer (every 2 minutes) stays behind it:
it retries, and does what work queued outside a request (the nightly jobs)
asks for. Not while background jobs are paused. The same work asked for
twice is one item; asked for again while it runs, it runs once more when it
finishes, so a change made in the meantime is not lost.

One thing is not an event at all. A membership ends because its last day has
passed — nobody clicks anything, nothing is written, no code runs. The portal
is never wrong about it, because access is decided by date on every request;
it is the copy on the forum that goes stale, and the person goes on reading the
archive until somebody happens to open their record.

`reconcile-billing` catches most of it, but only for members with a Stripe
reference: its query begins `WHERE stripe_customer_id IS NOT NULL OR
stripe_subscription_id IS NOT NULL`. A membership paid by transfer, an invoiced
company, an honorary member appointed by the association — none of them are in
it.

So a second timer asks the question directly, at 03:20, after the billing
reconciliation -- and while that still runs, waiting for it ("The night") -- so
that anything Stripe has just been found to have lapsed is already recorded here:

```
jaeronautics-forum-drift.timer  ->  flask sync-forum-members --only-changed
```

**What it costs is the point.** For each linked member it compares the state the
portal says they should be in against the state stored on their forum account.
That comparison is local — no call leaves the machine for the 749 people whose
answer has not changed — and only the ones that differ are synced. On an
ordinary night it makes no API calls at all and prints:

    Nothing has drifted: the forum agrees with this portal.

Two things it deliberately leaves alone: somebody who has never had a forum
account at all (there is nothing there to be out of date), and an account that
was erased, whose state is `anonymised` and terminal — putting them back into
groups would undo the erasure.

Run it by hand whenever you want to know, and it will tell you what is wrong
before it fixes it:

```bash
sudo -u jaeronautics env PYTHONPATH=/var/www/jaeronautics \
     /var/www/jaeronautics/.venv/bin/flask --app aeronautics_members.app:create_app \
     sync-forum-members --only-changed
```

### When the forum was down for hours

A forum update that fails is retried after 1 minute, 15 minutes, 1 hour and
6 hours, and then given up — Maintenance shows "Forum tasks failed". Nothing is
lost: the next change for that member puts the task back in the queue, and
**Retry** next to the count sends all of them again at once. Use it once the
forum is reachable again.

## Rate Limits

Every form that takes a password or an email address has two limits:

| Setting | Default | Counts |
| --- | --- | --- |
| `RATELIMIT_LOGIN` | 10 per 15 minutes | Login attempts for one email address from one network |
| `RATELIMIT_LOGIN_PER_IP` | 1000 per 15 minutes | All login attempts from one network |
| `RATELIMIT_REGISTER` | 5 per hour | "Forgot password" for one email address from one network |
| `RATELIMIT_REGISTER_PER_IP` | 1000 per hour | All "forgot password" requests from one network |
| `RATELIMIT_MEMBERSHIP` | 10 per 15 minutes | Signups for one email address from one network |
| `RATELIMIT_MEMBERSHIP_PER_IP` | 1000 per hour | All signups from one network |

The tight one stops somebody guessing one account's password; the loose one
only stops a flood. A lecture hall on the campus network shares one address,
so the loose limits are set for an intake evening -- 250 students on the
university Wi-Fi, several tries each. Signed-in actions (resending
a confirmation, downloading your data) are counted per account, not per network.

The counts live in Redis. If Redis is unreachable, the limits fall back to each
web worker's memory rather than failing the request, so logging in keeps
working; they go back to Redis once it is reachable again.

Change them in `config.py`, not in `.env`: the installer rewrites `.env` on
every update and keeps only the keys it knows, so a value set there is gone
after the next update.

### Checking them from outside

`scripts/edge-check.ps1` (PowerShell 7, from any PC) goes the whole way --
Cloudflare, the tunnel, nginx, the application -- and checks that many
readers at once are answered quickly, that the eleventh login or signup for
one address is refused while forty different addresses from one network are
not, and that a flood of anonymous forum page loads is cut off. It creates
nothing: the addresses are at example.com and the signup forms are incomplete.

    pwsh ./scripts/edge-check.ps1

It spends the running network's allowance for a quarter of an hour. The forum
side should be cut off after about fifty loads in ten seconds -- Discourse's
own per-address limit for visitors who are not signed in; signed-in people
are counted per person, and the portal's calls come in signed in as `system`.

Its first run on Azure found a real fault: after half a minute of thirty
readers, every request hung for thirty seconds, the CPU sat idle and no log
said why -- except `dmesg`: `nf_conntrack: table full, dropping packet`. nginx
opened a new connection to gunicorn for every request, the kernel tracks each
closed one for a while, and on a 1 GiB VM its table holds 7,168. nginx now
keeps a few connections to gunicorn open and reuses them (the `upstream`
block, `--keep-alive 75` on gunicorn, longer than nginx's 60 s so nginx always
closes first), and the installer sizes the table to 65,536 wherever the
kernel tracks connections at all. If a load test ever hangs with an idle CPU
again, `sudo dmesg -T | grep -i conntrack` is the first thing to look at.

## Slow Stripe or Forum

The web server runs 3 workers with 4 threads each, so up to twelve requests are
served at once and a page waiting on Stripe or the forum holds one thread, not
the whole site. Calls out give up in time to show an error rather than hang: a
forum call made while somebody waits on a page after 8 seconds (20 from the
background worker), a Stripe call after 5 seconds to connect and 15 to answer,
retried once.

## Backup and Restore

One file holds everything that makes this installation different from a fresh
one. A fresh install plus that file is the old portal again — the way to move
to a new server (Azure), and the way back after losing one.

### What is in a backup

| In it | Not in it |
| --- | --- |
| The whole database: every account and password hash, membership, role, setting and credential entered on the settings pages (Stripe, Discourse, SMTP), mail accounts, audit log, old forum archive, queued work | The database password, host and port, the domain, paths, nginx and systemd files — they belong to the machine and the installer writes them |
| `storage/` — pictures waiting for review, imported forum avatars | `storage/backups` itself |
| From `.env`: `SECRET_KEY` (so logins and emailed links keep working), the Stripe keys and `MAIL_ACCOUNTS_JSON` | The rate-limit counters in Redis — temporary by nature |

Two things a portal backup cannot cover: **the forum** keeps its own data (back
it up under Discourse → Admin → Backups), and **Stripe** keeps payments and
subscriptions itself — the portal only holds the IDs that point there. A
complete recovery is a portal backup plus a forum backup.

### It is encrypted, and the passphrase is not stored

A backup is every member's address and every credential in one file, so it is
only ever written encrypted: AES-256-GCM, with the key derived (scrypt) from a
passphrase chosen when the backup is made. The passphrase is not kept anywhere.
**Without it the backup cannot be restored, by anyone.** Keep it somewhere safe
and apart from the file.

A wrong passphrase, a file cut short or a file altered in any way is refused
before anything is changed.

### Making one

**Settings → Maintenance → Backup & Restore** (super admins only). Enter the
passphrase twice and press **Back up**; the card shows each step as it runs,
then checks the finished file by reading it back completely. The newest five
are kept in `storage/backups` for download; older ones are removed when a new
one is made. Where backups should live for good — Azure storage, a schedule —
is decided once this has proven itself.

From a shell, the same thing:

```bash
sudo -u jaeronautics env PYTHONPATH=/var/www/jaeronautics \
     /var/www/jaeronautics/.venv/bin/flask --app aeronautics_members.app:create_app create-backup
```

### Restoring

Copy the file to the server and run the installer with it:

```bash
sudo ./install.sh --restore /path/to/portal-backup-20261001-101500.jabackup
```

- **On a new server** it installs first and then restores. It does not ask
  for a first admin account: the backup brings its own, and one made now would
  be deleted by the restore anyway.
- **On an existing installation** it replaces everything there — every
  account, including any made while installing. The database it replaces is
  kept first, in `/var/backups/jaeronautics/kept-jaeronautics-db-before-restore-….sql.gz`
  (a name the pruning of update backups leaves alone); if that copy fails,
  nothing is changed and the portal keeps running.

**Uninstalling** (`--mode uninstall`) asks for the domain to be typed (or
`--yes`), and keeps a copy of the database in
`/var/backups/jaeronautics/kept-jaeronautics-db-before-uninstall-….sql.gz`
before dropping it. `--skip-db-backup` goes on without either copy.

It asks for the passphrase (`--passphrase-file FILE` for a run without a
terminal), stops the portal, restores the database, files and `.env` values,
and starts it again.

**Versions.** A backup from an older portal version is rebuilt at its own
database version and then upgraded, exactly as an update would. A backup from
a *newer* version than the installation is refused — update the installation
first.

### After a restore: background jobs are paused

A restored copy holds the real Stripe keys, the real mail accounts and the real
forum's API key. On a test machine it would otherwise start emailing members
and pushing accounts to the live forum as soon as its timers fired. So after a
restore every background job — email delivery, the forum queue, the nightly
billing and forum checks, log cleanup — stands down, and every admin page says
so.

Sign in with an account from the backup and open **Backup & Restore**. The
card lists the background timers (a timer that fires while paused still checks
in, so this shows they are installed). Tick *This is the server members use*
and press **Resume background jobs**. The card then checks, line by line:

- the database is at the current version;
- Stripe accepts the key (and knows the membership price);
- the forum accepts its API key;
- every mail account can sign in;
- each frequent timer has run since resuming, the daily ones are scheduled;
- the queue that built up while paused drains.

Each line turns from a spinner to a tick — or a red cross with the reason.
**Check again** repeats the checks after fixing something.

Things a person does on a paused copy still happen (a password reset email, a
manual forum resync); the pause covers what the machine does on its own.

### Data protection

A backup keeps people as they were when it was made. Someone who deletes their
account afterwards is still in older backups, and restoring one brings them
back. So keep backups only as long as they are useful, and after restoring an
older one, check the audit log for accounts erased since then.

### Try it before you need it

A backup that has never been restored is a hope, not a backup. Restore one onto
a spare machine once — the Azure move is the natural occasion.

## Rebuilding the Portal Somewhere Else

A full **backup** (above) carries everything, settings included. The settings
export described here is the lighter tool for carrying only the settings.

A fresh install starts with a blank settings page, and filling it in is forty
minutes of copying values that all have to be exactly right and none of which
announce themselves when they are wrong. A missing lecture group is an import
that refuses; a missing Connect secret is a login that silently does not work.

So take them with you:

```bash
# On the machine being replaced.
sudo -u jaeronautics env PYTHONPATH=/var/www/jaeronautics \
     /var/www/jaeronautics/.venv/bin/flask --app aeronautics_members.app:create_app \
     dump-portal-settings --out /var/tmp/portal-settings.json --with-secrets

# On the new one, after install.sh has finished.
sudo -u jaeronautics env PYTHONPATH=/var/www/jaeronautics \
     /var/www/jaeronautics/.venv/bin/flask --app aeronautics_members.app:create_app \
     restore-portal-settings /var/tmp/portal-settings.json --dry-run
```

Somewhere the **application user** can write. These commands run as
`jaeronautics`, which owns very little of the machine and `/root` least of all;
put it in `/var/tmp` and move it afterwards as yourself.

It carries the general, notification, forum and Stripe settings, the
institutional email domains, the mail accounts and the Microsoft 365
connection. It never removes anything:
a setting the file does not mention is left alone, because the file is a record
of one machine rather than a description of every machine.

**`--with-secrets` makes the file a password list.** The Stripe secret key, the
Stripe webhook secret, the Discourse API key, the Connect secret, every SMTP
password and the Microsoft 365 certificate's private key, in the clear. It is written `0600` and it is not encrypted, and
anywhere you copy it inherits that: `gpg -c` it before it leaves the machine,
and delete it once the new install has taken it.

Without the flag those values are exported as `<not exported>`, which the
restore skips rather than writing — an empty box says what it is, and
`<not exported>` reads like a key somebody configured. The Microsoft 365
connection then comes without its certificate: the new machine makes one
(Settings › Email) and it is uploaded to the app registration, as at the start.

### What it deliberately does not carry

**`.env`.** `SECRET_KEY` and the database password belong to the machine rather
than to the configuration, and putting an old database password onto a new
install would break the thing it was restoring. Copy it separately if you want
the old values:

```bash
cp /var/www/jaeronautics/.env /root/portal-env-$(date +%F)
```

That file is the same kind of password list, for the same reasons.

**Stripe secrets typed at the installer's prompts.** The installer writes the
Stripe secret key and webhook secret into `.env`, and the portal reads the
settings page first and `.env` only when the page is empty. A portal whose
Stripe keys were only ever given to the installer therefore exports **no**
Stripe secrets, even with `--with-secrets`, and a fresh install with those
prompts left blank cannot take payments. Enter them on the Billing settings
page instead; from then on they travel with the file. Found on the first
rebuild, 2026-09-25.

**The Discourse API key should not travel either, in the end.** The portal's
own key is bound to `system` and permanent — see §2 of
[forum-content-import.md](forum-content-import.md) — and a new machine is a
good moment to make a new one rather than carry the old one across.

**Members, payments and the audit log.** Those are the database, and the
database dump is how they travel.

### The one that fails silently

`discourse_connect_secret` has to be **identical** on both sides. A fresh
install generates its own, so unless it is restored from the file, it must also
be set in Discourse's site settings. Nothing reports this: logins simply do not
work.

## Where Secrets Live (a recorded decision)

Four third-party secrets are stored as ordinary rows in the `settings` table:
`stripe_secret_key`, `stripe_webhook_secret`, `discourse_api_key` and
`discourse_connect_secret`. SMTP passwords live in `mail_accounts`. The Flask
`SECRET_KEY` and the database password are in `.env` instead.

**The decision: leave them in the database, unencrypted, and protect the copies
instead.** Application-level encryption would need a key, and on a single-server
deployment that key can only live next to the database — on the same disk, read
by the same process. It would raise the effort of a casual look at a backup file
without changing what an attacker who reaches the server can do, which is the
threat that actually matters here.

What the protection rests on, and what must stay true:

- The database user is scoped to this one database, and MariaDB listens on
  localhost (or a private host, for an external database).
- `/var/backups/jaeronautics` is `chmod 700` and root-owned. The database dump
  is gzipped, **not encrypted**, and contains every secret above, as does the
  copied `.env`. **Anywhere you copy a backup inherits that.** Do not put one in
  cloud storage, a shared drive or an email attachment without encrypting it
  first (`gpg -c` is enough).
- Audit entries and admin notifications redact these keys at the point of
  capture (`services/audit.py`), so they do not leak into the log page.
- The mail-account export requires the administrator's password to be re-entered
  and is audited, but the downloaded file contains **cleartext SMTP passwords**.
  Treat that file like a password list; delete it after use.

Revisit this if the database ever moves to managed or shared hosting, if
backups start leaving the machine automatically, or if more than a couple of
people hold administrator accounts. At that point the answer changes to keeping
the secrets in deployment configuration (`.env`, systemd credentials) rather
than in rows that every backup copies.

## Teams

Groups inside the association with their own members and leads -- off until
switched on. What was decided and why is in [teams-plan.md](teams-plan.md);
this is how to use them.

**Setting up** (site admins, Admin → Teams):

1. Switch teams on. While off, members see nothing of them; site admins can
   already open each team's pages to set them up.
2. **New Team**: a name, optionally a forum group, and its fee. It starts by
   approval of the leads and without a size limit; how people join, how many
   it takes and everything the team says about itself -- descriptions,
   picture, logo, question for applicants -- are its leads' (the team's own
   settings), and admins can do the same there.
3. **Give it a lead** on the team's *Roles* page, chosen by name from the
   association's members. A role counts only while its holder is a member of
   the association *and* of the team, so the lead joins the team like anybody
   else.

**A team's About page** (`/teams/<short name>/about`) presents the team to
every signed-in visitor: a cover picture across the top with the logo, name,
short description and a few facts (how many are in it, whether it takes
applications, the fee); below it the "About the team" text -- with light
formatting: headings, bold, lists, links (Markdown, no HTML, no pictures from
elsewhere) -- and up to 8 photos, each opening large with its caption; beside
it the team's rules (see "Legal Texts") and the form to apply or join. The overview shows each team's
short description and leads there. **The team's own page**
(`/teams/<short name>`) is for its members: their membership and who is in the
team, without the texts; anybody else is sent to the About page. The texts,
cover and photos are edited by the team's leads (the team's menu → Team page, with a
preview of the text) and by site admins; uploads are made anew as JPEG on the
server, like members' pictures, and go into backups. Rules are optional and kept by the association as files (see "Legal
Texts"); a team with rules needs them ticked to apply or join, and each
membership keeps when they were accepted and which version. A new version
applies to whoever applies next; members already in are not asked again: they
are emailed when it is published, and their team page says the rules have changed.

**Running a team** (its leads, from the team's side menu: open the team's tile under Teams), in sections:
*Applications* (invite with the meeting details, approve, not accept),
*Members*, *Former members*, *Team page* (descriptions, cover, logo, photos),
*Joining* (by approval or open, the most members, open for applications or
not, the question, whether former members can rejoin without approval and
for how many months; the rules in force, read-only), *Access list* and *Roles*. Each settings section is saved on its own.
Also: notes about a person (not shown to them, but in their data export,
without the author), removing somebody (immediately, with a reason that stays
in the record), and an export of the current members. Leads appoint the
team's **treasurer** and other **leads** from its members -- from the ⋯
beside each member in *Members*, or on *Roles* (who holds which role, and
one line: the person, the role, +) -- and take the roles back (the last
lead only after a second click). Site admins do the same there and may also choose a lead from all of
the association's members, by name -- the first lead of a new team is not in
it yet; the role counts once they have joined.

**Site admins in a team.** A site admin runs a team from the team's own pages
like its leads, and sees one more group in its side menu, *Admin*: the team's
*Details* (name and forum group), its *Fee* and *Archive* -- what needs
Stripe or the forum's admin side, and closing the team. Admin › Teams lists the teams and creates new ones; a row and a
new team open the team's own pages. The old address `/admin/teams/<team>`
forwards there.

**Access list.** Every team has one (the admins' switch went in October
2026). Nothing is sent until the leads set it up or send it by hand. In the
leads' *Access list* section: who receives it, on which days of the
year (`15.10, 15.03`), and whether it goes out by itself on those days. The
leads' page has *Preview and send* for sending it by hand. It marks who is new
since the last list sent and lists who has left since.

**Forum group.** Create the group in Discourse first, then name it in the
team's settings; members are added and removed with each forum sync. It must be
a group of the team's own: everybody not in the team is taken out of it. So
Discourse's own groups (admins, moderators, staff, trust levels) and those the
portal fills otherwise (members, onboarding, lapsed, staff, member kinds) are
refused, and leaving a team never takes somebody out of a group they are in for
another reason. Renaming it later leaves people in the old group -- delete that
one in Discourse.

**A fee** (site admins, in the team's form under *Fee*):

1. In Stripe, create one product for the team (e.g. "Rocket Team fee"), not the
   membership's. Give it the price(s) you may use: a **recurring** one (every 6
   months for two periods a year, yearly for one) and/or a **one-time** one.
2. In the team's form: *Payment* → Subscription or Once per period, the
   matching price ID (`price_...`), and the days the periods start
   (`01.10, 01.03`). Saving checks the price with Stripe; the fee members see
   ("€10.00 every 6 months", "€25.00 per period") is taken from it. Switching
   later is the other mode with the other price -- the product stays.
3. Stripe's webhook endpoint needs the events listed under *Stripe Webhook
   Events*. Everything for teams is marked `purpose: team` and never touches
   the membership.

How it runs: approved (or joining an open team), a person sees *Pay and join*.
They pay the period under way in full, whenever they join. The first payment
makes them a member. *Leave* runs to the end of what is paid (no refund), *Stay
after all* takes it back. Removal by a lead, the association membership ending
and erasure cancel a subscription at once, without refund. For six months
after a membership ended unpaid the person may come back by paying, without
applying. A team that approves its members can also let former members back
without applying for up to 36 months (its *Joining* settings, off by default):
after leaving, not paying or the association membership ending -- not after
being removed by a lead, nor after a later application was turned down. The
later of the two days counts; *Former members* shows it ("Can rejoin until").
See `docs/team-passive-members.md`. Payments are listed in the `payments` table and on the team's Money
page.

- **Subscription**: Stripe charges at each period start; joining in the last 3
  days before one pays for the coming period instead. Receipts and renewal
  emails come from Stripe. A renewal Stripe finally gives up on ends the team
  membership.
- **Once per period**: nothing renews by itself. 14 days before the period ends
  the member is emailed and sees *Pay for next period* on the Teams page;
  paying then continues without a gap. Whoever has not paid leaves on the last
  day, and the leads get one summary. Stripe sends a receipt.

Somebody who cancels their association membership -- on Stripe's billing page,
say -- stays a member to the end of what they paid for. As soon as the portal
hears of it, each of their team memberships is set to end on the same day:
the team subscription stops then without renewing (no refund for time paid
beyond it), and they and the leads are emailed. Taking the cancellation back
lifts it again. Leaving a team on one's own is not touched. The nightly job
does the same for anything a webhook missed.

A new price applies to people joining at once, and running subscriptions
move to it from their next renewal, their holders emailed two weeks before;
see *Changing a Fee*. A different interval is refused while subscriptions run.

Changing how a team charges while it has members -- something set up once
and seldom touched -- is handled rather than refused:

- **Free from now on**: every running subscription stops at the end of what
  is paid, and those members stay in the team, for free; they are emailed.
  Approved people not yet paying are members at once.
- **Charging from now on**: members already in stay free until the next period
  starts, are emailed, and see *Pay to stay* (nothing is charged before the
  period starts). Whoever has not paid by then leaves, and may come back by
  paying within six months. Members whose subscription from an earlier paying
  time is still running out simply carry on with it (moved to the new price
  from their next renewal) and are emailed that.
- **Any change of fee or way of paying** closes payment pages still open at
  the old one; the next *Pay* opens one at the new. The members are locked
  while Stripe is told, so the webhooks that causes find the new way of paying
  rather than taking it for somebody leaving; if Stripe fails half-way, what
  was changed there is changed back and nothing is saved.
- **The period dates** cannot change while subscriptions run on them: switch
  to free, let them run out, then set the new dates.
- **Archiving a team, or switching teams off**, is refused while anybody still
  pays -- a subscription, a period paid once not yet over, a payment on its
  way: switch the team to free first. Archiving also asks for the team's name
  to be typed, and ends the applications under way (open payment pages are
  closed, the applicants emailed). Switching teams off is also refused while
  approved applicants could still pay: reject them, or wait until their
  approval lapses.

**New members** are pointed to the Teams page, not asked at signup: a team can
only be joined once the association membership is active. The welcome email,
the page after paying and the account page (for members in no team yet) carry
the link while teams are switched on.

**Leaving** is a page of its own: what it means (until when, no refund, the
forum group and access list, applying again to come back), an optional message
to the leads, and a box to tick.

**Every night** (with `reconcile-billing`), each step on its own so one that
fails does not stop the others: team memberships follow a cancelled
association membership, those of people no longer in the association end,
approvals for a team that charges lapse when unpaid after 14 days (not while a
SEPA debit is on its way, unless that has gone on for 45 days), renewal
reminders go out, memberships whose leaving day has passed, or that are unpaid
for more than 35 days, end in case Stripe's word never arrived (paid once per
period by SEPA debit at the last moment: up to 14 days while the money is on
its way), and access lists due that day go out.

**Unfinished signups** (also every night): a signup never paid for is removed
90 days after the signup or the last attempt to pay, completely -- account,
profile and its log and email records -- since nothing has to be kept for it.
The person is emailed 7 days before, and removal waits until that email has
been out 7 days. Only bare signups: if any row in any table points at the
account other than its own log, email and background-task rows -- a role, a
team, a forum account, a picture, a change request, a membership period, a
payment -- or it has a Stripe subscription, it is left alone. That is read
from the schema, so a table added later keeps such signups rather than
breaking the delete. One log entry records how many went. Run by hand with
`flask cleanup-pending-signups`.

**Money** (Teams → Money, or the button on the management page). What the
team's members paid and what it sold for credit, less refunds and lost
chargebacks, and less Stripe's fees where the teams carry them (above), each
line shown under *How it adds up*; what was transferred to the team, and what
is still open, also by the period it paid for, with a CSV export. Seen by the
team's leads and its **treasurer** (a team role, given like the lead role, that
sees the money but not the people), and by the association's **Treasurer**
and site admins for every team (Admin → Money), also archived ones.

- **Bank details**: the team's leads and treasurer, the association's
  Treasurer and site admins can set them. The IBAN is checked by its check
  digits. Every change is in the log with before and after, and the
  association's Treasurer is emailed when somebody else made it.
- **Transferring**: the association's Treasurer (or an admin) opens Admin →
  Money → the team, scans the GiroCode with the banking app -- it fills in
  account, amount and reference as they stand in the form, the whole open
  amount unless changed -- sends it, then *Mark as transferred* and confirms.
  A transfer is recorded with the account it went to and cannot exceed what
  is open. The dashboard shows the Treasurer how many teams are owed money,
  how much in all, and which of them have no bank details yet.

**Before teams charge on the live portal** -- things only Stripe's dashboard
can show:

1. *Settings → Billing → Customer portal*: members reach it from their
   account, and it shows their team subscriptions too. Leave *Customers can
   switch plans* **off** (or list only the membership's product there):
   otherwise somebody could move their membership to a team's price or back.
   Cancelling there is fine; the portal treats it as leaving.
2. The webhook endpoint has the events under *Stripe Webhook Events* (13).
3. In **test mode, with a test clock**, run one team through a whole year
   before charging real money: join, a renewal, a failed SEPA debit, leaving,
   and cancelling the association membership in a month before the team's
   next renewal. That last one is where the team period and the calendar year
   meet: the team subscription is set to stop on the association's last day;
   check what Stripe bills at the renewal in between.

**The association's money** (Admin → Money → *On Stripe*; site admins and
the Treasurer), from the portal's **copy of Stripe's book**
(`services/stripe_books.py`, table `stripe_bookings`): every balance
transaction -- payment, refund, bounced debit, chargeback, Stripe's own fee,
transfer to the bank -- sorted by what it was for (membership, team, credit,
other: the webshop and events). Stripe never changes a booking's amounts, so
the copy is only added to.

- **Fetched** right after every Stripe webhook that changes the book (one
  queued item, `stripe_books`, started at once -- several webhooks make one
  fetch), at least hourly by the external-work worker, and on *Fetch from
  Stripe now*. Each fetch asks for what is new since the last, with three
  days' overlap; the very first reads the whole book, in the background.
  The copy's sum is compared with what Stripe says it holds -- available,
  incoming, and the Issuing balance (money moved there is a booking too);
  the page says whether they match, and shows a failed fetch's reason. When
  they do not, `flask stripe-books-explain` reads the whole book once more
  (read-only) and lists Stripe's balance by part, the bookings by type, and
  any booking only one side has.
- **The overview**, for any period, at once: received, bounced, refunded,
  taken back, Stripe's fees and net, per product; Stripe's own fees and
  transfers to the bank; on the last day what was in Stripe, of which the
  teams' (still to be transferred) and members' credit topped up through
  Stripe, and the association's own -- the rest. Credit handed over in cash
  is said separately: it is not in Stripe.
- **The check** (`services/money_checks.py`) runs after every fetch, on the
  copy, asking Stripe nothing: every team fee and credit top-up in Stripe is
  the portal's record with the same amount and refunds, and the other way
  round; every membership payment paid an invoice the portal counts as a
  period, and every period counted as paid was paid; what Stripe took back
  the portal took off too. Each difference is listed with its reference to
  look up in Stripe, kept (`money_differences`) until a check no longer
  finds it, then shown as resolved for 30 days and forgotten after a year
  (nightly). Emailed once each after it has lasted an hour, unless switched
  off. Read-only: it changes nothing in the portal's records.
- **A SEPA debit not cleared yet** is in Stripe's book from the day it is
  announced, but the portal records a team fee or a membership period paid
  by it only once it has cleared, days later. So such a booking is marked
  *pending* (its charge is `pending` in Stripe), each fetch asks Stripe
  about every pending one again -- the webhook of the debit clearing starts
  a fetch -- and the check waits for it: no difference while it is pending,
  nor when it failed and Stripe handed the money back. (2026-10-13: a team
  fee paid by SEPA was listed as "Paid in Stripe, missing in the portal"
  while its debit was still on its way.)

**How payments are built.** `services/payments.py` is the one place that talks
to Stripe for anything sold: the connection, the person's Stripe customer (one
per person, shared by the membership and every team), opening a Checkout
without opening two, cancelling, and handing each webhook event to the handler
registered for its `purpose`. The membership keeps its own rules in
`services/billing.py`; teams have theirs in `services/team_payments.py`.
Something new -- a balance for the coffee machine -- gets a purpose and a
handler of its own.

## Roles and Permissions

**Access is decided by capability, never by role name.** A route says what it
does — `@requires(Permission.SYSTEM_UPDATE)` — and `permissions.py` alone says
which roles carry that. Templates ask the same question:
`current_user.can('logs.view')`.

That indirection is the point. Checking roles at each call site works until a
second kind of privileged user appears: adding a forum moderator would mean
finding every route a moderator should reach and editing its check, which is
exactly the kind of sweep that gets one route wrong and nobody notices for a
year.

`ROLE_PERMISSIONS` holds the roles -- named groups of permissions, live
templates (`docs/permissions-plan.md`):

| Capability | Auditor | Treasurer | Admin | Super Admin |
|---|---|---|---|---|
| `admin.access` — open the admin workspace | yes | yes | yes | yes |
| `teams.money.view`, `credit.view` — see every team's money, the credit | yes | yes | yes | yes |
| `teams.money`, `credit.manage` — transfers, bank details, bookings | no | yes | yes | yes |
| `accounts.view`, `accounts.billing`, `accounts.privacy` | no | no | yes | yes |
| `approvals.review`, `forum.moderate`, `logs.view` | no | no | yes | yes |
| `messages.answer` — contact messages, and their emails | no | no | yes | yes |
| `notifications.manage` — test email, undelivered queue | no | no | yes | yes |
| `settings.general`, `teams.manage`, `legal.texts`, `legal.publish` | no | no | yes | yes |
| `roles.manage` — grant permissions, those one holds | no | no | yes | yes |
| `settings.credentials` — Stripe/Discourse keys, mail accounts | no | no | no | yes |
| `system.update`, `system.backup` — versions, backups | no | no | no | yes |

(Not every permission is in the table; `permissions.py` has them all, each
with its label and its area on the *Access* tab: `PERMISSION_LABELS`,
`PERMISSION_AREAS`.)

There is **no role implication**: `superadmin` is not "admin plus extra" by
inheritance, its bundle is simply **every permission** (`ALL_PERMISSIONS`),
those added later too.

### A person: roles plus exceptions

A person holds roles, and **exceptions** -- permissions added, permissions
taken away (`user_permissions`, `UserPermission`). What they may do is
`effective_permissions(roles, added, taken)`: the roles' permissions, plus
what is added, less what is taken away. A permission added to a role later
reaches everyone holding the role at once, because nothing is copied into the
person. A super admin takes no exceptions: whoever can install an update and
download a backup could undo any restriction anyway.

**A permission brings what it needs** (`NEEDS`): every admin permission needs
`admin.access`, every changing one its seeing one (`teams.money` needs
`teams.money.view`; `legal.publish` needs `legal.texts`). Ticked together,
gone together: `with_needs` adds what is missing, and `without_unmet` drops a
permission whose needs were taken away, so no account holds a permission it
cannot reach.

**Who holds a permission** is `access.holders(permission)` -- every account
with a role or an added permission, asked through `user.can`. Recipients of
emails (contact messages, legal texts, money checks) come from there, never
from a role's name.

### Changing an account's roles

One form on the account page, one endpoint: **the whole set is posted**, and
`services/access.py` works out the difference. There is no grant-this and
revoke-that per role, because the guards that matter are about the *resulting*
state — is anybody left who can install an update — and a per-role endpoint has
to re-derive that each time, in each of its copies. It also means a role added
to the table is assignable with no new route and no new button.

The account list is read-only for roles, deliberately: deciding from a list
means deciding without seeing what else the account holds or who else could do
the job.

**A role another ticked role already covers is not stored separately.** Ticking
Admin as well as Super Admin describes the same account as Super Admin alone,
because the second bundle contains the first — so offering both as distinct
states asks a question with no answer. `minimal_roles()` drops the covered one,
the form marks it *included in Super Admin*, and saving says so rather than
dropping it silently. Roles that merely overlap, such as a moderator and a
treasurer, both survive; only genuine containment is collapsed.

**Several roles can be held at once**; the account holds what they give
together. Below the roles the page lists every permission with what the
account **can currently do** ticked, because that is the question a role list
is really being asked, and it is what makes an unticked Admin box on a Super
Admin unalarming. Ticking a role shows at once what it gives, so the roles
carry no list of their own (dropped 2026-11-19: "if you check one of the roles
above, then you can already see this down below").

**Compared with Stripe's team-role dialog**, which is the closest widely used
model: checkboxes, plain-language descriptions, what a role gives shown,
"only a super administrator can grant this role" and "the account creator gets it
automatically" all match. Two things there are deliberately not copied —
grouped, collapsed role categories with a search box, which earn their keep at
Stripe's dozen-plus groups and are chrome around one decision at two; and the
two-day cooling-off on sensitive actions after a role change, an
account-takeover brake that at this scale would mostly lock the one
administrator out of the update button.

One thing differs on purpose. Stripe lets Super Administrator and Administrator
both be ticked and explains the union with a banner; this collapses the
redundant one instead. Stripe's roles are largely orthogonal, so containment is
the exception there and collapsing would look like a bug; here containment is
currently the only relationship between the two roles, which is precisely why
the redundant state was confusing. The union banner is borrowed regardless,
since a list of checkboxes otherwise leaves that rule to be inferred.

The *Access* tab also lists **every permission, as rows with levels, by
area** (`PERMISSION_ROWS`): "None · View · Manage", "None · Install". A role
sets its levels, each row can then be set higher or lower, or a level given
without a role. A row's levels are cumulative; what a level needs of other
rows comes from `NEEDS` (`needs_by_level`). The page posts the roles and the
permissions of the levels chosen; the service works out the exceptions
(`describe_role_change`). A page that posts roles only keeps the exceptions
as they are. A new permission goes on a row -- a level of its own, or a new
row -- and `tests/test_permissions.py` fails until it does.

The refusals, all enforced in the service so they hold however the change
arrives:

- **Only within what one holds** (`roles.manage`, *Grant permissions*, in the
  admin role): whoever grants gives or takes only permissions they hold
  themselves, and only for an account that holds no more than they do
  (`covers`). An account holding more is out of their reach altogether -- its
  access, its address, its switch, its erasure. So an admin never touches a
  super admin.
- **Super admin only by a super admin**, made or unmade.
- **Not your own account.** Removing your own last privileged role locks you
  out, and a confirmation dialog is not where that should be discovered.
- **Not the last holder of a protected capability.** `PROTECTED_PERMISSIONS`
  names what must never reach zero holders — administering the site, installing
  an update, granting access — and the check counts what would remain *after*
  the change, ignoring erased accounts, which cannot sign in to do anything.
- **Not an erased account.**

### A team's permissions per member

The same within a team (`services/teams.py`): lead and treasurer are the
team's presets (`TEAM_ROLE_PERMISSIONS`), and a member's permissions there are
their roles' plus exceptions (`team_member_permissions`), counting while they
are in the team and the association. Whoever holds `team.permissions` there --
the leads -- changes a member's on the member's page, within what they hold in
the team, for somebody who holds no more there. `TEAM_NEEDS` couples them as
`NEEDS` does: deciding about people needs seeing them, the bank details the
money. A role given or taken drops the exceptions it made pointless.
Appointing or dismissing a lead or treasurer follows the same rule: only a
role whose permissions one holds oneself, and only from somebody who holds no
more there -- a member given *Appoint leads* alone does not make themselves
a lead.

### Two surfaces that are not routes

Most access is decided by `@requires(...)`, but two places choose by capability
without being a route, and both were missed in the first pass:

- **Who receives the admin digests.** `get_admin_recipient_emails()` selected
  `Role.slug == "admin"`, so an account holding super admin without the admin
  row beside it silently stopped being told about errors and review tasks. Each
  kind now goes to whoever holds the permission of the page that shows the same
  (`permission_for_event`: review tasks to `approvals.review`, a team payment
  to `teams.money`, a server error or an unmapped kind to the super admins),
  asked person by person; each person's digest holds only their kinds. There
  is no permission for being emailed (2026-11-20).
- **Where signing in lands you.** `get_member_portal_target()` asked the same
  literal, sending a super-admin-only account to the member page.

Both are covered by tests that use a role which is not called "admin", since a
test with an admin in it would have passed against the old code.

### Adding a role

Add an entry to `ROLE_PERMISSIONS`, grant it, done — no route, template or
decorator changes. `seed_default_roles()` creates the row from that table on the
next start. A moderator would be:

```python
"moderator": frozenset({Permission.ADMIN_ACCESS, Permission.FORUM_MODERATE}),
```

`tests/test_roles.py::TestAddingARoleNeedsNoOtherChange` does exactly this and
then checks the claim rather than asserting it: the row appears, the holder
reaches `/admin/reviews`, is bounced from settings, logs and updates, counts
towards the capabilities it carries, is offered only the navigation it can use —
and no file outside `permissions.py` mentions the role at all.

Navigation, dashboard cards, settings tabs and the account-list buttons are
keyed on the same capability the page behind them requires, so a partial role
sees a coherent interface instead of links that bounce it. Hiding is a
convenience; `requires(...)` is what decides.

The account directory's role filter asks the same question. Filtering on
`Role.slug == "admin"` would file an account holding only a newer role under
"Member Only" and would need editing for every role added, so it filters on
`roles_with(Permission.ADMIN_ACCESS)` and builds its dropdown from the table.

### Where the first super admin comes from

The awkward question when splitting a privilege out of an existing role, with
three answers:

- **An installation that already exists.** Migration `f2b6a90c1d73` grants the
  role to every current administrator. That is not an escalation — those
  accounts could already press the update button — and skipping it would be a
  silent *demotion* locking the site out of its own update mechanism, which is
  how the fix would have had to arrive. Erased accounts are skipped.
- **A fresh installation.** No administrators exist when the migration runs, so
  nothing is granted. `create-admin`, which `install.sh` calls, takes the role
  when nobody can yet install an update; the first account created is one.
  `--superadmin` / `--no-superadmin` force it either way.
- **Recovery**, when the last one leaves or erases their account:

  ```bash
  sudo -u jaeronautics /var/www/jaeronautics/.venv/bin/flask \
    --app aeronautics_members.app:create_app grant-superadmin someone@example.com
  ```

  It needs a shell on the server, which is the right bar — anyone with one can
  already read this database and change this code.

### Not locking everybody out

The guards count **capability holders, not superadmins**, so a future role
carrying `system.update` starts counting towards "somebody can still install an
update" without the guards being touched. `PROTECTED_PERMISSIONS` names the
capabilities that must never reach zero holders.

Concretely: an account cannot strip its own role from the interface, the last
account that can install an update cannot be erased (`last_superadmin` blocker),
and revoking *admin* from a super admin removes both roles, since removing one
row would otherwise leave the access untouched.

## What a `member` row means

**A membership this system administers.** Somebody who pays, can be reached,
and renews. That is the definition the whole schema hangs off, and it is
narrower than "member of the association".

The people carried over from the old forum *are* association members. They
joined years ago, nobody formally ended it, and technically they still are —
which is why the website says roughly seven hundred members and is not lying.
They have no `member` row all the same, and not because they are not members:

* There is no live relationship to administer. Nobody collects from them,
  nothing renews, and **they cannot be contacted at all** — no private address
  was ever kept, so a general assembly invitation cannot reach them. Their
  university addresses are dead except for the ones still studying, which is
  exactly the group the forum claim reconnects.
* The record does not exist to write down. The old forum kept a username, a
  university address and a year group; never a name, a postal address or a
  phone number. Of the ten fields `member` requires, the import supplies none.

So the counts on the dashboard are deliberately **software counts, not
association counts**, and the archive is shown beside them rather than added
to them. Every number an admin acts on — how many are active, how many are
overdue, who to email — should mean "relationships this system manages", and a
combined figure would be quotable in public and useless for every decision
made from that page.

Screens avoid claiming either way about the rest. An imported row reads *Old
forum*, and the account page says the membership is **not recorded** rather
than absent, because "no membership" would be false about people the
association still counts.

If somebody eventually decides those memberships should be formally ended, or
reconstructed by asking people for their details, that is a board decision and
a data-entry job — not a schema change. The rows are ready for either.

## Account status vs membership status

Two states, deliberately separate, because they answer different questions and
are allowed to disagree:

| | Question | Where | Reversible |
| --- | --- | --- | --- |
| **Membership** | Have they paid, are they covered? | `Member.is_active`, the period ledger | by paying |
| **Account** | May they sign in and use the forum? | `User.disabled_at` | by an admin |
| **Erased** | Is the person gone from the record? | `User.deleted_at` | **no** |

Both directions occur. Somebody paid up for the year can be barred from signing
in. An account in good standing can sit here with no membership yet, or a
lapsed one. Until this existed the only way to stop somebody was to erase them,
which is irreversible and destroys the record you would want to keep if you
were suspending rather than deleting.

**Disabling never touches the membership.** Not the subscription, not the
ledger, not the end date — barring somebody is not a refund, and suspending a
person by cancelling what they paid for would be a different act with different
consequences. `User.account_status` and `Member.is_active` are shown as two
rows on the account page and two columns in the directory so they can never be
read as one thing.

What it does do:

* `load_user` returns None, so **open sessions end at the next request**. An
  account is usually switched off because somebody should stop using it now.
* Login is refused with a message that says so, rather than "invalid email or
  password" — the credentials were right, and sending them into a password
  reset that cannot help is worse than useless.
* `get_desired_state` returns inactive, so the **forum syncs them out**.
  Discourse holds its own group memberships; barring somebody here would
  otherwise mean nothing there and they would carry on posting.

The guards match the role editor's, because switching an account off removes
its access as surely as taking the role away: not your own account, and not the
last holder of a protected capability. `_active_holders_excluding` ignores
disabled accounts for the same reason — a switched-off admin is not cover, and
counting them would let the last working one be disabled after them.

The reason and who did it are recorded. "Disabled, and nobody remembers why" is
the state to avoid, and reactivating clears both rather than leaving a stale
reason attached to a working account.

## Member categories

Membership is not only for students, and never was — the statutes allow it.
`member.member_category` records which kind, and everything about the
categories lives in `aeronautics_members/member_categories.py`: the list, the
labels, the descriptions, and which categories are asked for a year group.

| Category | Year group | Who |
| --- | --- | --- |
| `student` | required | Currently studying at FH Joanneum |
| `alumni` | offered, optional | Studied here and is still a member |
| `staff` | not asked | Works at the institute, e.g. a lecturer |
| `partner` | not asked | Joined on behalf of a company |
| `honorary` | not asked | Appointed by the association |

**The year group cannot stand in for the category.** An alumnus has one, and so
may a lecturer who studied here, so the two say different things about a
person. An earlier version of this tried to derive "is a student" from whether
a year group was present; it works only while there are exactly two kinds of
member, and it broke the moment alumni existed. `Member.is_student` reads the
category.

Alumni are *offered* the year group but not required to give one: somebody who
studied here in 2006 may genuinely not know their cohort, and refusing their
membership over a label nobody needs would be absurd.

**Adding a category** is an edit to `member_categories.py` plus a migration
only if existing rows need re-pointing. The forms, the show/hide behaviour and
the admin screens all read from that module — the browser gets the rule from
`GET /api/v1/forms/options` (`api/form_options.py`), so the front end never
restates it. `tests/test_member_categories.py` fails if a new category is
added without a label, a description or a year group rule.

**Nothing about money is in there.** Every category pays the same annual fee
today, and there is one `stripe_price_id` for everyone. If alumni are ever
charged differently, `member_category` is what the billing code would key off,
and the work is in `services/billing.py` — a price per category, plus deciding
what happens when somebody's category changes mid-period.

**Changing category is an identity change**, so it goes through the existing
request-and-approve flow rather than being self-service: `member_category` is
in `IDENTITY_MEMBER_FIELDS`, which is what puts it in the audit snapshot and
the approval screen.

## The two email addresses

Members give two, and they do different jobs. Confusing them is easy and was
the cause of a real bug, so:

| | `email_private` | `email_work` |
| --- | --- | --- |
| Login | yes (`users.email` mirrors it) | never |
| Portal mail | all of it | only its own confirmation |
| Confirmed | `users.email_verified_at` | `member.email_work_verified_at` |
| Required | always | students only |
| Domain checked | no | students only |

**`email_private` outlives the membership.** It is how the association reaches
somebody after they graduate, which is exactly when the other address stops
working — so it must not be a university one, and the signup form says so.

**`email_work` is evidence, not a contact.** For a student, a live address on
an allowed domain is the only thing here that says they study here *now*. It
gets its own confirmation link, sent to that address, because an unconfirmed
address proves nothing at all — anyone can type one.

The allowed domains are an admin setting (`institutional_email_domains`,
Settings → General), read through `services/institutional_email.py`. Subdomains
count; the boundary is checked on a dot so `notfh-joanneum.at` cannot pass as
`fh-joanneum.at`. An empty setting falls back to the built-in list rather than
refusing everybody, because a cleared box must not stop signups.

Which categories must give one, and whose domain is checked, lives in
`member_categories.py` beside the year group rules. Only students, for the same
reason: a partner gives a company address no list could anticipate, and an
alumnus's university address has usually already stopped working.

**The login cannot be an institutional address either.** The same domain list
rejects one in `email_private`, on every form that edits it. That is the one
mistake this form could not otherwise notice — a university address there is
well-formed and simply wrong, and the member finds out the day they graduate
and cannot log in. Rejecting it is also why the signup page carries no hint
text under the email fields: the explanation is the error message, so it
reaches the person who got it wrong instead of the many who did not.

**A confirmation belongs to the address, never to the member.** Changing
`email_work` withdraws it and clears the nonce, in `apply_member_profile`. That
is not tidiness — the forum claim is decided on this flag, so carrying a
confirmation across a change would let somebody confirm an address they can
read, edit the field to another student's, and claim that student's archived
forum account and posts.

### Locked out by a wrong private address

The private address is the login and where password resets go. Mistyped at
signup, or changed to a wrong one, with the password forgotten too, nothing
reaches the person. Two ways back:

- **Forgot password with the confirmed university address:** if the private
  address was never confirmed, the link goes to the university address
  instead (`password_reset_address`). Once in, they correct the private one
  in their profile.
- **An admin corrects it** (account page, *Correct the Private Email
  Address*; `approvals.review`, and for an account holding any permission
  `roles.manage` and all of its permissions). Whoever reads the new address
  can sign in, so only once you
  know who is asking. The new address has to be confirmed like any other, the
  old one is emailed if it was ever confirmed, Stripe's customer and the forum
  get the new address, and the change is in the audit log with both.

### Sessions end when the password or the login changes

Each session holds the account's id and, beside it, the account's
`session_generation` at signing in (`_session_generation`); `load_user` turns
away a session whose generation is not the account's. The generation goes up
when a password replaces another (changed, reset by link, set by the
`create-admin` command) and when the private address changes (by the member
or an admin) -- so whoever had a session before is out at their next request.
The browser that made the change is signed in again and goes on
(`api/account.py`). Sessions from before generations existed hold none, which
is generation 0: they work until the first change.

The id stays the plain number on purpose: should the update that brought
generations be rolled back, the older code still reads every session. It does
not check the generation, though, so for as long as that older code runs,
sessions ended before the rollback work again. Every later rollback point
knows generations.

Changing either email address in the profile asks for the current password
(both sign in once confirmed; wrong guesses count against
`RATELIMIT_PASSWORD_CHANGE`), and a new private address emails the old one,
if it was ever confirmed. So a borrowed or stolen session is not enough to
take an account over with "Forgot password".

## Planned: Archival Forum Accounts (not built)

Roughly 500–600 people have used the forum over the last decade. The intention
is to bring them into this system as a record of who posted what, showing name,
year group and avatar — not as members. **Decisions taken, so the design is not
re-argued from scratch:**

- **The posts stay in Discourse.** Content is migrated with Discourse's own
  tooling into the new instance; this database gains a person record per old
  user, linked through `ForumAccount`. No post ever lands in these tables.
- **An account is claimable.** If a former student returns they take over their
  existing record rather than getting a second one, so their old posts stay
  attributed to them. Expected to be rare; the point is not to foreclose it.

### It is not a role

Roles here are capability bundles, and an archival account has no capabilities.
An `"alumni"` entry in `ROLE_PERMISSIONS` would be an empty set that shows up as
a grantable checkbox in the role editor and says nothing true. This is a
*status* — the same axis as `deleted_at`, a fact about the person's relationship
to the association rather than about what they may do. Keep it off the
permission table.

### What is already safe

- No roles means `can()` is false for everything, so no route, tab or button
  opens.
- `get_admin_recipient_emails()` selects holders of a permission, so archival
  accounts (no roles, no permissions) are never mailed a digest.
- `check_password` returns `False` when `password_hash` is `NULL`, so a
  passwordless row cannot be signed into directly.

### What would have to change

- **Every count.** `get_admin_dashboard_metrics()` and `get_membership_summary()`
  now exclude erased rows through a `present` filter; archival rows need the same
  treatment or *Linked Members* reads 613 beside *Active Memberships* 9. The
  filter is the pattern to copy — one marker column, excluded everywhere.
- **The account directory.** 50 per page becomes 13 pages, and "Member Only"
  fills with people who are not members. Needs its own filter value and probably
  a default that hides them.
- **The nightly clean-up of unfinished signups** removes bare `pending_checkout`
  members after 90 days (with a notice 7 days before). An import that sets that
  status by accident would have its rows emailed and removed. Give archival
  rows a status of their own.

### Identity: what actually names a person

`User.id`. It is what Discourse knows people by — `build_sso_payload` sends
`"external_id": str(user.id)` and `ForumAccount.external_id` stores the same —
and it is what every foreign key in this database points at. Email address and
forum username are mutable attributes with unique constraints; changing either
orphans nothing, because nothing identifies by them.

There is deliberately **no human-facing account number**. Add one only if the
board finds itself needing to quote an account out loud, and note that `user.id`
is sequential: fine in an authenticated admin URL, wrong for a public profile
link, which would advertise how many accounts exist.

### Not "alumni" — two facts, not one label

A status meaning "used to be a student" collides with the truth that such a
person can rejoin and become an active member. The way out is to store no label,
because the two facts are already separate and already available:

- **Can they sign in?** `password_hash IS NULL` says no.
- **Are they a member?** The coverage ledger says.

An imported forum person is simply *no password, no coverage*. Someone who
returns gets a password and a membership — the same row, with nothing to
un-label and no state machine to get wrong. "No membership since 2016" is text
the directory *derives*; it is not a column.

The only thing worth storing is how the row got there (`imported_at` or
similar), which is provenance rather than status, and it is what gates the rule
below.

### Email addresses are history, never identity

The old accounts used university addresses, which are disabled when a student
leaves. Worse, it is not known whether the university reissues an address to a
later student with the same name. If it does, a *current* student could hold the
address of someone who graduated a decade ago.

So an archival account must never be reachable by its recorded address:

- No password reset and no registration may match against one. The front door is
  already shut (`check_password` returns `False` with a `NULL` hash); this is the
  side door.
- **Claiming is administrator-driven.** A returning student is matched to their
  old record by a person who recognises them, from the name, year group and
  forum username. An automatic match on email address *is* the vulnerability,
  not a convenience feature.
- Import the addresses as a historical field or not at all, but do not put them
  in `users.email` where the authentication paths will find them.

Designing it this way makes the reissue question moot, which is the point: the
answer is unknown and does not have to be found out.

### Data protection: a recorded decision

The association considers this forum a shared record of a course community
spanning more than a decade, and treats the alumni listing as part of that.
Nobody has objected in twelve years of the old forum doing the same thing, and
anyone who does object is removed by hand on request — the administrator-side
erasure needs no email confirmation, so it works for an address that stopped
working years ago.

Noted for whoever revisits this: the retention basis is *not* the members' one.
§ 132 BAO covers people who paid, and these people did not. This rests on the
association's own interest in its history plus a standing offer to remove
anyone who asks, which is a weaker footing and worth re-examining if the
archive is ever made public outside the forum, or if photographs are shown
somewhere the subjects would not expect.

## Planned: Forum Access Control (not built)

Blocking one person from the forum, and showing different people different parts
of it — institute staff, for instance, should not necessarily see everything.
Since this portal is the only identity provider, it has to drive that.

**Half of it already exists.** `_build_group_fields()` in `forum_service.py`
turns a desired state into Discourse `add_groups` / `remove_groups`, driven by
the `forum_onboarding_group`, `forum_member_group` and `forum_inactive_group`
settings. Discourse applies category permissions per group. So the boundary is
already where it belongs:

> The portal decides which groups somebody is in. Discourse decides what each
> group can see.

Granular access therefore needs **no new mechanism here** — it needs more groups
and category permissions configured in Discourse. What is missing on this side:

- `get_desired_state()` derives purely from membership, so one person cannot be
  treated differently from another in the same state.
- Three group names, hard-coded as settings.
- No blocked state.

The shape to build is a `FORUM_PROFILES` table mapping a profile name to a set
of Discourse groups — the same shape as `ROLE_PERMISSIONS` — plus a nullable
per-account override, where the membership-derived default applies unless
somebody sets one. Blocking is then a profile with no groups. Institute staff
need no special code: no portal role, no membership, forum profile `staff`.

**Do not put forum groups in `ROLE_PERMISSIONS`.** A portal role says what
somebody may do *here*; a forum profile says what they may see *there*. Same
shape, different meaning. Conflating them means granting forum visibility would
silently imply portal capabilities, which is the exact class of mistake the
permission table exists to prevent. Two tables.

### The portal must survive without it

The launch plan is portal and new forum together, with the fallback of going
live on the portal alone while the old forum keeps running. That fallback is the
`forum_integration_enabled = False` configuration, and
`tests/test_forum_disabled_deployment.py` exercises it against the **real**
`ForumService` rather than a stub: signing in, the account page, saving a
profile, the data export, both forum routes refusing without a 500, every admin
page rendering, the health report staying green, and no forum work piling up in
the outbox with nothing to deliver it to.

## Data Export and Account Deletion

`aeronautics_members/services/privacy.py` implements the two data-protection
rights that need code. Both are self-service, and both have an admin equivalent
for requests that arrive by email or on paper.

**Export** — `/account/data-export`, or
`/admin/accounts/<id>/data-export`. Downloads everything held about one account
as JSON: profile, membership periods and invoice ids, change requests, forum
link, emails sent, and the audit entries about that account. It deliberately
leaves out actions the person took *on other people*, since those entries
describe somebody else.

**Deletion is anonymisation, not `DELETE`.** The personal columns are
overwritten and the rows stay. Two reasons, and both would have to stop applying
before that could change:

- The membership periods and their Stripe invoice ids are an accounting record.
  Under § 132 BAO that has to be kept for seven years, and GDPR Art. 17(3)(b)
  yields to exactly that kind of obligation.
- `membership_periods`, `audit_logs`, notification and email history all
  reference the member and the user. Deleting a user who was ever an
  administrator would take the record of everything they did with it.

Erased rows are marked with `deleted_at` and kept indefinitely; there is no
purge job, by decision rather than by omission.

What erasure does, in order:

1. **Cancels the Stripe subscription first.** If that fails, nothing is erased —
   otherwise Stripe keeps billing yearly against a customer no longer
   identifiable from this database.
2. **Anonymises the Discourse account**, keeping the posts attached to the now
   anonymous user. A forum outage does not block it: the retry goes on the
   outbox as a `forum_anonymise` work item.
3. **Overwrites the profile**, clears the password and nonces (so outstanding
   reset and verification links die), removes all roles, deletes avatar files
   and pending change requests, and clears the payload of queued emails.
4. **Clears the audit snapshots about that person.** Profile approvals store the
   full before/after profile, so leaving them would leave a second copy of
   exactly what was erased. Entries where the person was the *actor* are left
   alone. The erasure's own audit entry carries no before-state, for the same
   reason.

`load_user` returns `None` for an erased account, so sessions issued before the
erasure stop working at the next request rather than at the next login.

**No refunds.** Cancelling stops future invoices; it does not return money.
Members join for a calendar year knowing that, and a refund is a separate
booking and a board decision — so if one is ever warranted, issue it in the
Stripe dashboard before deleting the account. Nothing in this application moves
money.

**Leaving and deleting are two steps, in that order.** A member who only wants
to stop being a member should cancel in the Stripe portal: the membership then
runs to the end of the period they paid for and simply does not renew. Deleting
the account cancels immediately and forfeits the rest of the year. The account
page and the deletion confirmation page both say so, and offer the cancel route,
when there is still paid time to lose. Deletion is not blocked on it.

Administrators are warned but not blocked when deleting a member with an active
subscription — expulsion is a real case. Two things are refused outright,
because they break the system rather than being a judgement call: erasing the
last remaining administrator, and an administrator erasing themselves from the
admin page (they can use their own account page, where the confirmation goes to
their mailbox).

**Stripe is deliberately left alone (a recorded decision).** Erasure cancels the
subscription and stops there. It does not blank the customer's name or email in
Stripe, and it was briefly written to do so before this decision reversed it.
Three reasons:

- It would not work. Stripe copies `customer_name`, `customer_email` and
  `customer_address` onto an invoice when the invoice is finalised and stops
  updating them afterwards, so every invoice keeps the identity whatever is done
  to the customer object. Scrubbing the customer buys a tidy dashboard and the
  appearance of an erasure that did not happen.
- Stripe is the accounting record, and the retention that § 132 BAO requires of
  the association applies to it as much as to the rows here. The seven-year
  obligation that keeps `membership_periods` is the same one that keeps this.
- The erased member row keeps `stripe_customer_id` on purpose. With Stripe
  intact that id is the one remaining path from an anonymous membership period
  back to who paid it — access-controlled to whoever holds the Stripe dashboard,
  not readable from this application. If a payment is disputed years later, that
  is where the answer is.

So the member-facing promise is that *this* system forgets them, and the
deletion confirmation page says plainly that Stripe does not and why. The export
names the Stripe customer id so a member can ask Stripe directly; if the board
does want a customer removed there, delete it in the Stripe dashboard by hand.

There is no deletion hold and no retained identity record: an erasure is final
here, and a member who misbehaves and then deletes leaves anonymous forum posts
and nothing else. That is a choice, not an oversight. If it ever needs
revisiting, the GDPR-shaped answer is Art. 18 restriction — refusing or
suspending a deletion while a dispute is actually open — not keeping everyone's
identity indefinitely against a hypothetical one.

## Cloudflare Email Address Obfuscation

The site sits behind Cloudflare, and the zone has **Email Address Obfuscation**
switched on. Cloudflare rewrites every email address it finds in an HTML
response into `<a href="/cdn-cgi/l/email-protection" class="__cf_email__"
data-cfemail="...">[email&nbsp;protected]</a>` and injects a same-origin script
that decodes it in the browser. The CSP allows that script (`script-src 'self'`,
and it is served from `/cdn-cgi/`), so in a normal browser the addresses do
appear — but the markup is rewritten either way.

In prose that is only untidy. In the audit log it is not: the before/after
snapshots are rendered as JSON in a `<pre>`, and Cloudflare replaces the address
*inside a JSON string literal* with an anchor element, so an administrator
copying a payload out gets broken JSON instead of the record. Those blocks are
therefore wrapped in Cloudflare's own `<!--email_off-->` opt-out markers, which
keeps them verbatim whether or not the zone setting is on.

Downloads are unaffected: the data export is served as `application/json` and
Cloudflare only rewrites `text/html`.

**To turn it off** for the members site — recommended, since every page here is
behind a login and there are no addresses for a scraper to harvest:

- Zone-wide: Cloudflare dashboard → the zone → **Scrape Shield** (newer
  dashboards: **Security → Settings**) → *Email Address Obfuscation* → off.
- Or, to keep it on for the public site, leave the zone setting alone and add a
  **Configuration Rule** matching the members hostname with *Email Obfuscation*
  set to off.

Afterwards a page's HTML should contain no `__cf_email__` and no
`/cdn-cgi/scripts/.../email-decode.min.js`.

## How Often Admins Are Emailed

Admin emails are throttled per kind of event (its `event_type`: "forum sync
failed", "profile picture uploaded", …), not per channel and not per message —
the message names the member, so a hundred members hitting one problem would
otherwise be a hundred "new" errors.

- The **first and second** of a kind go out at once; the second is what shows
  it is coming back.
- After that they are collected into summaries: **errors** after 1 hour, then
  4 hours, then daily; **review items** every 30 minutes. Each summary lists
  everything collected, with counts.
- A kind that has been quiet for 24 hours starts afresh.
- **Review items wait one minute** before any email, so photos uploaded
  together arrive as one email. Errors do not wait.
- However many kinds fire at once, at most **10 admin emails an hour**; what
  does not fit goes into the next.
- A photo or change request undecided for **more than a day** brings a daily
  reminder.

Emails to members are never throttled. The values are in
`aeronautics_members/notification_service.py`; the admin settings page shows
which kinds are currently held back and until when.

## When Queued Emails Stop Moving

A failed welcome email is retried after 15 minutes and again after 24 hours,
then marked `exhausted` and reported as a problem. The retries are driven by the
`jaeronautics-notifications.timer`, which fires every 2 minutes.

The health panel used to show only how many emails were queued, and to warn
only above twenty. That cannot distinguish three emails backing off normally
from three emails nobody is delivering — which is the failure that actually
happens, because it looks like nothing at all. It now also counts emails whose
`next_attempt_at` passed more than an hour ago (many missed runs) and reports
that as a problem naming the timer:

```bash
systemctl status jaeronautics-notifications.timer
systemctl list-timers | grep jaeronautics
```

To run a delivery pass by hand:

```bash
sudo -u jaeronautics /var/www/jaeronautics/.venv/bin/flask \
  --app aeronautics_members.app:create_app deliver-notifications
```

Emails addressed to domains that do not exist — a mistyped address at signup, or
the invented ones used while testing — will never send. They exhaust after a day
and then appear under **Emails that could not be delivered** on the Maintenance
tab, with the recipient, the error and two buttons:

- **Retry** puts the job back at the front of the queue. Delivery re-reads the
  address from the member's profile rather than the one recorded on the job, so
  correct the typo on the profile first and the retry goes to the new address.
- **Dismiss** stops reporting it. The row is cancelled, not deleted: what was
  attempted for a member is part of that account's record and the data export
  reads it.

Nothing prunes these rows — `cleanup-logs` covers audit and notification history
only — so without those buttons a single mistyped address would have left the
health report permanently red with no way to clear it but SQL.

## Translations in Background Jobs

The Babel locale selector reads the request's `Accept-Language`, and Babel calls
it for *every* `_()`. The notification timer, the CLI commands and the webhook
worker have an application context but no request, so a translated string in any
of them raised `Working outside of request context` and took the whole pass down
— reachable, for instance, by turning automatic emails off while a welcome-email
retry was queued. The selector now returns the default locale when there is no
request. Background code may use `_()` freely; it will render in English.

## Dependencies

`requirements.in` lists the packages the application asks for.
`requirements.txt` and `requirements-dev.txt` are compiled from it (the second
from `requirements-dev.in`, which adds the test tools) and list what actually
gets installed: those packages, everything they in turn depend on, each pinned
to an exact version and checked against a recorded SHA-256 hash. `install.sh`
deploys from `requirements.txt` and CI installs `requirements-dev.txt`, so the
versions under test are the versions in production, and a package that has
been tampered with on the index fails the install instead of being deployed.
The front end has the same in `frontend/package-lock.json`.

### Kept current by Dependabot

Pinned versions only move when someone moves them. Nobody has to:

1. **Dependabot** (`.github/dependabot.yml`) proposes the updates as pull
   requests -- a security fix as soon as GitHub knows of it; everything else
   on Mondays, grouped into one pull request each for the Python packages, the
   front end and the actions CI uses, and only releases at least 7 days old (a
   tampered release is usually found and withdrawn within days). It rebuilds
   the locks itself, with hashes, on the Python in `.python-version`.
2. **CI tests it** like any other change: the whole suite, the front end, the
   end-to-end tests.
3. **CI merges it** when everything passed (job `merge-dependabot`): security
   fixes, minor and patch versions, and new versions of the actions CI uses
   (that run used them). It then starts CI on `main` -- a merge made by a
   workflow starts no run itself -- and that run is the one the servers'
   updates wait for (`ci_state` in `install.sh` and
   `services/system_update.py` count it).
4. **The servers** see a new version on Admin › Settings › Updates, as after
   any merge.

What waits for a person:

- **A major version of a package** (Flask 3 to 4, the Stripe library 13 to
  14): they change behaviour on purpose, and tests do not catch all of it.
  The pull request stays open with a note; read the package's release notes
  (what changed, what to do), then merge it by hand.
- **Not offered at all** (`ignore` in `.github/dependabot.yml`): the majors
  of `@types/node` (raised with Node.js) and of `stripe` -- the tests fake
  Stripe, so a green CI says nothing about payments; it is moved by hand
  (`docs/todo.md`, "Stripe's Python package").
- **An update CI failed**: it stays open, red. Usually a newer version that
  needs a change in our code. Dependabot rebases it when `main` moves, which
  runs CI again.

#### What GitHub has to allow

Set once, in the repository's settings on GitHub:

- *Security › Advanced Security* (*Code security* on older pages): Dependabot
  alerts and Dependabot security updates on. Version updates need nothing;
  `.github/dependabot.yml` switches them on.
- *Branches* (or *Rules*), the rule for `main`: CI's checks required -- that
  is what keeps `merge-dependabot` from merging anything untested --, and no
  required approving review, which a workflow cannot give.
- *Actions › General › Workflow permissions*: workflows may ask for more than
  read access (the default allows it).

### Changing them by hand

After changing `requirements.in`, regenerate **both** lock files -- they are
resolved independently, so updating only one lets the shared pins drift
apart -- with Python 3.12, the servers' (`.python-version`):

```sh
pip install pip-tools
pip-compile --generate-hashes --strip-extras --output-file=requirements.txt requirements.in
pip-compile --generate-hashes --strip-extras --output-file=requirements-dev.txt requirements-dev.in
```

Keep the header pip-compile writes: Dependabot reads the command in it to
rebuild the lock the same way. `tests/test_dependency_lock.py` fails if the
locks and `requirements.in` disagree, so a forgotten regeneration shows up as
a red build rather than as a surprise during a deploy.

To take newer versions of the transitive dependencies without changing
anything in `requirements.in`, add `--upgrade` to both commands.

If a locked version cannot be built on a particular machine -- a package with
no wheel for a newer Python, say -- `USE_DEPENDENCY_LOCK=0 ./install.sh` falls
back to `requirements.in`. That install is unpinned and unverified, so treat it
as a way to get unstuck, not as a setting to leave in place.

Until 2026-10 the layout was different: `requirements.txt` was the input and
the locks were `requirements.lock` and `requirements-dev.lock`. `install.sh`
still installs such a checkout -- a rollback to one -- from its
`requirements.lock`.

## The Front End

The new front end (`frontend/`, React and TypeScript; `docs/frontend-plan.md`)
is built by CI, not on the server. Each step of the build needs 650–870 MB of
memory, more than a server with 1 GB has free beside the portal and MariaDB —
and when memory runs out, the kernel may stop the database rather than the
build. So once a commit's tests have passed, CI's `publish-frontend` job
attaches the build to the **Front-end builds** pre-release on GitHub
(tag `frontend-builds`), one file per version of `frontend/`:
`frontend-<tree>.tar.gz`, named by the folder's git tree hash, so a commit that
changes only Python reuses the build before it. The newest 200 are kept.

On every install, update and rollback, `install.sh` downloads the build for the
revision it installs — before anything is stopped:

- **CI still running** (an update straight after a push): it waits, up to 25
  minutes (`FRONTEND_CI_WAIT_MINUTES`), and says so.
- **CI failed** for that commit: the update stops, and the running portal is
  left as it was.
- **CI's result cannot be had** -- GitHub not answering five times in a
  row, a minute apart, or no run at all for the commit after three minutes
  (every push starts one): the update stops too, and says why. A fresh
  install goes on (there is no running portal to protect). It used to go on, so an update got past the check by
  GitHub not answering. To install without CI's result: `--build-locally`
  (below), which asks CI nothing.
- **A rollback** asks CI nothing: it goes back to a version that ran here.
- **Downloaded:** checked to be built from this revision's `frontend/`,
  swapped in whole. The last three downloads stay in
  `/var/cache/jaeronautics/frontend/`, so a rollback finds its own. No
  Node.js and no npm packages are needed on the server.

**Built on the server instead** with `update --build-locally` (or
`install.sh --build-locally`), and when there is nothing to download — the
repository not on GitHub, GitHub out of reach, a build cleaned up long ago.
Then `install.sh` installs Node.js 24 from NodeSource's package repository
(Ubuntu's own is too old) and runs `npm ci` and `npm run build`: with
temporary swap (`/jaeronautics-build.swap`, removed again however the run
ends) when RAM and swap together have less than 2 GB free, at the lowest CPU
and disk priority, and marked as the first process to stop if memory runs
out — not MariaDB or the portal. Slow on a 1 GB server, but safe.

Either way the new build goes into `aeronautics_members/static/app.next/` and
is swapped in whole; the previous build's files stay one more update, so a page
opened before it still loads its scripts. An update that stops on the way
starts the paused background jobs again.

Its JavaScript dependencies are pinned in `frontend/package-lock.json`, with
their hashes, as the Python ones are in the lock files. Working on it,
the API's types and the tests: `frontend/README.md`.

**Security policy.** The portal sets the Content-Security-Policy on every
answer itself (`aeronautics_members/content_security.py`), with a fresh nonce
each time, which the front end's `<style>` tags carry. nginx sets none: a
second, fixed policy would apply as well and block what the first allows --
the pages then look broken (Mantine's blue, rounded buttons, content under
the top bar). It happened once, from an old `conf.d/` file of an earlier
installation that nginx read before the real one. Since then the installer
moves a file of its own from the other place (`conf.d/` or
`sites-available/`) into the update's backups and warns about any other file
naming the domain (`retire_other_nginx_configs`), and System health warns
when a page arrives with two policies, or one without the nonce.

## Linting

Ruff runs the pyflakes checks (real bugs: undefined names, unused imports):

```powershell
ruff check .
```

## Continuous Integration

`.github/workflows/ci.yml` runs on every push and pull request, with the
versions the servers run (Ubuntu 24.04, pinned; Python 3.12; Node.js 24).
Runs on the same commit wait for each other (a push to a branch with a pull
request starts two): the second finds the first one's mark and skips the
tests. The jobs run side by side:

- **tested** -- first, seconds: whether these very files passed CI already
  (below). Only if so are the tests skipped -- if this job itself fails,
  they all run.
- **test** -- `ruff check` and the pytest suite. The tests use SQLite, so CI
  needs no database or other services.
- **frontend** -- whether the API's types are current, the type check, ESLint,
  Prettier, the component tests (Vitest) and the build (`frontend/README.md`).
- **e2e** -- the built front end in Chromium against the real Flask app with
  sample data (Playwright), in three parts on three runners
  (`--shard=1/3` ...). Each part starts its own server on a fresh database,
  so no part sees what another saved; together they are every test once.
  Traces of failed tests are kept for a week. The parts are `e2e (1/3)` …;
  the check the branch rules require, `e2e`, is a job of its own that is
  green only if all three passed (or none ran, the files having passed
  already) -- GitHub counts a skipped required check as passed, so it is
  never skipped.
- **migrations-mariadb** -- every migration on an empty MariaDB 10.11 (Ubuntu
  24.04's, as on the servers), created as `install.sh` creates it, through
  `flask db-init` as an install or update runs them; then once more, with
  nothing to do. The tests use SQLite, which accepts SQL MariaDB refuses
  (`docs/update-safety.md`).
- **installer-mariadb** -- `install.sh`'s own database steps against a real
  MariaDB, in a plain Ubuntu 24.04 container: moving a database
  (`tests/test_install_db_migration.sh`), and an update whose migration fails
  undoing itself (`tests/test_install_update_undo.sh`). Both also run on any
  machine with MariaDB, as root.
- **passed** -- once all of the above passed: leaves the mark (an artifact
  `ci-passed-<tree>`, kept 30 days).
- **publish-frontend** -- on a push, once the tests passed or were skipped
  as passed already: the built front end for the servers, on the Front-end
  builds pre-release (see The Front End). The only job that may write to the
  repository; one that fails does not fail the commit — the installer then
  builds it itself.

**Files tested once.** A run names a commit's files by a hash of all of
them -- of `git ls-tree -r HEAD`, leaving out `docs/` but for the two
documents the portal reads (`microsoft-mail-setup.md`, `device-protocol.md`);
the same files, byte for byte, have the same hash. A run that passes leaves a
mark with it, and a run on the same files finds it and skips the tests --
they would test exactly what was tested. So a commit that only changes the
to-do list, a plan or a note in `docs/` is not tested again (GitHub Actions'
minutes cost money once the month's free ones are used up, 2026-11-18). A
document the portal comes to read belongs in that exception, in
`ci.yml`'s job `tested`.
This is what makes the run on `main` after merging a pull request take about
a minute: the pull request's run tested the files as merged. If `main`
changed in between, the merged files differ and everything runs. Only marks
from runs in this repository count -- not from a fork's pull request -- and
if GitHub cannot be asked, everything runs. A new job that tests belongs in
`passed`'s `needs`.

## Send a Welcome Email Manually

```powershell
flask --app aeronautics_members.app:create_app send-welcome-email "member@example.com"
```
