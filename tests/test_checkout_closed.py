"""Paying for a membership by card or SEPA on 30 and 31 December (audit M14).

Stripe's Checkout refuses a trial that ends less than 48 hours away, and a membership's trial
ends on 1 January: on the year's last two days every payment page failed with Stripe's error.
Now a signup goes ahead as always and only its payment waits, with a message saying to finish
it with Resume payment from 1 January (decided 2026-12-28: "we can still let the people sign up
for the membership, but only refuse the payment itself").
"""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from api_helpers import said, send, signed_in  # noqa: F401
from conftest import clock, db
from aeronautics_members.db_models import Member
from aeronautics_members.services import billing, signup as signup_service
from aeronautics_members.services.billing import can_resume_payment
from aeronautics_members.services.membership import checkout_closed_until
from test_api_signup import FORM

VIENNA = ZoneInfo("Europe/Vienna")


def _at(monkeypatch, moment):
    """The portal's clock at ``moment`` (Vienna time)."""
    monkeypatch.setattr(clock, "get_now_utc", lambda: moment.astimezone(timezone.utc))
    monkeypatch.setattr(clock, "get_membership_now", lambda: moment.astimezone(VIENNA))


@pytest.fixture
def quiet(monkeypatch):
    """No mail, no forum; Stripe is not to be asked on the closed days, so asking it fails."""
    monkeypatch.setattr(signup_service, "send_email_verification_email", lambda *a, **k: True)
    monkeypatch.setattr(signup_service, "send_work_email_verification_email", lambda *a, **k: True)
    monkeypatch.setattr(billing, "get_open_checkout_session", lambda member: None)

    def asked(*_a, **_k):
        raise AssertionError("Stripe was asked for a payment page")

    monkeypatch.setattr(billing, "apply_runtime_stripe_config", asked)


class TestWhenItIsClosed:
    @pytest.mark.parametrize("moment, closed", [
        (datetime(2026, 12, 29, 22, 59, tzinfo=VIENNA), False),
        (datetime(2026, 12, 29, 23, 0, tzinfo=VIENNA), True),   # 49 hours before midnight
        (datetime(2026, 12, 30, 12, 0, tzinfo=VIENNA), True),
        (datetime(2026, 12, 31, 23, 59, tzinfo=VIENNA), True),
        (datetime(2027, 1, 1, 0, 0, tzinfo=VIENNA), False),
        (datetime(2026, 7, 1, 12, 0, tzinfo=VIENNA), False),
    ])
    def test_the_last_two_days_of_the_year(self, moment, closed):
        assert (checkout_closed_until(moment.astimezone(timezone.utc)) is not None) is closed

    def test_it_says_until_when(self):
        assert checkout_closed_until(datetime(2026, 12, 30, 12, tzinfo=VIENNA)) == date(2027, 1, 1)


class TestJoiningThen:
    def test_the_signup_is_saved_and_the_payment_waits(self, app, client, monkeypatch, quiet):
        _at(monkeypatch, datetime(2026, 12, 30, 15, 0, tzinfo=VIENNA))

        response = client.post("/api/v1/signup", json=FORM)

        assert response.status_code == 200
        assert response.get_json()["go_to"] == "/account"
        member = db.session.execute(db.select(Member).filter_by(email_private="nora@example.com")).scalar_one()
        assert member.payment_status == "pending_checkout" and not member.stripe_customer_id
        assert can_resume_payment(member)
        message = said(client)
        assert "last days of the year" in message and "01.01.2027" in message
        assert "Resume payment" in message

    def test_resume_payment_then_says_when_instead_of_failing(self, app, client, monkeypatch, quiet):
        _at(monkeypatch, datetime(2026, 12, 30, 15, 0, tzinfo=VIENNA))
        client.post("/api/v1/signup", json=FORM)

        response = send(client, "POST", "/api/v1/account/payment")

        assert response.status_code >= 400
        error = response.get_json()["error"]
        assert error["code"] == "checkout_closed" and "01.01.2027" in error["message"]

    def test_from_1_january_the_payment_page_is_asked_for_again(self, app, client, monkeypatch, quiet):
        _at(monkeypatch, datetime(2026, 12, 30, 15, 0, tzinfo=VIENNA))
        client.post("/api/v1/signup", json=FORM)
        member = db.session.execute(db.select(Member).filter_by(email_private="nora@example.com")).scalar_one()
        _at(monkeypatch, datetime(2027, 1, 1, 9, 0, tzinfo=VIENNA))

        with pytest.raises(AssertionError, match="Stripe was asked"):
            billing.create_checkout_session_for_member(member)

    def test_rejoining_is_told_to_rejoin(self, app, client, monkeypatch, quiet):
        from conftest import make_member

        _at(monkeypatch, datetime(2026, 12, 31, 10, 0, tzinfo=VIENNA))
        member = make_member(email="back@example.com", payment_status="expired", stripe_customer_id="cus_b",
                             membership_ends_on=date(2025, 12, 31))
        monkeypatch.setattr("aeronautics_members.services.account.find_live_stripe_subscription", lambda m: None)

        response = send(signed_in(client, member.user), "POST", "/api/v1/account/rejoin", {})

        error = response.get_json()["error"]
        assert error["code"] == "checkout_closed" and "Rejoin" in error["message"]


def test_the_year_turning_while_it_is_refused(app, monkeypatch):
    """Refused at 23:59:59, the message made after midnight: the first wording, not a crash."""
    from aeronautics_members.services import ExternalServiceError

    monkeypatch.setattr(signup_service, "checkout_closed_until", lambda: None)
    message = signup_service._closed_message(ExternalServiceError("Closed until 01.01.2027.", code="checkout_closed"),
                                             "Then resume.")
    assert message == "Closed until 01.01.2027."
