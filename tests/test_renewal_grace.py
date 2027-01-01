"""A renewal Stripe is still collecting does not end the membership.

Everybody renews on Jan 1. A SEPA debit started then is confirmed days later,
and the ledger only records the new year once it is -- so everybody paying by
SEPA stopped being a member at midnight: shut out of the forum, moved to its
inactive group and back, and then welcomed to the association all over again
when the money arrived.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from conftest import Member, clock, db, make_member, periods
from test_webhook import post_event
from aeronautics_members.blueprints import webhook as webhook_module
from aeronautics_members.db_models import MembershipPeriod
from aeronautics_members.services.membership import (
    RENEWAL_GRACE_DAYS,
    member_has_active_access,
)

YEAR_END = date(2026, 12, 31)
NEW_YEAR = date(2027, 1, 1)


def _ts(day):
    return int(datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def today(monkeypatch):
    """The membership date, settable. Everything reads it through the clock."""
    current = {"day": date(2026, 12, 20)}
    monkeypatch.setattr(
        clock, "get_membership_now",
        lambda: datetime(current["day"].year, current["day"].month, current["day"].day, 12,
                         tzinfo=ZoneInfo("Europe/Vienna")),
    )
    return current


@pytest.fixture(autouse=True)
def stripe_unreachable(monkeypatch):
    """Stripe is not asked for real: by default it cannot be reached (_stripe_has_it answers)."""
    import stripe

    def unreachable(*_a, **_k):
        raise stripe.APIConnectionError("not in tests")

    monkeypatch.setattr("stripe.Subscription.retrieve", unreachable)


@pytest.fixture
def welcomes(monkeypatch):
    sent = []
    monkeypatch.setattr(
        webhook_module, "send_member_welcome_email", lambda app, member, *a, **k: sent.append(member.id),
    )
    return sent


def _renewing_member(**overrides):
    fields = dict(
        payment_status="paid", is_active=True,
        stripe_customer_id="cus_s", stripe_subscription_id="sub_s",
        membership_starts_on=date(2026, 3, 1), membership_ends_on=YEAR_END,
        renewal_due_on=NEW_YEAR,
    )
    fields.update(overrides)
    member = make_member(email="sepa@example.com", **fields)
    member.created_at = datetime(2026, 3, 1, tzinfo=timezone.utc)
    periods.grant_period(
        member, date(2026, 3, 1), YEAR_END, MembershipPeriod.REASON_PAID,
        stripe_invoice_id="in_2026", stripe_subscription_id="sub_s",
    )
    db.session.commit()
    return member


def _renewed_by_stripe(client, monkeypatch):
    post_event(client, monkeypatch, {
        "id": "evt_renewed", "type": "customer.subscription.updated", "created": _ts(NEW_YEAR),
        "data": {"object": {
            "id": "sub_s", "customer": "cus_s", "status": "active", "cancel_at_period_end": False,
            "collection_method": "charge_automatically",
            "current_period_start": _ts(NEW_YEAR), "current_period_end": _ts(date(2028, 1, 1)),
            "items": {"data": [{"current_period_start": _ts(NEW_YEAR),
                                "current_period_end": _ts(date(2028, 1, 1))}]},
            "metadata": {"activation_mode": "paid_now"},
        }},
    })
    post_event(client, monkeypatch, {
        "id": "evt_debit_started", "type": "payment_intent.processing", "created": _ts(NEW_YEAR),
        "data": {"object": {"id": "pi_2027", "customer": "cus_s"}},
    })


def _access(member):
    return member_has_active_access(db.session.get(Member, member.id))


class TestWhileTheDebitClears:
    def test_they_stay_a_member(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        assert _access(member) is True

        today["day"] = date(2027, 1, 8)
        assert _access(member) is True

    def test_and_are_not_welcomed_again_when_it_clears(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        today["day"] = date(2027, 1, 8)

        post_event(client, monkeypatch, {
            "id": "evt_cleared", "type": "invoice.paid", "created": _ts(date(2027, 1, 8)),
            "data": {"object": {
                "id": "in_2027", "customer": "cus_s", "subscription": "sub_s",
                "billing_reason": "subscription_cycle", "total": 3000, "amount_paid": 3000,
                "status_transitions": {"paid_at": _ts(date(2027, 1, 8))}, "created": _ts(NEW_YEAR),
                "lines": {"data": [{"period": {"start": _ts(NEW_YEAR)}}]},
            }},
        })

        assert _access(member) is True
        assert welcomes == []

    def test_not_for_ever(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)

        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS)
        assert _access(member) is True
        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS + 1)
        assert _access(member) is False


def _declined(client, monkeypatch, day, event_id="evt_declined"):
    post_event(client, monkeypatch, {
        "id": event_id, "type": "invoice.payment_failed", "created": _ts(day),
        "data": {"object": {"id": "in_2027", "customer": "cus_s", "subscription": "sub_s"}},
    })


def _stripe_gave_up(client, monkeypatch, day):
    post_event(client, monkeypatch, {
        "id": "evt_gave_up", "type": "customer.subscription.deleted", "created": _ts(day),
        "data": {"object": {
            "id": "sub_s", "customer": "cus_s", "status": "canceled", "cancel_at_period_end": False,
            "cancellation_details": {"reason": "payment_failed"}, "metadata": {"activation_mode": "paid_now"},
        }},
    })


class TestWhileStripeRetriesADeclinedRenewal:
    """Decided 2026-12-28: a declined card or a bounced debit gets the same 21 days while
    Stripe tries again -- before, it ended the membership, and the person's paid teams,
    that same night."""

    def test_they_stay_a_member(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, NEW_YEAR)

        assert db.session.get(Member, member.id).payment_status == "failed"
        assert _access(member) is True
        today["day"] = date(2027, 1, 15)
        assert _access(member) is True

    def test_a_retry_that_works_keeps_them_and_does_not_welcome_them(self, app, client, monkeypatch, today,
                                                                     welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, NEW_YEAR)
        today["day"] = date(2027, 1, 5)

        post_event(client, monkeypatch, {
            "id": "evt_retried", "type": "invoice.paid", "created": _ts(date(2027, 1, 5)),
            "data": {"object": {
                "id": "in_2027", "customer": "cus_s", "subscription": "sub_s",
                "billing_reason": "subscription_cycle", "total": 3000, "amount_paid": 3000,
                "status_transitions": {"paid_at": _ts(date(2027, 1, 5))}, "created": _ts(NEW_YEAR),
                "lines": {"data": [{"period": {"start": _ts(NEW_YEAR)}}]},
            }},
        })

        today["day"] = date(2027, 6, 1)  # long past the 21 days: the new year is recorded
        assert _access(member) is True
        assert welcomes == []

    def test_not_after_21_days(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, NEW_YEAR)

        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS)
        assert _access(member) is True
        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS + 1)
        assert _access(member) is False

    def test_ends_when_stripe_gives_up_and_cancels(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, NEW_YEAR)
        today["day"] = date(2027, 1, 10)

        _stripe_gave_up(client, monkeypatch, date(2027, 1, 10))

        assert _access(member) is False
        assert db.session.get(Member, member.id).membership_ends_on == YEAR_END

    def test_ends_when_stripe_gives_up_and_marks_it_unpaid(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, NEW_YEAR)
        today["day"] = date(2027, 1, 10)

        post_event(client, monkeypatch, {
            "id": "evt_unpaid", "type": "customer.subscription.updated", "created": _ts(date(2027, 1, 10)),
            "data": {"object": {
                "id": "sub_s", "customer": "cus_s", "status": "unpaid", "cancel_at_period_end": False,
                "collection_method": "charge_automatically", "metadata": {"activation_mode": "paid_now"},
            }},
        })

        assert _access(member) is False

    def test_also_when_the_first_try_fails_and_stripe_never_says_active(self, app, client, monkeypatch, today,
                                                                         welcomes):
        """Codex on PR #107: a card declined right at renewal leaves the subscription past_due
        for the new year without an "active" update first, so the cached end stayed at
        31 December and the grace never started."""
        member = _renewing_member()
        today["day"] = NEW_YEAR

        post_event(client, monkeypatch, {
            "id": "evt_declined_at_once", "type": "invoice.payment_failed", "created": _ts(NEW_YEAR),
            "data": {"object": {
                "id": "in_2027", "customer": "cus_s", "subscription": "sub_s",
                "billing_reason": "subscription_cycle", "next_payment_attempt": _ts(date(2027, 1, 4)),
                "lines": {"data": [{"period": {"start": _ts(NEW_YEAR), "end": _ts(date(2028, 1, 1))}}]},
            }},
        })

        assert _access(member) is True
        today["day"] = date(2027, 1, 15)
        assert _access(member) is True

    def test_the_last_failure_arriving_after_the_cancellation_does_not_start_it_again(
            self, app, client, monkeypatch, today, welcomes):
        """Codex on PR #107: Stripe's last failed attempt and its cancellation come at about
        the same time, in either order. The last one has no next attempt."""
        member = _renewing_member()
        today["day"] = date(2027, 1, 20)
        _stripe_gave_up(client, monkeypatch, date(2027, 1, 20))

        post_event(client, monkeypatch, {
            "id": "evt_last_try", "type": "invoice.payment_failed", "created": _ts(date(2027, 1, 20)),
            "data": {"object": {
                "id": "in_2027", "customer": "cus_s", "subscription": "sub_s",
                "billing_reason": "subscription_cycle", "next_payment_attempt": None,
                "lines": {"data": [{"period": {"start": _ts(NEW_YEAR), "end": _ts(date(2028, 1, 1))}}]},
            }},
        })

        db.session.refresh(member)
        assert member.membership_ends_on == YEAR_END
        assert _access(member) is False

    def test_also_when_stripe_only_says_past_due(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR

        post_event(client, monkeypatch, {
            "id": "evt_past_due", "type": "customer.subscription.updated", "created": _ts(NEW_YEAR),
            "data": {"object": {
                "id": "sub_s", "customer": "cus_s", "status": "past_due", "cancel_at_period_end": False,
                "collection_method": "charge_automatically",
                "current_period_start": _ts(NEW_YEAR), "current_period_end": _ts(date(2028, 1, 1)),
                "items": {"data": [{"current_period_start": _ts(NEW_YEAR),
                                    "current_period_end": _ts(date(2028, 1, 1))}]},
                "metadata": {"activation_mode": "paid_now"},
            }},
        })
        _declined(client, monkeypatch, NEW_YEAR)

        assert _access(member) is True

    def test_the_nightly_check_ends_it_when_stripe_has_given_up(self, app, today):
        """Whatever arrived late or never: Stripe's subscription, read at night, says it gave up."""
        from aeronautics_members.services.billing import sync_member_subscription_state_from_subscription

        member = _renewing_member()
        member.membership_ends_on = date(2027, 12, 31)  # a late past_due moved it on
        member.payment_status = "failed"
        today["day"] = date(2027, 1, 20)

        sync_member_subscription_state_from_subscription(member, {
            "id": "sub_s", "customer": "cus_s", "status": "canceled", "cancel_at_period_end": False,
            "cancellation_details": {"reason": "payment_failed"}, "metadata": {"activation_mode": "paid_now"},
        })

        assert member.membership_ends_on == YEAR_END

    def test_not_for_a_year_that_does_not_follow_the_last_one(self, app, today):
        """The cached end only moves for the year straight after the recorded one."""
        from aeronautics_members.services.membership import renewal_attempted

        member = _renewing_member()
        assert renewal_attempted(member, 2029) is False
        assert renewal_attempted(member, 2027) is True
        assert member.membership_ends_on == date(2027, 12, 31)

    def test_a_first_payment_that_fails_gets_none(self, app, client, monkeypatch, today, welcomes):
        """Nothing was ever paid, so there is no year to carry on from."""
        today["day"] = date(2026, 5, 4)
        member = make_member(email="first@example.com", payment_status="processing",
                             stripe_customer_id="cus_s", stripe_subscription_id="sub_s",
                             membership_starts_on=date(2026, 5, 4), membership_ends_on=YEAR_END)
        db.session.commit()

        _declined(client, monkeypatch, date(2026, 5, 4))

        assert _access(member) is False


class TestTheirTeams:
    """Audit finding M16: the night's run ended every paid team of somebody whose renewal
    was declined, and cancelled the team subscriptions without refund."""

    def _in_a_paid_team(self, member):
        from aeronautics_members.db_models import TeamMembership
        from aeronautics_members.services import teams
        from test_teams_foundation import _team

        teams.save_team_settings(None, enabled=True, label_singular="", label_plural="")
        team = _team("Rocket")
        db.session.add(TeamMembership(team=team, user=member.user, status=teams.ACTIVE,
                                      payment_mode="subscription", stripe_subscription_id="sub_team",
                                      paid_until=date(2027, 3, 31)))
        db.session.commit()

    def test_stay_while_stripe_retries_and_end_when_the_grace_is_over(self, app, client, monkeypatch, today,
                                                                      welcomes):
        from aeronautics_members.db_models import TeamMembership
        from aeronautics_members.services import payments, teams

        cancelled = []
        monkeypatch.setattr(payments, "cancel_subscription",
                            lambda sid, reason=None: cancelled.append(sid) or True)
        member = _renewing_member()
        self._in_a_paid_team(member)
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, NEW_YEAR)

        today["day"] = date(2027, 1, 2)
        assert teams.end_lapsed_team_memberships() == 0
        assert cancelled == []

        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS + 1)
        assert teams.end_lapsed_team_memberships() == 1
        assert db.session.query(TeamMembership).one().status == teams.ENDED
        assert cancelled == ["sub_team"]


class TestWhoDoesNotGetIt:
    def test_not_before_stripe_has_renewed_anything(self, app, today):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        assert _access(member) is False

    def test_not_somebody_who_cancelled(self, app, today):
        member = _renewing_member(cancel_at_period_end=True, membership_ends_on=date(2027, 12, 31))
        today["day"] = NEW_YEAR
        assert _access(member) is False

    def test_not_after_a_revoked_year(self, app, today):
        """A lost chargeback must still end access."""
        member = _renewing_member(membership_ends_on=date(2027, 12, 31))
        periods.revoke_period(member.membership_periods[0], "chargeback")
        db.session.commit()
        today["day"] = NEW_YEAR
        assert _access(member) is False

    def test_not_without_a_subscription(self, app, today):
        """Nobody is collecting anything."""
        member = _renewing_member(stripe_subscription_id=None, membership_ends_on=date(2027, 12, 31))
        today["day"] = NEW_YEAR
        assert _access(member) is False


class TestTheWelcomeIsForJoining:
    def test_a_first_invoice_still_welcomes(self, app, client, monkeypatch, today, welcomes):
        today["day"] = date(2026, 5, 4)
        member = make_member(email="first@example.com", payment_status="unpaid",
                             stripe_customer_id="cus_f", stripe_subscription_id="sub_f")
        member.created_at = datetime(2026, 5, 4, tzinfo=timezone.utc)
        db.session.commit()

        post_event(client, monkeypatch, {
            "id": "evt_first", "type": "invoice.paid", "created": _ts(date(2026, 5, 4)),
            "data": {"object": {
                "id": "in_first", "customer": "cus_f", "subscription": "sub_f",
                "billing_reason": "subscription_create", "total": 2000, "amount_paid": 2000,
                "status_transitions": {"paid_at": _ts(date(2026, 5, 4))}, "created": _ts(date(2026, 5, 4)),
                "lines": {"data": [{"period": {"start": _ts(date(2026, 5, 4))}}]},
            }},
        })

        assert welcomes == [member.id]


# --- Found by the second round of reviews on PR #107 -------------------------------------------

def _stripe_has_it(monkeypatch, status, reason=None):
    """What Stripe answers now, when the portal asks for the subscription."""
    live = {
        "id": "sub_s", "customer": "cus_s", "status": status, "cancel_at_period_end": False,
        "collection_method": "charge_automatically",
        "current_period_start": _ts(NEW_YEAR), "current_period_end": _ts(date(2028, 1, 1)),
        "items": {"data": [{"current_period_start": _ts(NEW_YEAR), "current_period_end": _ts(date(2028, 1, 1))}]},
        "cancellation_details": {"reason": reason}, "metadata": {"activation_mode": "paid_now"},
    }
    monkeypatch.setattr("stripe.Subscription.retrieve", lambda subscription_id, *a, **k: live)


def _past_due(client, monkeypatch, event_id="evt_past_due"):
    post_event(client, monkeypatch, {
        "id": event_id, "type": "customer.subscription.updated", "created": _ts(NEW_YEAR),
        "data": {"object": {
            "id": "sub_s", "customer": "cus_s", "status": "past_due", "cancel_at_period_end": False,
            "collection_method": "charge_automatically",
            "current_period_start": _ts(NEW_YEAR), "current_period_end": _ts(date(2028, 1, 1)),
            "items": {"data": [{"current_period_start": _ts(NEW_YEAR), "current_period_end": _ts(date(2028, 1, 1))}]},
            "metadata": {"activation_mode": "paid_now"},
        }},
    })


def _renewal_failed(client, monkeypatch, event_id="evt_failed", next_attempt=True):
    post_event(client, monkeypatch, {
        "id": event_id, "type": "invoice.payment_failed", "created": _ts(NEW_YEAR),
        "data": {"object": {
            "id": "in_2027", "customer": "cus_s", "subscription": "sub_s",
            "billing_reason": "subscription_cycle",
            "next_payment_attempt": _ts(date(2027, 1, 4)) if next_attempt else None,
            "lines": {"data": [{"period": {"start": _ts(NEW_YEAR), "end": _ts(date(2028, 1, 1))}}]},
        }},
    })


class TestOnlyARealRenewal:
    def test_not_for_a_rejoin_whose_first_payment_fails(self, app, today):
        """Ended on 31 December, rejoined on 5 January with a new subscription that the card
        then declines: the year before was paid by the old one."""
        member = _renewing_member(stripe_subscription_id="sub_rejoin", payment_status="failed",
                                  is_active=False, membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 5)
        assert _access(member) is False

    def test_not_for_the_first_charge_after_the_free_months(self, app, today):
        """Joined in October for free; the first real payment, on 1 January, is declined."""
        member = make_member(email="october@example.com", payment_status="failed", is_active=True,
                             stripe_customer_id="cus_o", stripe_subscription_id="sub_o",
                             membership_starts_on=date(2026, 10, 15), membership_ends_on=date(2027, 12, 31))
        periods.grant_period(member, date(2026, 10, 15), YEAR_END, MembershipPeriod.REASON_FREE_PERIOD,
                             stripe_subscription_id="sub_o")
        db.session.commit()
        today["day"] = date(2027, 1, 5)
        assert _access(member) is False

        member.payment_status = "processing"  # a debit still clearing is not refused
        assert _access(member) is True


class TestLateAndOutOfOrder:
    def test_an_earlier_failure_redelivered_after_the_cancellation(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = date(2027, 1, 10)
        _stripe_gave_up(client, monkeypatch, date(2027, 1, 10))
        _stripe_has_it(monkeypatch, "canceled", "payment_failed")

        _renewal_failed(client, monkeypatch, event_id="evt_old_failure")

        assert db.session.get(Member, member.id).membership_ends_on == YEAR_END
        assert _access(member) is False

    def test_a_past_due_update_arriving_after_the_cancellation(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = date(2027, 1, 10)
        _stripe_gave_up(client, monkeypatch, date(2027, 1, 10))
        _stripe_has_it(monkeypatch, "canceled", "payment_failed")

        _past_due(client, monkeypatch, event_id="evt_late_past_due")

        assert db.session.get(Member, member.id).membership_ends_on == YEAR_END
        assert _access(member) is False


class TestWhenTheGraceRunsOut:
    def test_without_stripe_saying_anything_final(self, app, client, monkeypatch, today, welcomes):
        """Only past_due ever came; Stripe retries longer than 21 days, or leaves it past due."""
        from aeronautics_members.services.membership import sync_member_active_state

        member = _renewing_member()
        today["day"] = NEW_YEAR
        _stripe_has_it(monkeypatch, "past_due")
        _past_due(client, monkeypatch)
        member = db.session.get(Member, member.id)
        assert member.payment_status == "failed" and _access(member) is True

        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS + 1)
        assert sync_member_active_state(member) is True

        assert member.is_active is False and _access(member) is False
        assert member.membership_ends_on == YEAR_END and member.renewal_due_on == NEW_YEAR

    def test_the_dates_go_back_when_stripe_gives_up(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        member.membership_starts_on, member.renewal_due_on = NEW_YEAR, date(2028, 1, 1)
        member.membership_ends_on = date(2027, 12, 31)
        db.session.commit()
        today["day"] = date(2027, 1, 20)

        _stripe_gave_up(client, monkeypatch, date(2027, 1, 20))

        member = db.session.get(Member, member.id)
        assert (member.membership_starts_on, member.membership_ends_on, member.renewal_due_on) == (
            date(2026, 3, 1), YEAR_END, NEW_YEAR)

    def test_the_account_page_says_what_is_paid_for(self, app, today):
        from aeronautics_members.api.account import _deletion

        member = _renewing_member(payment_status="failed", membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 5)
        note, _ = _deletion(member)
        assert "paid until 31.12.2026" in note.text

    def test_the_card_shows_what_is_paid_and_no_renewal_day(self, app, today):
        from aeronautics_members.api.account import _membership

        member = _renewing_member(payment_status="failed", membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 5)
        card = _membership(member, None)
        assert card.ends_on == YEAR_END and card.renews_on is None

    def test_cancelled_outright_during_the_grace(self, app, client, monkeypatch, today, welcomes):
        """Cancelled by the member or an admin, not by Stripe's retries: the year is not coming."""
        member = _renewing_member(payment_status="failed", membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 8)
        post_event(client, monkeypatch, {
            "id": "evt_cancelled", "type": "customer.subscription.deleted", "created": _ts(date(2027, 1, 8)),
            "data": {"object": {
                "id": "sub_s", "customer": "cus_s", "status": "canceled", "cancel_at_period_end": False,
                "cancellation_details": {"reason": "cancellation_requested"},
                "metadata": {"activation_mode": "paid_now"},
            }},
        })
        member = db.session.get(Member, member.id)
        assert member.membership_ends_on == YEAR_END
        assert member.is_active is False and _access(member) is False


class TestTheRenewalDayShown:
    """Seen on the test server (2026-12-29): an ended membership still said "Renews 01.01.2027"."""

    @pytest.mark.parametrize("status, ends_on, shown", [
        ("paid", YEAR_END, True),
        ("free_period", YEAR_END, True),
        ("canceled", YEAR_END, False),
        ("failed", YEAR_END, False),
        ("expired", date(2026, 12, 28), False),
    ])
    def test_only_when_it_will_renew(self, app, today, status, ends_on, shown):
        from aeronautics_members.api.account import _membership

        member = make_member(email=f"{status}@example.com", payment_status=status, is_active=status != "expired",
                             membership_ends_on=ends_on, renewal_due_on=NEW_YEAR)
        today["day"] = date(2026, 12, 29)
        assert (_membership(member, None).renews_on == NEW_YEAR) is shown


class TestASepaRetry:
    """Decided 2026-12-29: one SEPA retry about a week after a bounce, which itself can take up
    to ten days -- so its result comes about day 27, and must still count."""

    def test_the_retrys_result_still_counts(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        today["day"] = date(2027, 1, 11)              # the first debit bounced
        _declined(client, monkeypatch, date(2027, 1, 11))
        member = db.session.get(Member, member.id)
        member.payment_status = "processing"           # the retry, a week later, on its way
        db.session.commit()

        today["day"] = date(2027, 1, 27)
        assert _access(member) is True

    def test_but_not_for_ever(self, app, client, monkeypatch, today, welcomes):
        member = _renewing_member()
        today["day"] = NEW_YEAR
        _renewed_by_stripe(client, monkeypatch)
        _declined(client, monkeypatch, date(2027, 1, 11))

        today["day"] = YEAR_END + timedelta(days=35)
        assert _access(member) is True
        today["day"] = YEAR_END + timedelta(days=36)
        assert _access(member) is False


class TestWhatThePagesSayWhileStripeRetries:
    """Seen on the live site (2027-01-01): declined renewals read "Paid until 31.12.2027" and "No,
    it ends with the paid period" on the admin pages, while Stripe was still trying."""

    def _declined_member(self, today):
        member = _renewing_member(payment_status="failed", membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 1)
        return member

    def test_the_admin_account_page(self, app, client, today):
        from api_helpers import signed_in
        from test_admin_reviews import _staff

        member = self._declined_member(today)
        signed_in(client, _staff("boss@example.org", "admin"))

        membership = client.get(f"/api/v1/admin/accounts/{member.user_id}").get_json()["membership"]

        assert membership["ends_on"] == YEAR_END.isoformat()
        assert membership["renews_on"] is None and membership["payment_retried"] is True

    def test_the_accounts_list(self, app, client, today):
        from api_helpers import signed_in
        from test_admin_reviews import _staff

        member = self._declined_member(today)
        signed_in(client, _staff("boss@example.org", "admin"))

        rows = client.get("/api/v1/admin/accounts").get_json()["items"]
        row = next(r for r in rows if r["id"] == member.user_id)
        assert row["membership_until"] == YEAR_END.isoformat()

    def test_the_members_own_page(self, app, today):
        from aeronautics_members.api.account import _membership

        card = _membership(self._declined_member(today), None)
        assert card.ends_on == YEAR_END and card.payment_retried is True

    def test_not_once_the_grace_is_over(self, app, today):
        from aeronautics_members.api.account import _membership

        member = self._declined_member(today)
        today["day"] = YEAR_END + timedelta(days=RENEWAL_GRACE_DAYS + 1)
        assert _membership(member, None).payment_retried is False

    def test_not_for_a_member_from_before_the_ledger(self, app, today):
        """A second opinion: without recorded periods there is no grace, so no "being retried"."""
        from aeronautics_members.services.membership import payment_being_retried

        member = make_member(email="legacy@example.com", payment_status="failed", is_active=True,
                             membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 5)
        assert payment_being_retried(member) is False

    def test_the_list_shows_what_is_paid_whatever_the_status(self, app, client, today):
        """The cached end also runs ahead for a renewal whose invoice.paid was missed."""
        from api_helpers import signed_in
        from test_admin_reviews import _staff

        member = _renewing_member(payment_status="paid", membership_ends_on=date(2027, 12, 31))
        today["day"] = date(2027, 1, 1)
        signed_in(client, _staff("boss@example.org", "admin"))

        rows = client.get("/api/v1/admin/accounts").get_json()["items"]
        assert next(r for r in rows if r["id"] == member.user_id)["membership_until"] == YEAR_END.isoformat()
