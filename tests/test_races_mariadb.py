"""Two requests at the same moment, on MariaDB -- where the checks made after a lock read what
was committed meanwhile only under READ COMMITTED (app.py). SQLite has no row locks and runs
one writer at a time, so these run only against a real MariaDB:

    TEST_DATABASE_URL=mysql+pymysql://user:password@localhost/empty_db \\
        python -m pytest -q tests/test_races_mariadb.py

Each race is fired a few rounds; before the isolation level was set, the audit saw every round
of each go wrong (the last admin, a full team, the last lead).
"""

import threading
import time

import pytest

from conftest import db
from aeronautics_members.db_models import Team, TeamMembership, TeamRole, User
from aeronautics_members.permissions import Permission
from aeronautics_members.services import ConflictError, ValidationError, team_money, teams
from aeronautics_members.services.access import holders
from aeronautics_members.services.account_admin import set_disabled
from test_admin_reviews import _staff
from test_teams_foundation import _association_member, _in_team, _team

ROUNDS = 6


@pytest.fixture(autouse=True)
def mariadb_only(app):
    if db.engine.dialect.name not in ("mysql", "mariadb"):
        pytest.skip("needs MariaDB: set TEST_DATABASE_URL")


def _at_once(app, *jobs):
    """Run the jobs in threads of their own, each in its own transaction. Each first reads what
    it will check -- as a request has, before it acts -- then all go on together. What each
    raised, or None."""
    ready = threading.Barrier(len(jobs))
    outcomes = [None] * len(jobs)

    def run(index, job):
        with app.app_context():
            try:
                job(ready)
                db.session.commit()
            except (ConflictError, ValidationError) as refused:
                db.session.rollback()
                outcomes[index] = refused
            except Exception as failed:  # noqa: BLE001 -- reported, not hidden: it ends the race early
                db.session.rollback()
                outcomes[index] = failed
            finally:
                db.session.remove()

    threads = [threading.Thread(target=run, args=(index, job)) for index, job in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return outcomes


def _unexpected(outcomes):
    return [outcome for outcome in outcomes
            if outcome is not None and not isinstance(outcome, (ConflictError, ValidationError))]


def test_two_super_admins_cannot_switch_each_other_off(app):
    # Once through beforehand: the first switch-off creates rows (the notification channel's
    # state) that two first ones at once would both try to create.
    warm = _staff("warm@example.org", "superadmin")
    spare = _staff("spare@example.org", "superadmin")
    set_disabled(spare.id, disable=True, reason="warm", actor_user=warm)
    db.session.commit()
    for round_ in range(ROUNDS):
        first = _staff(f"first{round_}@example.org", "superadmin")
        second = _staff(f"second{round_}@example.org", "superadmin")
        # Any other super admin from an earlier round is off, so these two are the last ones.
        for user in db.session.scalars(db.select(User).where(User.id.notin_((first.id, second.id)))):
            user.disabled_at = user.disabled_at or db.func.now()
        db.session.commit()

        def switch_off(actor_id, target_id):
            def job(ready):
                actor = db.session.get(User, actor_id)
                holders(Permission.ADMIN_ACCESS, include_disabled=False)
                ready.wait()
                set_disabled(target_id, disable=True, reason="race", actor_user=actor)
            return job

        outcomes = _at_once(app, switch_off(first.id, second.id), switch_off(second.id, first.id))
        assert not _unexpected(outcomes), outcomes
        db.session.rollback()  # A fresh look: this session's own snapshot is from before the race.
        still_on = [user for user in (db.session.get(User, first.id), db.session.get(User, second.id))
                    if user.disabled_at is None]
        assert still_on, f"round {round_}: both switched off ({outcomes})"


def _warm_notifications():
    """The first notification to a member creates the channel's state row; two first ones at once
    would both try to. Once beforehand, so the races are about what they test."""
    from aeronautics_members.services import notifications
    notifications.queue_user_status_notification("team_approved", "warm-up", "warm-up@example.com")
    db.session.commit()


def test_a_team_with_one_place_left_takes_one(app):
    teams.save_team_settings(None, enabled=True, label_singular="", label_plural="")
    db.session.commit()
    _warm_notifications()
    for round_ in range(ROUNDS):
        team = _team(f"Full {round_}", max_members=2)
        lead = _association_member(f"lead{round_}@example.com")
        _in_team(lead, team)
        teams.grant_team_role(None, team, lead, teams.ROLE_LEAD)
        applicants = []
        for which in ("a", "b"):
            person = _association_member(f"{which}{round_}@example.com")
            membership = TeamMembership(team=team, user=person, status=teams.APPLIED)
            db.session.add(membership)
            applicants.append(membership)
        db.session.commit()
        team_id, lead_id = team.id, lead.id
        ids = [membership.id for membership in applicants]

        def accept(membership_id):
            def job(ready):
                actor = db.session.get(User, lead_id)
                here = db.session.get(Team, team_id)
                teams.is_full(here)
                ready.wait()
                teams.approve(actor, here, membership_id)
            return job

        outcomes = _at_once(app, accept(ids[0]), accept(ids[1]))
        assert not _unexpected(outcomes), outcomes
        db.session.rollback()
        accepted = db.session.scalar(
            db.select(db.func.count()).select_from(TeamMembership)
            .where(TeamMembership.team_id == team_id, TeamMembership.status != teams.APPLIED)
        )
        assert accepted <= 2, f"round {round_}: {accepted} in a team of 2 ({outcomes})"


def test_two_leads_dismissed_at_once_leave_one(app):
    teams.save_team_settings(None, enabled=True, label_singular="", label_plural="")
    admin = _staff("boss@example.org", "superadmin")
    for round_ in range(ROUNDS):
        team = _team(f"Led {round_}")
        leads = []
        for which in ("a", "b"):
            person = _association_member(f"lead-{which}{round_}@example.com")
            _in_team(person, team)
            teams.grant_team_role(None, team, person, teams.ROLE_LEAD)
            leads.append(person.id)
        db.session.commit()
        team_id, admin_id = team.id, admin.id

        def dismiss(user_id):
            def job(ready):
                actor = db.session.get(User, admin_id)
                here = db.session.get(Team, team_id)
                db.session.scalars(db.select(TeamRole).filter_by(team_id=team_id)).all()
                ready.wait()
                teams.dismiss_lead(actor, here, user_id)
            return job

        outcomes = _at_once(app, dismiss(leads[0]), dismiss(leads[1]))
        assert not _unexpected(outcomes), outcomes
        db.session.rollback()
        left = db.session.scalar(
            db.select(db.func.count()).select_from(TeamRole)
            .where(TeamRole.team_id == team_id, TeamRole.role == teams.ROLE_LEAD)
        )
        assert left >= 1, f"round {round_}: no lead left ({outcomes})"


def test_two_transfers_at_once_take_no_more_than_is_open(app):
    from aeronautics_members.db_models import Payment, TeamPayout
    from aeronautics_members.services.clock import get_membership_today
    from datetime import timedelta

    teams.save_team_settings(None, enabled=True, label_singular="", label_plural="")
    db.session.commit()
    for round_ in range(ROUNDS):
        team = _team(f"Paid {round_}")
        payer = _association_member(f"payer{round_}@example.com")
        db.session.add(Payment(purpose="team", team_id=team.id, user_id=payer.id, amount_cents=2500, currency="eur",
                               status="paid", covers_until=get_membership_today() + timedelta(days=90)))
        db.session.commit()
        team_id = team.id

        def transfer(ready):
            here = db.session.get(Team, team_id)
            team_money.summary(here)
            ready.wait()
            team_money.record_payout(None, here, amount="20.00")

        outcomes = _at_once(app, transfer, transfer)
        assert not _unexpected(outcomes), outcomes
        db.session.rollback()
        transferred = db.session.scalar(
            db.select(db.func.coalesce(db.func.sum(TeamPayout.amount_cents), 0)).where(TeamPayout.team_id == team_id))
        assert transferred <= 2500, f"round {round_}: {transferred} cents transferred of 2500 ({outcomes})"


def test_somebody_made_lead_at_that_moment_is_not_removed(app):
    """A check that reads the team's roles: loaded before the lock (the actor's own permissions
    load them), they must be read again after it."""
    from aeronautics_members.db_models import TeamMemberPermission

    teams.save_team_settings(None, enabled=True, label_singular="", label_plural="")
    admin = _staff("appointer@example.org", "superadmin")
    db.session.commit()
    _warm_notifications()
    for round_ in range(ROUNDS):
        team = _team(f"Appoint {round_}")
        remover = _association_member(f"ben{round_}@example.com")
        _in_team(remover, team)
        for permission in (teams.TeamPermission.VIEW_MEMBERS, teams.TeamPermission.REMOVE_MEMBERS):
            db.session.add(TeamMemberPermission(team_id=team.id, user_id=remover.id, permission=permission,
                                                granted=True))
        person = _association_member(f"x{round_}@example.com")
        _in_team(person, team)
        db.session.commit()
        team_id, remover_id, person_id, admin_id = team.id, remover.id, person.id, admin.id
        membership_id = db.session.scalars(
            db.select(TeamMembership.id).filter_by(team_id=team_id, user_id=person_id)).one()

        appointing = threading.Event()

        def appoint(ready):
            here = db.session.get(Team, team_id)
            actor = db.session.get(User, admin_id)
            ready.wait()
            teams.grant_team_role(actor, here, db.session.get(User, person_id), teams.ROLE_LEAD)
            appointing.set()  # holding the team's lock until this commits
            time.sleep(0.3)

        def remove(ready):
            here = db.session.get(Team, team_id)
            actor = db.session.get(User, remover_id)
            teams.can_in_team(actor, here, teams.TeamPermission.REMOVE_MEMBERS)  # loads the roles
            ready.wait()
            appointing.wait(10)
            teams.remove(actor, here, membership_id, "race")

        outcomes = _at_once(app, appoint, remove)
        assert not _unexpected(outcomes), outcomes
        db.session.rollback()
        ended = db.session.get(TeamMembership, membership_id).status == teams.ENDED
        lead = db.session.scalar(db.select(db.func.count()).select_from(TeamRole).where(
            TeamRole.team_id == team_id, TeamRole.user_id == person_id, TeamRole.role == teams.ROLE_LEAD))
        # Appointed first: the removal, waiting for the team's lock, sees a lead and refuses.
        assert lead and not ended, f"round {round_}: a lead removed by Remove members ({outcomes})"
        assert isinstance(outcomes[1], ConflictError), outcomes


def test_a_backup_is_one_moment_of_the_database(app, tmp_path):
    """The backup copies the tables one after another. What commits while it does -- a signup, a
    payment -- must be in all of them or in none: from one snapshot, not the portal's READ
    COMMITTED, under which a later table would see a later moment."""
    from aeronautics_members.db_models import Setting
    from aeronautics_members.services import backup

    tables = [table.name for table in backup._reflect().sorted_tables]
    assert "setting" in tables and tables.index("setting") > 0
    before = db.session.scalar(db.select(db.func.count()).select_from(Setting))
    done = []

    def meanwhile(step, message):
        # After the first table: somebody else commits, in a table still to be copied.
        if step == "database" and message.endswith("rows") and not done:
            done.append(True)
            with db.engine.begin() as other:
                other.execute(db.insert(Setting).values(key="written_meanwhile", value="x"))

    target = tmp_path / "snapshot.jabackup"
    backup.create_backup(target, "a long enough passphrase", progress=meanwhile)

    assert done
    contents = backup.inspect_backup(target, "a long enough passphrase")["contents"]
    assert contents["tables"]["setting"] == before
