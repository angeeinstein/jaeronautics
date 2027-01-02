# To do

What is agreed but not built yet. How this list works -- when it is worked
through, how an item is written -- is in `CLAUDE.md` at the repository root.

The last batches built everything that was on the list -- most recently
(2026-10-11) Stripe's book kept in the portal, with every team figure shown
line by line and the credit's top-up fees followed to each sale
(`docs/money-ledger-plan.md`), and forum changes started at once; then
Codex's review comments that still held (`docs/review-fixes.md`, branch
`claude/review-fixes`). What it
was is in their pull requests and in git history (`git log -- docs/todo.md`).
The legal drafts below wait for the board. Cards and sales points
(`docs/cards-plan.md`) are built; the sales point's menu with icons, linking a
card with a reader's QR code, device pairing and firmware updates on
`claude/device-pairing`, with the batch of 2026-10-15 (price lists with their
figures and delete, a device's page slimmer, card or SEPA asked before
Stripe's page), and the batch after it (a sale switching a reader's
outputs, tabs on long pages and an icon in every panel, the firmware file
checked by its chip), attendance with the same cards
(`docs/attendance-plan.md`), answering contact messages from the portal
(`docs/messages-plan.md`), and the batch of 2026-10-16 (Settings › Email
with its tabs, Admin › Attendance always in the menu, a hint under every
email field when a university address looks mistyped), and, with the
security fixes of 2026-10-17, no browser autofill in the Microsoft 365 fields
and the export password; then email through Microsoft 365 with a backup
account (`docs/microsoft-mail-plan.md`, merged 2026-10-18 and in use on the
live portal); the rest of the security review (`claude/audit-fixes`, merged
2026-10-19); and the batch of 2026-10-20 (an answer's email quotes the whole
conversation and a reply is shown without its quote, the side menu's groups
set apart, deleted price-list items folded into one row, what the teams are
owed off the dashboard); and the batch of 2026-11-02
(`claude/update-follow-ups`: cloudflared and the forum's server in the night,
`deploy/server-night.sh`; the forum and *Shell access* on System health; the
update's warning of local changes only for the portal's own files); and the
batch of 2026-11-19 (`claude/small-fixes`: the legal texts' English told the
whole German text, Azure's free tier paced, which service made an English
shown; the installer falling back to `main` from a branch that is gone;
gunicorn without its control socket; a dead Stripe subscription cleared for
good); then permissions per person (`docs/permissions-plan.md`, PR #86); and
the batch of 2026-11-20 (`claude/email-permissions`: emails follow the
permission whose page shows the same; the updates page and the night's update
when the followed branch is gone; DeepL's glossary on a Free account and
Azure's spaces around the glossary's words); then a member's team permissions
in their data export (PR #88); and the batch of 2026-11-22
(`claude/remote-work`: members add remote work in attendance,
`docs/attendance-plan.md`, "Remote work"; the attendance list as blocks on a
phone).

## Open

### Account page: refresh after "billing gone"

- **Added:** 2026-12-29 (from the reviews of PR #108)
- **What:** after *Manage billing* answers that the billing details are gone
  (`billing_gone`), `useBilling` in `frontend/src/pages/account/Membership.tsx`
  only shows the message; the page keeps its old state and button until a
  reload. Refetch the account data on that answer.
- **Why:** stale words on the member's own page; access itself is right.
- **Done from this item (2027-01-01, `claude/paid-until-display`):** a
  renewal Stripe is retrying now reads "Payment being retried" instead of
  "Does not renew".

### Hardening, second batch (agreed 2027-01-02, being built)

On `claude/security-fixes-2`. Agreed with the maintainer:

- **Database isolation:** the connection to MariaDB uses READ COMMITTED, so
  a check made after taking a lock sees what was committed meanwhile (the
  last administrator, a team's free places, a lead dismissed, a transfer
  against what is open). Proven before and after on a local MariaDB.
- **Removing a lead:** *Remove members* refuses a lead of the team --
  "dismiss them as lead first"; always two steps, also for someone holding
  both permissions.
- **The two-step confirm button:** after arming it takes no click for a
  while, **scaled to the weight of the action** (the maintainer: quick for
  what one does often, "for things that you only do a few times, like
  sending out an invitation to the General Assembly or deleting a user
  account ... it really doesn't matter" if it takes longer). Three levels,
  e.g. about 0.6 s (everyday, one's own things), about 2 s (another person
  or money), about 5 s (erasing an account, publishing a legal text, a
  mailing to more than a handful). Disarming scales with it; the button
  shows when it is ready (a fill across it; none when the device asks for
  less motion).
- **Rollback and automatic undo:** the front end installed is the one of
  the version being installed (cache first, then CI's build of that
  version, else built on the server); the installer's test drives the real
  step.
- With it: the Company / Year group rows below, and the items explained to
  the maintainer before building (focus, the 00:00-03:15 test, the page
  after "billing gone").

### Joining: focus on a refused programme and on the terms box

- **Added:** 2027-01-02 (a second opinion on the Mantine 9.9.1 fix in #105)
- **What:** after *Continue* with a refused field, the first refused field
  takes the focus (`MembershipForm.tsx`, the effect on `refusals`, which
  looks for the first `aria-invalid="true"`). Two fields are never marked, so
  the cursor stays on *Continue* when they are the only ones refused:
  - the programme and year (`components/YearGroupPicker.tsx`): its refusal
    is a separate text, the `Radio.Group` gets no `error`;
  - the terms checkbox on the last step: Mantine's `Checkbox` sets no
    `aria-invalid` for an error.
- **Fix:** mark them (`aria-invalid` on the picker's radiogroup while its
  error shows; on the checkbox input), so the same effect finds them. A test
  each in `e2e/join.spec.ts`.
- **Why:** keyboard and screen-reader users land on the problem; the others
  already do.

### E2E: remote work from the team page fails between 00:00 and 03:15

- **Added:** 2027-01-02 (CI of #100, run at 01:01 Vienna time)
- **What:** `frontend/e2e/attendance.spec.ts`, "a member adds remote work from
  the team page …": the entry is added ("Added 1 h 5 min."), but
  `/account/attendance` does not list it; the retry then fails on the
  overlap. It passed at 00:45 and fails before the attendance day turns at
  03:15 -- the same window as the seeded remote work fixed in
  `scripts/visual/snapshot.py` (PR #109). Likely the form's "yesterday"
  (browser calendar day) and the server's attendance day
  (`attendance.day_of`) disagree in that window.
- **Check first:** whether a member would see the same at that hour (their
  entry missing from their own list) -- then it is a bug of the page, not
  only of the test.

### Admin › Account › Membership: no empty "Company" for kinds without one

- **Added:** 2027-01-02 (the maintainer, on the live site: a student's tab
  shows "Company –", which "doesn't make sense for a student membership
  type")
- **What:** `frontend/src/pages/admin/account/MembershipTab.tsx` always lists
  *Year group* and *Company* (`membership.year_group`,
  `membership.company_name`). Show each only where it applies: when the
  member's kind asks for it (the kinds' `company_name` / `year_group`
  settings, the same the join form uses) or when a value is stored (a
  member who changed kind keeps it visible).
- **Decided:** a student has no company in this portal; the kinds decide,
  nothing specific to this association.

### Automatic backups (near future, not yet scheduled)

- **Added:** 2027-01-02 (the maintainer: "build automatic backups, because
  currently they are only manual")
- **What:** backups made on a schedule, not only from *Settings › Backup and
  restore* (`services/backup.py`, `create_backup`; kept in `BACKUP_DIR`,
  by default `storage/backups`).
- **Open questions, to settle before building:**
  - **The passphrase.** Today it is stored nowhere, so only a person can
    make a backup. Unattended needs a key the server holds -- best a public
    key (the server encrypts, only the private key kept offline decrypts),
    so a copy of the server alone cannot open its backups.
  - **Where to.** A backup on the same server is lost with the server: a
    copy elsewhere (object storage, another machine, a mailbox?).
  - **How often and how many kept** (e.g. nightly, 7 daily + 4 weekly +
    12 monthly), and the disk space that takes.
  - **Telling someone** when one fails or none was made for too long
    (System health, an email to the admins).
- **Why:** a lost or broken server should not cost more than a day.

### Team money: correct or delete a recorded transfer

- **Added:** 2027-01-02 (the maintainer: "something that we should fix",
  put on the list rather than into the hardening batch)
- **What:** a transfer to a team, once recorded (`services/team_money.py`,
  `record_payout`: amount, date, reference, the team's bank account then),
  can be neither corrected nor deleted. A typo (150 € for 15 €) stays, and
  the team's *open* amount (collected minus transferred) is wrong for good.
- **Proposal:** correct amount, date and reference; delete with a reason.
  Only for whoever may record transfers; each with an audit log entry (old
  and new values), so the history stays traceable. A correction must still
  not take more than is open (under the team's lock, as recording does).
- **Where:** the team's money page (*Teams › manage › Money*) and the
  admin's view of it.

### Team fee by SEPA that clears after the team membership ended: check once

- **Added:** 2026-12-29
- **What:** on the test server, one Stripe event failed three times and was
  never recorded: `checkout.session.async_payment_succeeded` for a team fee,
  5 October 2026, 07:54 UTC ("Team payment event failed; deliver it again").
  That morning Oprah Donaldson's account had two *Test Mitgliedschaft TDT*
  subscriptions created and cancelled within minutes, the second at 07:54 --
  so most likely a SEPA debit cleared for a team membership that had just
  ended. Stripe keeps full event data only 30 days and the server's log was
  gone, so the error itself is not known.
- **Today's code** (`services/team_payments.py`, `_one_time_paid`) records
  such a payment and tells the admins "A team fee was paid for a membership
  that had already ended. Refund it in Stripe." -- probably added after that
  event. So this is a check, not a known bug.
- **How:** on the test server, join a team with a fee by SEPA (Stripe's test
  IBAN clears after about three minutes), end the team membership before it
  clears, then look that the payment is in the money list, the admins got the
  refund message, and Admin > System health shows no failed event.
- **Why:** on the live site the same would be somebody's money arriving with
  nothing recorded (the maintainer: "maybe we should look into this a bit
  more").
- **Then:** if it fails, fix it; if not, strike this item.

### Privacy policy and membership terms drafts: brought up to date for the board

- **Privacy policy published** (2026-11-20, in force that day, the members
  emailed), with the permission edits of PR #86/#87. What is left here: the
  membership terms. The next version, with remote work in attendance (§ 20),
  is a draft in `legal/privacy-policy/de/2026-11-22.md` (the version in force
  and one paragraph): published once remote work is switched on on the live
  server -- perhaps with the membership terms, one email for both.
- **New (2026-11-24): the membership terms are rewritten elsewhere.** The
  maintainer drafts new statutes and rules of procedure with the board in a
  separate chat; the membership terms are formulated there too, from
  `docs/membership-terms-input.md`: a draft that says how the portal
  actually works, checked against the code on 2026-11-24 (part A, German),
  and what is a setting, what is fixed and what is open (part B). "Almost
  all things here in the portal have been decided after some thoughts went
  into this" -- the portal's behaviour is the input; only what the board
  does not like comes back here as a change to the portal. The finished
  text replaces `legal/membership-terms/de/2026-10-08.md` (its date is just
  the old draft's). Decided with it:
  - Stripe's fees on team fees: **the teams pay** (the setting stays as it
    is); the terms leave it open as a setting, so switching it does not
    contradict them.
  - The fee is right: **EUR 15 a calendar year**. Higher fees for some
    categories (alumni, staff) may come; that would be a portal change.
  - **Decided and built (2026-12-28, `claude/renewal-grace`):** a declined
    renewal payment gets the same 21 days' grace as one still on its way,
    while Stripe retries ("building this grace period of 21 days makes sense
    that we do this now"), so it is live before everybody renews on
    1 January. It also settles the audit's M16 (team memberships ended the
    night a renewal was declined). **Changed 2026-12-29:** the grace lasts
    while Stripe still collects, at most 35 days -- SEPA debits take up to ten
    days, and one SEPA retry a week after a bounce comes back about day 27;
    Stripe's settings decided with it are in `docs/maintenance.md`. To check in Stripe's dashboard by the
    maintainer (its API does not show them): retries on and how long; what
    happens after the last; *Send emails when card payments fail* on --
    the new statutes' § 8 (3) wants a reminder by email and at least 14
    days.
  - **Joining on 30 and 31 December** (audit M14): Stripe's Checkout
    refuses a trial ending less than 48 hours away, and the membership's
    ends on 1 January, so every payment page failed those two days with
    Stripe's error. **Built for now (2026-12-28, same branch):** a signup,
    a membership for a login and a rejoin go ahead; only the payment page
    is not asked for, and the person reads why and what to do from
    1 January -- *Resume payment* on the account page (*Rejoin* for a
    rejoin). "We can still let the people sign up for the membership, but
    only refuse the payment itself." Invoice payment is not affected (no
    Checkout). Ruled out: paying the coming year at once -- a fixed amount
    plus a subscription that starts a year later is confusing, and the
    subscription would not show as active in 2027. **Still open:** a way
    for the payment itself to work on those two days, if one is found.
- **Added:** 2026-11-18
- **Built** (`claude/legal-drafts-review`, merged as #83); what is left is
  publishing. The drafts were checked against the portal and are drafts in
  the live portal now (*Edit* pressed, 2026-11-18). The privacy policy waits
  for a better English (`claude/small-fixes`: the whole text as DeepL's
  context, Azure paced): once installed, publish it and press *Translate
  again* if its English was made before, then read it.
- **Privacy policy, decided (2026-11-18):**
  - Add: the readers' tap log (90 days, time, reader, the card's last
    characters, the answer -- a first name, a balance, a refusal; admins).
  - Cloudflare as it is: every request to the portal **and the forum**
    passes through Cloudflare Tunnel, decrypted and re-encrypted; its
    security cookie. The forum runs like the portal, on a VM in Azure behind
    Cloudflare Tunnel (the maintainer).
  - Cloudflare Web Analytics is **off** ("it won't offer much anyways"): not
    named; its allowance leaves the security policy
    (`content_security.py`).
  - Browser storage besides the cookie (a tab's random id; a token while a
    card is linked).
  - § 22 profile pictures shown to "the other members": **kept** -- the forum
    shows them to everyone, and the portal may one day too.
  - Mailings that cannot be unsubscribed: also the notice of a new version
    of the legal texts. Erasure (§ 41) and the export (§ 44) as built now.
  - § 46: the texts live in the portal (`/legal`, every version), members
    are emailed when one is published.
- **Membership terms, decided (2026-11-18):**
  - Changes: members are **told, not asked** -- silence counts as agreeing
    after a time, and whoever does not agree can leave ("I can't keep a
    separate version of the portal for users that don't consent ... They
    would then have to cancel their membership"). Replaces § 36.3 "no
    deemed consent" and the "consent obtained separately" in §§ 20, 36.1.
  - A short clause on cards (own cards, purchases charged to the credit,
    switching a lost one off, admins may block).
  - § 28: **teams pay Stripe's fees** (the setting): their fees count less
    Stripe's fee.
  - § 32: also the association's news (unsubscribable) and notices of new
    versions of the legal texts.
- **Also decided (2026-11-18):** changes to the terms of two kinds -- none
  worse: from the day set; something worse: 4 weeks, objecting means leaving,
  the unused fees refunded on request by the treasurer, by hand (built: the
  publish dialog's *Something gets worse for members*). No share of team
  sales. Attendance: no clause of its own -- one line in the cards clause
  (check in and out only oneself); hours or ECTS belong in a team's rules.
- **Then:** the maintainer reads both; the privacy policy they approve
  themselves (the board leaves it to them), the membership terms perhaps
  after talking some details over with the board. Published from Admin ›
  Legal texts on the live server after this branch is installed there --
  *Edit* not pressed there before, or the old file is copied in (2026-11-18:
  not pressed yet) -- the terms with *Something gets worse*. Their English is
  made by machine; the old hand-made English drafts are deleted.

### TDT's rules 2026.2: publish once the board approves (waiting)

- **Added:** 2026-11-04
- **What:** Team Drone Tech's new rules, agreed with the team's lead on
  2026-11-04, are in the repository as a draft:
  `legal/teams/tdt/team-rules/de/2026-11-04.md` (`status: "draft"`, pull
  request "TDT's rules, version 2026.2, as a draft"). When the association's
  board has approved them (their § 19): published in the portal
  (`docs/legal-texts-in-portal-plan.md`) -- *Edit* on the draft under Admin ›
  Legal texts copies the file in, then *Publish* with the day they apply and
  the board's approval; the file in `legal/` is deleted in the next batch.
  From then on applicants accept them; current members see on the team page that the
  rules changed (TDT tells them itself, § 19 ii).
- **Why the text differs from what TDT submitted:** fitted to how the portal
  works -- debits on 01.10. and 01.04. (01.01./01.04. cannot be set for a
  subscription), applying and accepting through the portal, the first payment
  and the 14 days an approval waits, a failed debit ending the membership and
  rejoining by paying, exclusion at once and no refunds; and, as agreed with
  the lead, no außerordentliche Mitglieder. Otherwise TDT's wording, slips
  included. The comparison PDF that went to TDT was made outside the
  repository.
- **Also settled by it:** the new rules drop the passive status, so the open
  proposal in `docs/team-passive-members.md` is not needed for TDT.
- **Waiting for:** the association's board.

### Stripe's Python package: from 13 to 16 (put off)

- **Added:** 2026-11-02
- **Put off:** 2026-11-20, left out of the batch by the maintainer ("the Stripe thing I don't want to touch right now").
- **What:** move `stripe` from 13.0.1 (API version `2025-09-30.clover`) to
  16.x (`2026-09-30.endive`). Dependabot's #63 did only the version and was
  closed: CI passed because the tests fake Stripe with plain dicts, but on
  the server it would have broken payments. #74 (16.1) was closed too, and
  Dependabot no longer offers Stripe's majors (`.github/dependabot.yml`,
  2026-11-14): this item is the reminder.
- **The changes that matter here** (stripe-python's `CHANGELOG.md`, 15.0.0
  and 16.0.0):
  - 15.0.0: `StripeObject` is no longer a `dict` -- no `.get()`, `.items()`;
    `"key" in obj`, `getattr(obj, "key", None)` and `obj.to_dict()` (a plain
    dict, recursively) remain. The portal calls `.get()` on Stripe objects
    in hundreds of places (`services/billing.py`, `team_payments.py`,
    `credit.py`, `payments.py`, `stripe_books.py`, `blueprints/webhook.py`,
    …). Planned: turn objects into dicts where they come in -- the retrieve
    and list calls and `Webhook.construct_event` -- with `to_dict()`, so the
    code after that stays as it is.
  - 15.0.0: `decimal_string` fields (`unit_amount_decimal`, `fx_rate`, …)
    are `Decimal`, not `str` -- check whether the portal reads any.
  - 16.0.0 (API `endive`): `payment_method_types` on Checkout Sessions and
    Payment Intents is replaced by `allowed_payment_method_types` -- a
    rename, the portal keeps choosing the methods (`billing.py`,
    `team_payments.py` twice, `credit.py`: EPS only when switched on).
  - The Stripe API's own changes from `clover` through `dahlia` to `endive`
    (docs.stripe.com/changelog), checked against the fields the portal
    reads: invoices and their payments, subscriptions, charges, refunds,
    balance transactions, prices. The webhook's events are not affected by
    the package: they follow the API version set on the webhook endpoint in
    Stripe's dashboard.
- **Also:** the tests' Stripe fakes become real `StripeObject`s
  (`StripeObject.construct_from`), so CI notices the next change of this
  kind instead of passing.
- **How it is tried:** Stripe's test mode on the test server -- a
  membership checkout with card and SEPA, a team payment, credit with EPS,
  a refund, the nightly billing check, the books (`stripe_books.py`).
- **Why it waits:** nothing breaks while it does -- Stripe keeps answering
  `clover` as before; package 13 only gets no more fixes or features.
- **Put off (2026-11-02):** "Let's keep Stripe for later" -- not with the
  batch of that day; its own branch when the maintainer asks.

### Team leads answer their team's messages in the portal (put off)

- **Added:** 2026-10-18
- **Put off:** 2026-11-20, left out of the batch by the maintainer.
- **What:** a feature, its own branch. Admins choose a mail account for a
  team (its shared mailbox); the team's leads in force answer a message on
  the team's Messages page; it goes out from that account; answers come back
  into the thread when it is a Microsoft 365 mailbox, and the leads are told
  by email. A team without an account keeps *Answer by email* (a `mailto:`
  link), which goes once it has one; so does the Reply-To of the email to
  the leads.
- **Where:** `docs/messages-plan.md`, "Whole conversations, and team leads
  answering in the portal" -- what was decided, in full.
- **Why:** today the lead answers from their private mailbox, so the sender
  sees that address and the portal never sees the answer.
- **When:** "I don't want to work on this now" (2026-10-18) -- built when the
  maintainer asks for it, not with a batch.

### Microsoft 365: narrow the app's mail permissions (later)

- **Added:** 2026-10-18
- **What:** for testing, the app registration `Portal mail` was given the
  Microsoft Graph *application* permissions `Mail.Send` and `Mail.Read`
  with admin consent -- they reach **every mailbox** in the tenant. They are
  to be replaced by the mailbox-scoped Exchange roles of
  `docs/microsoft-mail-setup.md`, step 5.
- **Why:** the certificate's key is in the portal's database and backups;
  with these permissions, whoever had it could read and send from every
  mailbox of the association. The maintainer chose the narrow way
  ("the better, more locked down version"); the wide one is only so the
  connection can be tested while Exchange is not ready.
- **State:** step 5 is done except `New-ManagementRoleAssignment` (both
  lines), which Exchange refused for the Global Administrator right after
  `Enable-OrganizationCustomization` -- most likely until the tenant is
  "hydrated" (`Get-OrganizationConfig | Format-List IsDehydrated` says
  `False`; up to 24 hours).
- **How, in this order:** run the two `New-ManagementRoleAssignment` lines;
  `Test-ServicePrincipalAuthorization` shows the roles *InScope: True*
  (support: Send and Read; noreply: Send only); **then** remove `Mail.Send`
  and `Mail.Read` under API permissions and revoke the consent under
  *Enterprise applications* › `Portal mail` › *Permissions*; then *Test*
  on both accounts in Settings › Email. The two kinds add up: the roles do
  not narrow what is granted in Entra.
- **Put off (2026-10-18):** "that's a point for later on." The live
  portal sends through the Microsoft accounts since 2026-10-18 with the wide
  permissions.
- **Changed (2026-10-18):** with team mailboxes coming (the item above), not
  two mailboxes named one by one: a **mail-enabled security group**
  ("Portal mailboxes") holds every mailbox the portal may use, and the
  management scope is that group -- a new team mailbox is then added to the
  group in the admin center, no PowerShell. `docs/microsoft-mail-setup.md`,
  step 5, to be rewritten for it when this is done. Sending only for
  `noreply` stays possible with a second group, if still wanted.

### Legal texts: publish the 2026-10-08 drafts (pictures, credit, messages)

- **Added:** 2026-10-08
- **Where:** `legal/membership-terms/de/2026-10-08.md`, `status: "draft"`.
  The privacy policy's draft is done: its newer version was published on
  2026-11-20, and the file was deleted (2026-11-22).
- **Why:** the portal shows profile pictures since that batch (to the person,
  their teams' members and leads, and admins; the old forum's picture for
  reconnected members); the policy said so only for the forum. The draft
  adds it to § 22 and "profile picture" to the list in § 27.
- **Also (added 2026-10-08, with credit):** the privacy policy draft names
  the credit balance (§ 20, § 41), and a new draft of the membership terms,
  `legal/membership-terms/{de,en}/2026-10-08.md`, adds § 31 "Credit" (the
  later sections move up by one). See `docs/credit-plan.md`.
- **Also (added 2026-10-09, with messages):** the privacy policy draft names
  the contact form, messages to team leads, announcements and team mailings
  (§ 27, § 31, § 40, § 41). See `docs/messages-plan.md`.
- **Also (added 2026-10-13, with cards):** the privacy policy draft names
  the cards linked to accounts: a name, a keyed hash of the ID and its end,
  when linked and last used, and that they go with the account (§ 20). See
  `docs/cards-plan.md`.
- **Also (added 2026-10-14, with linking a card by QR code):** a card not
  linked yet, tapped on a reader with a screen, is kept as its hash for a day
  (§ 20, the cards paragraph). See `docs/cards-plan.md`.
- **Also (added 2026-10-16, with answering contact messages):** the
  privacy policy draft says an answer written in the portal is kept with the
  message, and a copy may go to the association's mailbox (§ 31, the
  contact form, and the retention table). See `docs/messages-plan.md`.
- **Also (added 2026-10-15, with attendance):** the privacy policy draft
  names the stays recorded at attendance readers -- who, which team, in and
  out with the reader, corrections and by whom; who sees them; kept with the
  account, in the export, deleted with it (§ 20, after the cards). See
  `docs/attendance-plan.md`.
- **Also (added 2026-10-11, with Stripe's book):** the privacy policy draft
  says that the portal keeps a copy of the Stripe account's bookings without
  names, and that a difference with Stripe names the payer's address and is
  kept a year after it is resolved (§ 20, § 40). See
  `docs/money-ledger-plan.md`.
- **Also (2026-11-05):** in the membership terms draft, § 36's sub-sections
  were still numbered 35.1-35.4 from before § 31 was inserted: now 36.1-36.4
  (German and English). The one cross-reference, to § 11, was right.
- **Also (2026-11-05):** the portal sends email through Microsoft 365 and
  Brevo; IONOS's contract ended. The privacy policy draft says so (§ 31, § 38),
  in German also that an email reply to an answer comes back into the portal
  (the English draft had it already).
- **Waiting for (2026-10-11):** the maintainer discusses them with the
  association's board, the credit feature above all ("I haven't really
  discussed with them if they like it"). Shown under Admin › Legal texts,
  *Not in force yet*.
- **Once approved:** since legal texts are kept in the portal
  (`docs/legal-texts-in-portal-plan.md`), upload each German file with its
  English one on Admin › Legal texts and publish it there, with the approval;
  then delete the remaining draft file from `legal/` in the next batch.

## Ideas for later (not scheduled)

Talked about, not agreed as work. Not built unless the maintainer brings them up.

- **Two-factor sign-in** -- 2026-11-19. A second factor (passkeys, or an
  authenticator app) at least for super admins, perhaps optional for
  everyone: today a super admin's password alone opens every member's data,
  the credentials and the backups. Came up with the permissions
  (`docs/permissions-plan.md`, "How other platforms do it": AWS requires MFA
  for its root user, Microsoft and Google expect it of their top admins).
  The maintainer: "also on my mind, but not for the moment ... a bit
  later" -- an idea, not on the open list.

- **The server log in the portal** -- 2026-10-16. The journal of the portal's
  services readable on a phone, for when SSH is not at hand ("if some issue
  occurs and I don't have access to a computer"). Put off: not urgent, the
  command line has it. What was talked through:
  - **Where:** a *Server log* tab beside System health's checks, with
    `system.update`. Lines with time, service, level (errors red, warnings
    amber); a traceback folded into its error; filters for errors only, one
    service, a search; *Follow* (asks every few seconds for what came after
    the last line -- no open stream holding a gunicorn worker); *Load
    earlier*; *Copy*.
  - **Reading the journal:** not the `systemd-journal` group (the whole
    server's journal: SSH logins, `sudo` commands). A small root-owned script
    (`/usr/local/bin/jaeronautics-log`, installed by `install.sh`), the only
    thing the portal may run with `sudo`, takes a service from a fixed list, a
    line count and a cursor, checks them, and calls `journalctl -o json`. It
    reads nothing the portal can write. The command line stays unrestricted
    ("rather more information than less").
  - **Services:** the portal's own, nginx, MariaDB, Redis, and systemd's
    messages about them (failed, restarted, out of memory). Not SSH, `sudo`,
    the kernel. Open: Discourse, if on the same server.
  - **Secrets out before a line leaves the server**, done by the portal (it
    holds the secrets anyway, so doing it as root protects nothing more and
    would make a root process read portal-controlled data): every exact value
    it knows (`.env` secrets, SMTP passwords, Discourse key and secret,
    device key secrets) replaced with `[hidden: …]`, then shapes (`sk_`,
    `rk_`, `whsec_`, `xkeysib-`, `Bearer`, `Api-Key:`, `password=`, a
    password in a database address). At the source, `hide_parameters` so
    database errors stop printing their values. Personal data stays: useful
    to identify an error, and those with `system.update` are trusted with it.
  - Opening it not recorded in Admin › Logs (noise for one or two people).
- **Faster CI** -- 2026-10-16. A run takes about 7½ min; the slowest job by
  far is the Python tests (`test` in `.github/workflows/ci.yml`: pytest
  about 6½ min on GitHub's 4-core runner, already with `-n auto`). Front
  end about 3 min; e2e 2½-3 min per part (3 parts, one Playwright worker
  each: the tests share one seeded database on port 8777); MariaDB jobs
  under 1 min. The maintainer wants to think about which way to go. Two
  ways talked through:
  - **Split the Python tests into 3-4 parts on GitHub's runners**, like
    e2e: each test in exactly one part (by a stable split, or by measured
    durations so the parts are even), a check that the parts' counts add up
    to the whole, `passed` waiting for all parts. Expected: a run of about
    3 min. Low risk: the tests already pass spread over processes; each
    part repeats about 25 s of setup (free minutes: the repository is
    public). About an hour's work, CI only.
  - **A self-hosted runner on the maintainer's PC** (i9-14900K, 32 threads,
    64 GB, NVMe; on whenever they work). pytest perhaps 1½-2 min there; e2e
    hardly faster (serial). Whole run perhaps 2-2½ min with several isolated
    runner instances -- little more than the split gives. Needs: Linux (WSL2
    with Docker: the MariaDB job is a service container), Pango/HarfBuzz,
    Python, Node, Chromium; the runner as its own user, without access to
    personal files. Fallback when the PC is off: a first job on GitHub's
    runner asks the API (a token with *Administration: read* as a secret)
    whether the runner is online and idle and picks `runs-on` from that.
    Safety (public repository): never a fork's pull request on the PC --
    only pushes and pull requests from this repository's branches -- plus
    "Require approval for all external contributors" in Settings › Actions;
    pull requests cannot be switched off on a public repository
    (interaction limits last at most 6 months). The GPU does not help.
  - Suggested order: the split first; measure `time python -m pytest -q -n
    24` on the PC before deciding on a runner.
- **Connected services beside the forum (Telegram and others)** --
  2026-10-17. Asked only how it would look: "I am not planning on
  implementing anything of those services just yet." What was sketched:
  - Today the forum is the only outside service that follows a membership
    (queued sync at the change, started at once, retried; every night all
    members again -- `services/outbox.py`, `forum_service.sync_member`,
    "desired state" then the difference). Teams end with the association
    (`team_payments.follow_association_end`); the rest is checked live.
  - Plug-ins like the device types: each service declares its settings,
    what a member should have there, how to make it so, how an account is
    linked. One "membership changed" trigger queues a job per enabled
    service; one nightly check for all; one table of linked accounts
    (service, external ID, state, last error) shown on My Account, the
    admin's account page and System health. The forum the first plug-in.
  - Telegram: the member links their account once through the bot; the
    group approves join requests, the bot approves only active members;
    at the end the bot removes them (ban, then unban). Fits Discord, Slack,
    Microsoft 365 groups through Graph, a GitHub organisation, Nextcloud.
  - Open: which service first; teams too (a group per team); removal on the
    last day or a grace period.
- **CI passes a push that changes only `docs/` in under a minute** --
  2026-10-17. Every push runs the whole of CI, a to-do item too ("this
  obviously doesn't make any sense when it's just a to-do list item"). Put
  off: "Let's do this some point later." Talked through:
  - Not `[skip ci]` or `paths-ignore`: the commit is then left without a
    CI result -- a pull request whose last commit it is cannot be merged
    (the required check waits forever), and `install.sh` waits 3 minutes
    for a run that never comes, then installs "without its result"; the
    Updates page shows no run.
  - Instead, in job `tested` of `.github/workflows/ci.yml`: when the commit
    before passed (its tree's `ci-passed-<tree>` mark is there) and every
    file changed since is under `docs/`, count it as passed -- skip the
    tests, leave the mark for the new tree. About 30-40 seconds; the check
    green, the installer and the Updates page see "passed".
  - Only `docs/` (not `legal/`: rendered and made into PDFs, tested).
    `docs/device-protocol.md` is offered as a download on the Firmware page
    but no test reads it.
  - The pull-request run (on GitHub's merge commit) needs the same rule,
    compared with the pull request's previous head.
  - Not holding to-do commits back: the list is pushed the moment it changes.
- **Each version in its own folder, built beside the running one** --
  2026-10-11. As `angeeinstein/study-helper` does: a folder per version with
  its own Python environment, switched to only once healthy, the previous one
  kept for an instant rollback. Put off: "never change a running system"; the
  in-place update works, and the case that failed -- a migration -- now
  undoes itself. Worth it if an update ever fails in another way (a package
  install, an app that does not start). `docs/update-safety.md`.
- **An export of Stripe's bookings for the yearly accounts** -- 2026-10-11.
  A period's bookings by membership, teams, credit and other, with fees.
  "Could be useful at some time, but I don't need this now." Builds on the
  copy of Stripe's books (`docs/money-ledger-plan.md`).
- **Stripe's transfers to the bank, matched to their bookings** --
  2026-10-11. Not needed while nothing has been transferred to the bank.
- **The association's Odoo website** -- 2026-10-07. People confuse it with the
  portal and try to sign in there. No decision.
- **Rounded corners** -- 2026-10-07. Discussed what switching the square look
  to rounded corners would cost; nothing decided.
- **Credit in the person menu at the top right** -- 2026-10-08. The
  maintainer was unsure it is needed; left out to keep the top bar minimal
  (the overview's tile and the side menu show it). A line in
  `frame/UserMenu.tsx` reading `GET /api/v1/account/credit` if wanted.
- **The admin entry** -- the gear at the top right was kept; a shield with an
  "Admin" label and a count of reviews waiting was suggested as an
  alternative.

## Turned down

What the maintainer did not want, and why -- a record, not a ban. Any of it
may be suggested again, saying what has changed since. Only what the
maintainer explicitly says must never change is marked so.

- **Pairing a device only by the code it shows** (2026-12-29, from the
  security audit of November): today an admin may pair a waiting device with
  one click from the list under *Waiting to be paired*, and anybody can add
  an entry there. Not changed: devices are paired rarely and with someone
  watching, and the worst case is a device paired to somebody else -- it
  gets no money ("I don't think that's a very realistic threat scenario").

- **A warning on the *Access* page when there is only one super admin, or
  more than four** (2026-11-19, from how Microsoft and Google advise it).
  The maintainer is the only one for now and means to add more later, and
  a lost super admin can be put right from the server's command line.

- **Small points of the security review of 2026-10-17, left as they are**
  (2026-10-19). The rest of that review is fixed (`claude/audit-fixes`).
  - *A second credit top-up while the first is still being reported* can
    take a balance past the limit. "This limit is mainly meant so that I
    don't have to deal with a thousand euros sitting as credit in our
    portal. If a single person has a bit more than 20 euros, I don't care."
  - *Signing out of the portal by a plain link* (`/forum/logout`, where
    Discourse sends a browser after signing out of the forum): another site
    can sign a visitor out. A nuisance only; "if it ever becomes an issue,
    we can fix this" -- then: sign out at once only when the forum or the
    portal sends the browser there, else a *Sign out?* button.
  - *Signing in answers a little faster for an address with no account.*
    Signing up says so anyway: "I don't think this is really an issue."
  - *Made-up presence pings* could fill the count of open tabs that Settings
    › Updates shows: "for the past weeks this has worked quite well." Fix
    if needed: only signed-in tabs count toward the cap.
  - *The Stripe library's key set per request* (one global variable): only
    matters with a second Stripe account -- "I only have a single Stripe
    account."

- **The credit switch hiding everything that belongs to credit** (2026-10-15).
  Asked: with credit off, Admin › Credit and Admin › Sales still showed (they
  stay while anybody holds a balance, so it can be refunded). Proposed: the
  switch as *Credit and sales* -- Admin › Sales hidden, Admin › Credit only
  with a note while balances remain, *Sales point* not offered as a type. The
  maintainer, once they knew a sales point already refuses every tap with
  "Paying with credit is switched off" and a team's Sales page and members'
  credit are hidden: "we can leave it as is. This is fine."

- **Undoing your own sale** on My Account for a few minutes (2026-10-15;
  listed under "Later" in `docs/cards-plan.md`). "I don't think that's
  necessary if somebody is too stupid to only pay for something once, then
  that's their problem" -- and a sale can still be taken back on the
  person's credit page.

- **Handling the forum's read-only mode in the portal** (2026-10-09).
  - The proposal had two parts:
    - while Discourse is read-only, *Forum* would show a short portal page
      ("read-only for maintenance, you can read but not sign in") instead
      of Discourse's dead end;
    - syncs Discourse refuses for read-only would count as "try again
      later", not as errors.
  - Discourse marks its answers in read-only mode, so this can be detected.
  - The maintainer: not worth the complexity for now, since read-only only
    happens when they switch it on by hand for a short time during a backup
    or update.
  - The spurious emails it causes are handled by the to-do item above
    ("Admin error emails").

- **A short code for staff and company members like the year group**
  (2026-10-08). The year group feeds forum usernames (`_L25`), the forum's
  cohort groups and team lists; a made-up code would make fake cohorts and
  break the scheme (three letters, two digits), and a kind of member can change
  while a username should not. If it comes up again: the forum's groups per
  kind can carry a flair and a title instead, and a company member's company
  name could be their forum title -- offered, not wanted for now.
