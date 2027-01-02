"""A team's permissions per person (docs/permissions-plan.md, decision 3).

Lead and treasurer are the team's presets; a member's permissions in the team
are their roles' plus what is added, less what is taken away. The leads adjust
them -- "they are actually managing the team and should basically be able to
manage almost everything regarding the team" -- within what they hold there
themselves.
"""
import pytest

from api_helpers import send
from conftest import db
from aeronautics_members.db_models import AuditLog, TeamMemberPermission
from aeronautics_members.services import ConflictError, teams
from test_teams_flow import _led, _login, _person, switched_on  # noqa: F401
from test_teams_foundation import _in_team

API = "/api/v1/teams/rocket/manage"
P = teams.TeamPermission


def _member(team, email="anna@example.com", first="Anna"):
    person = _person(email, first, "Berger")
    _in_team(person, team)
    db.session.commit()
    return person


def _set(client, person, permissions):
    return send(client, "PUT", f"{API}/people/{person.id}/permissions", {"permissions": sorted(permissions)})


class TestTheCatalogue:
    def test_every_team_permission_is_on_one_row(self):
        listed = [permission for row in teams.TEAM_PERMISSION_ROWS for permission in row.permissions]

        assert sorted(listed) == sorted(P.ALL) and len(listed) == len(set(listed))
        assert teams.TEAM_PERMISSION_ROW_NEEDS["notes"] == [{"members": 1}]

    def test_changing_needs_seeing(self):
        assert teams.with_team_needs({P.EDIT_BANK_DETAILS}) == {P.EDIT_BANK_DETAILS, P.VIEW_MONEY}
        assert teams.without_unmet_team_needs({P.REMOVE_MEMBERS}) == set()

    def test_the_presets_need_nothing_more(self):
        for preset in teams.TEAM_ROLE_PERMISSIONS.values():
            assert teams.with_team_needs(preset) == set(preset)


@pytest.mark.usefixtures("switched_on")
class TestALead:
    def test_gives_a_member_one_permission(self, app, client):
        team, lead = _led()
        anna = _member(team)
        _login(client, lead.id)

        page = client.get(f"{API}/people/{anna.id}").get_json()
        assert all(row["may_reach"] == len(row["levels"]) for row in page["permissions"])
        saved = _set(client, anna, {P.WRITE_NOTES})

        assert saved.status_code == 200
        assert teams.team_permissions(anna, team) == {P.WRITE_NOTES, P.VIEW_MEMBERS}
        assert team in teams.teams_led_by(anna)
        entry = db.session.query(AuditLog).filter_by(event_type="team_permissions_changed").one()
        assert entry.event_metadata["added"] == [P.VIEW_MEMBERS, P.WRITE_NOTES]

    def test_takes_one_from_the_treasurer_and_the_role_stays_live(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.grant_team_role(lead, team, anna, teams.ROLE_TREASURER)
        db.session.commit()
        _login(client, lead.id)

        _set(client, anna, P.MONEY - {P.DEVICES})

        assert teams.team_permissions(anna, team) == P.MONEY - {P.DEVICES}
        assert [(row.permission, row.granted) for row in team.permission_exceptions] == [(P.DEVICES, False)]

    def test_unticking_the_money_takes_the_bank_details_with_it(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.grant_team_role(lead, team, anna, teams.ROLE_TREASURER)
        db.session.commit()
        _login(client, lead.id)

        _set(client, anna, {P.EDIT_PRICES, P.DEVICES})

        assert teams.team_permissions(anna, team) == {P.EDIT_PRICES, P.DEVICES}

    def test_not_their_own(self, app, client):
        team, lead = _led()
        _login(client, lead.id)

        assert client.get(f"{API}/people/{lead.id}").get_json()["permissions"] is None
        assert _set(client, lead, set()).status_code == 409


@pytest.mark.usefixtures("switched_on")
class TestWithinWhatOneHolds:
    def test_a_member_given_the_permission_grants_only_what_they_hold(self, app, client):
        team, lead = _led()
        anna = _member(team)
        ben = _member(team, "ben@example.com", "Ben")
        teams.set_team_member_permissions(lead, team, anna, {P.PERMISSIONS, P.WRITE_NOTES})
        db.session.commit()
        _login(client, anna.id)

        page = client.get(f"{API}/people/{ben.id}").get_json()
        refused = _set(client, ben, {P.REMOVE_MEMBERS})
        given = _set(client, ben, {P.WRITE_NOTES})

        assert {row["key"] for row in page["permissions"] if row["may_reach"]} == {"members", "notes", "permissions"}
        assert refused.status_code == 409 and given.status_code == 200
        assert teams.team_permissions(ben, team) == {P.VIEW_MEMBERS, P.WRITE_NOTES}

    def test_a_lead_is_out_of_their_reach(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.set_team_member_permissions(lead, team, anna, {P.PERMISSIONS})
        db.session.commit()
        _login(client, anna.id)

        page = client.get(f"{API}/people/{lead.id}").get_json()

        assert not any(row["may_reach"] for row in page["permissions"])
        assert _set(client, lead, P.ALL - {P.MESSAGES}).status_code == 409
        assert teams.team_permissions(lead, team) == P.ALL

    def test_an_ordinary_member_may_not(self, app, client):
        team, _lead = _led()
        anna = _member(team)
        ben = _member(team, "ben@example.com", "Ben")
        _login(client, anna.id)

        assert _set(client, ben, {P.WRITE_NOTES}).status_code == 403


@pytest.mark.usefixtures("switched_on")
class TestWhileInTheTeam:
    def test_counts_only_while_a_member(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.set_team_member_permissions(lead, team, anna, {P.WRITE_NOTES})
        db.session.commit()

        membership = teams.active_team_membership(anna, team)
        membership.status = teams.ENDED
        db.session.commit()

        assert teams.team_permissions(anna, team) == frozenset()
        assert teams.teams_led_by(anna) == []

    def test_a_role_change_drops_exceptions_it_made_pointless(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.set_team_member_permissions(lead, team, anna, {P.VIEW_MONEY})
        db.session.commit()

        teams.grant_team_role(lead, team, anna, teams.ROLE_TREASURER)
        db.session.commit()

        assert db.session.query(TeamMemberPermission).count() == 0
        assert teams.team_permissions(anna, team) == P.MONEY


@pytest.mark.usefixtures("switched_on")
class TestThePageAsShown:
    @pytest.mark.parametrize("role", [teams.ROLE_LEAD, teams.ROLE_TREASURER])
    def test_saving_it_unchanged_changes_nothing(self, app, client, role):
        team, lead = _led()
        anna = _member(team)
        teams.grant_team_role(lead, team, anna, role)
        db.session.commit()
        _login(client, lead.id)
        rows = client.get(f"{API}/people/{anna.id}").get_json()["permissions"]
        permissions = {permission for row in rows if row["level"]
                       for permission in row["levels"][row["level"] - 1]["permissions"]}

        assert _set(client, anna, permissions).status_code == 200
        assert db.session.query(TeamMemberPermission).count() == 0
        assert teams.team_permissions(anna, team) == teams.TEAM_ROLE_PERMISSIONS[role]


@pytest.mark.usefixtures("switched_on")
class TestRolesWithinWhatOneHolds:
    def test_appoint_leads_alone_does_not_make_oneself_a_lead(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.set_team_member_permissions(lead, team, anna, {P.APPOINT_LEADS})
        db.session.commit()
        _login(client, anna.id)

        refused = send(client, "POST", f"{API}/leads", {"user_id": anna.id})

        assert refused.status_code == 409 and refused.get_json()["error"]["code"] == "team_role_beyond_own"
        assert teams.team_permissions(anna, team) == {P.APPOINT_LEADS, P.VIEW_MEMBERS}

    def test_nor_a_treasurer_without_the_money(self, app, client):
        team, lead = _led()
        anna = _member(team)
        ben = _member(team, "ben@example.com", "Ben")
        teams.set_team_member_permissions(lead, team, anna, {P.APPOINT_TREASURER})
        db.session.commit()
        _login(client, anna.id)

        refused = send(client, "POST", f"{API}/treasurer", {"user_id": ben.id})

        assert refused.status_code == 409 and not teams.can_in_team(ben, team, P.VIEW_MONEY)

    def test_nor_dismiss_a_lead_who_holds_more(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.grant_team_role(None, team, anna, teams.ROLE_LEAD)
        teams.set_team_member_permissions(lead, team, anna, P.ALL - {P.MESSAGES})
        db.session.commit()
        _login(client, anna.id)

        refused = send(client, "DELETE", f"{API}/leads/{lead.id}")

        assert refused.status_code == 409 and teams.can_in_team(lead, team, P.MESSAGES)


@pytest.mark.usefixtures("switched_on")
class TestThePagesFollowTheirPermission:
    def test_settings_alone_opens_the_team_page_and_joining(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.set_team_member_permissions(lead, team, anna, {P.EDIT_SETTINGS})
        db.session.commit()
        _login(client, anna.id)

        assert client.get("/teams/rocket/manage/page").status_code == 200
        assert client.get("/teams/rocket/manage/applying").status_code == 200
        assert client.get("/teams/rocket/manage/members").status_code == 403


@pytest.mark.usefixtures("switched_on")
class TestEmailsFollowTheTeamPermission:
    def test_team_messages_go_to_whoever_reads_them(self, app, client):
        from aeronautics_members.services import messages

        team, lead = _led()
        anna = _member(team)
        ben = _member(team, "ben@example.com", "Ben")
        teams.grant_team_role(None, team, ben, teams.ROLE_LEAD)
        teams.set_team_member_permissions(lead, team, ben, P.ALL - {P.MESSAGES})
        teams.set_team_member_permissions(lead, team, anna, {P.MESSAGES})
        db.session.commit()

        assert messages.team_recipients(team) == ["anna@example.com", lead.email]

    def test_news_about_people_goes_to_whoever_sees_them(self, app, client):
        team, lead = _led()
        anna = _member(team)
        teams.set_team_member_permissions(lead, team, anna, {P.VIEW_MEMBERS})
        db.session.commit()

        assert [user.email for user in teams.team_holders(team, P.VIEW_MEMBERS)] == ["anna@example.com", lead.email]
        assert [user.email for user in teams.team_holders(team, P.RULES)] == [lead.email]


@pytest.mark.usefixtures("switched_on")
class TestTheFrame:
    def test_opens_with_any_team_permission(self, app, client):
        team, lead = _led()
        anna = _member(team)
        ben = _member(team, "ben@example.com", "Ben")
        teams.set_team_member_permissions(lead, team, anna, {P.EDIT_PRICES, P.DEVICES})
        db.session.commit()

        _login(client, anna.id)
        frame = client.get(API)
        _login(client, ben.id)

        assert frame.status_code == 200 and set(frame.get_json()["permissions"]) == {P.EDIT_PRICES, P.DEVICES}
        assert client.get(API).status_code == 403


@pytest.mark.usefixtures("switched_on")
class TestRemovingSomebodyWhoHoldsMore:
    """*Remove members* removes members -- not a lead, and nobody who holds more in the team
    (decision 8 of docs/permissions-plan.md). A lead is dismissed as lead first."""

    def _remover(self, team):
        ben = _member(team, "ben@example.com", "Ben")
        for permission in (P.VIEW_MEMBERS, P.REMOVE_MEMBERS):
            db.session.add(TeamMemberPermission(team_id=team.id, user_id=ben.id, permission=permission, granted=True))
        db.session.commit()
        return ben

    def _membership(self, team, user):
        from aeronautics_members.db_models import TeamMembership
        return db.session.scalars(db.select(TeamMembership).filter_by(team_id=team.id, user_id=user.id)).one()

    def test_not_a_lead(self, app):
        team, lead = _led()
        ben = self._remover(team)

        with pytest.raises(ConflictError, match="Dismiss them as lead first"):
            teams.remove(ben, team, self._membership(team, lead).id, "Gone.")
        db.session.rollback()
        assert self._membership(team, lead).status == teams.ACTIVE

    def test_not_even_by_another_lead_in_one_step(self, app):
        team, lead = _led()
        other = _member(team, "olga@example.com", "Olga")
        teams.grant_team_role(None, team, other, teams.ROLE_LEAD)
        db.session.commit()

        with pytest.raises(ConflictError, match="Dismiss them as lead first"):
            teams.remove(lead, team, self._membership(team, other).id, "Gone.")
        db.session.rollback()

        teams.dismiss_lead(lead, team, other.id)
        teams.remove(lead, team, self._membership(team, other).id, "Gone.")
        db.session.commit()
        assert self._membership(team, other).status == teams.ENDED

    def test_not_a_treasurer_by_somebody_holding_less(self, app):
        team, lead = _led()
        ben = self._remover(team)
        tim = _member(team, "tim@example.com", "Tim")
        teams.grant_team_role(None, team, tim, teams.ROLE_TREASURER)
        db.session.commit()

        with pytest.raises(ConflictError, match="hold more in this team than you do"):
            teams.remove(ben, team, self._membership(team, tim).id, "Gone.")
        db.session.rollback()
        # A lead holds as much, and may.
        teams.remove(lead, team, self._membership(team, tim).id, "Gone.")
        db.session.commit()
        assert self._membership(team, tim).status == teams.ENDED

    def test_a_plain_member_still_can_be(self, app):
        team, _lead = _led()
        ben = self._remover(team)
        anna = _member(team)

        teams.remove(ben, team, self._membership(team, anna).id, "Never came.")
        db.session.commit()
        assert self._membership(team, anna).status == teams.ENDED

    def test_the_person_page_says_why_instead_of_the_button(self, app, client):
        team, lead = _led()
        ben = self._remover(team)
        _login(client, ben.id)

        page = client.get(f"{API}/people/{lead.id}").get_json()
        assert page["may_remove"] is True
        assert page["remove_blocked"] == "This is a lead of the team. Dismiss them as lead first."

        refused = client.post(f"{API}/memberships/{self._membership(team, lead).id}/remove", json={"reason": "Gone."})
        assert refused.status_code == 409
