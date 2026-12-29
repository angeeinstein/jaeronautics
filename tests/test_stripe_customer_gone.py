"""A member whose Stripe customer was deleted in Stripe (seen on the test server, 2026-12-29:
test customers deleted in a clean-up on 1 October). Deleting a customer ends its subscriptions,
which can still be read; the billing page cannot be opened for it any more.

Before: Manage billing said "unavailable, try again later" for ever, and Sync with Stripe found
the ended subscription and kept the dead reference. Now both drop it, and the account page
stops offering a billing page.
"""
from datetime import date

import pytest
import stripe

from api_helpers import send, signed_in
from conftest import db, make_member
from aeronautics_members.db_models import AuditLog, Member
from aeronautics_members.services import billing

YEAR_END = date(date.today().year, 12, 31)


@pytest.fixture
def member(app):
    return make_member(email="gone@example.com", payment_status="canceled", is_active=True,
                       stripe_customer_id="cus_gone", stripe_subscription_id="sub_gone",
                       membership_ends_on=YEAR_END, renewal_due_on=date(date.today().year + 1, 1, 1))


@pytest.fixture(autouse=True)
def stripe_has_the_ended_subscription(monkeypatch):
    """By default Stripe still shows the subscription, ended, of a customer that is gone, with
    no paid invoices; a test changes what it needs. Nothing goes to Stripe for real."""
    monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid, *a, **k: {
        "id": "sub_gone", "customer": "cus_gone", "status": "canceled"})
    monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})
    monkeypatch.setattr(stripe.Invoice, "list", lambda *a, **k: {"data": []})


def _no_such_customer(*_a, **_k):
    raise stripe.InvalidRequestError("No such customer: 'cus_gone'", param="customer", code="resource_missing")


def test_manage_billing_says_so_and_forgets_it(client, member, monkeypatch):
    monkeypatch.setattr(stripe.billing_portal.Session, "create", _no_such_customer)

    response = send(signed_in(client, member.user), "POST", "/api/v1/account/billing")

    assert response.status_code == 409
    error = response.get_json()["error"]
    assert error["code"] == "billing_gone" and "no longer with our payment provider" in error["message"]
    member = db.session.get(Member, member.id)
    assert member.stripe_customer_id is None and member.stripe_subscription_id is None
    assert db.session.query(AuditLog).filter_by(event_type="stripe_customer_gone").count() == 1
    assert member.membership_ends_on == YEAR_END  # the paid year is not touched


@pytest.mark.parametrize("subscription_still_readable", [True, False])
def test_manage_billing_records_a_missed_cancellation(client, member, monkeypatch, subscription_still_readable):
    """Codex on PR #108: the deletion's webhook never came, so the member still reads as paid;
    after Manage billing nothing would renew, but the page went on saying it does."""
    from aeronautics_members.services.membership import renewal_shown_on

    member.payment_status = "paid"
    db.session.commit()
    monkeypatch.setattr(stripe.billing_portal.Session, "create", _no_such_customer)
    if subscription_still_readable:
        monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid, *a, **k: {
            "id": "sub_gone", "customer": "cus_gone", "status": "canceled"})
        monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})
    else:
        def missing(*_a, **_k):
            raise stripe.InvalidRequestError("No such subscription", param="id", code="resource_missing")

        monkeypatch.setattr(stripe.Subscription, "retrieve", missing)
        monkeypatch.setattr(stripe.Subscription, "list", _no_such_customer)

    send(signed_in(client, member.user), "POST", "/api/v1/account/billing")

    member = db.session.get(Member, member.id)
    assert member.payment_status == "canceled" and member.stripe_customer_id is None
    assert member.membership_ends_on == YEAR_END and renewal_shown_on(member) is None


def test_a_first_payment_still_collecting_is_not_made_a_member(app, monkeypatch):
    """Codex on PR #108: a first SEPA debit still processing when the customer is deleted --
    nothing was paid, so it must not become "Subscription ended", which counts as a member."""
    from aeronautics_members.services.membership import member_has_active_access

    member = make_member(email="sepa-first@example.com", payment_status="processing", is_active=False,
                         stripe_customer_id="cus_gone", stripe_subscription_id="sub_gone",
                         membership_ends_on=YEAR_END)
    monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid, *a, **k: {
        "id": "sub_gone", "customer": "cus_gone", "status": "canceled"})
    monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})

    billing.get_latest_stripe_subscription_for_member(member)

    assert member.payment_status != "canceled" and member.stripe_customer_id is None
    assert member_has_active_access(member) is False


def test_when_stripe_cannot_be_asked_the_references_stay(client, member, monkeypatch):
    """Codex on PR #108: a paid year missing from the ledger can only be found while the portal
    still holds the subscription -- a passing Stripe error must not make it lose it."""
    year = date.today().year
    member.payment_status, member.membership_ends_on = "paid", date(year + 1, 12, 31)
    db.session.commit()
    monkeypatch.setattr(stripe.billing_portal.Session, "create", _no_such_customer)
    monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid, *a, **k: {
        "id": "sub_gone", "customer": "cus_gone", "status": "canceled"})
    monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})

    def busy(*_a, **_k):
        raise stripe.RateLimitError("too many requests")

    monkeypatch.setattr(stripe.Invoice, "list", busy)

    with pytest.raises(stripe.StripeError):
        billing.get_latest_stripe_subscription_for_member(member)
    assert member.stripe_customer_id == "cus_gone" and member.stripe_subscription_id == "sub_gone"
    db.session.rollback()

    response = send(signed_in(client, member.user), "POST", "/api/v1/account/billing")

    assert response.get_json()["error"]["code"] != "billing_gone"
    member = db.session.get(Member, member.id)
    assert member.stripe_customer_id == "cus_gone" and member.stripe_subscription_id == "sub_gone"


def test_other_stripe_errors_still_say_try_again(client, member, monkeypatch):
    def down(*_a, **_k):
        raise stripe.APIConnectionError("down")

    monkeypatch.setattr(stripe.billing_portal.Session, "create", down)

    response = send(signed_in(client, member.user), "POST", "/api/v1/account/billing")

    assert response.status_code >= 500 or response.get_json()["error"]["code"] != "billing_gone"
    assert db.session.get(Member, member.id).stripe_customer_id == "cus_gone"


class TestSyncWithStripe:
    def _subscription(self, monkeypatch, status):
        monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid, *a, **k: {
            "id": "sub_gone", "customer": "cus_gone", "status": status})

    def test_an_ended_subscription_of_a_deleted_customer(self, app, member, monkeypatch):
        member.payment_status = "paid"
        self._subscription(monkeypatch, "canceled")
        monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})

        assert billing.get_latest_stripe_subscription_for_member(member) is None
        assert member.stripe_customer_id is None and member.stripe_subscription_id is None

    def test_an_ex_member_costs_no_extra_request(self, app, member, monkeypatch):
        """Already recorded as ended: its customer is not looked up on every sync (Manage
        billing still finds a deleted one)."""
        self._subscription(monkeypatch, "canceled")

        def asked(*_a, **_k):
            raise AssertionError("asked Stripe for the customer")

        monkeypatch.setattr(stripe.Customer, "retrieve", asked)

        assert billing.get_latest_stripe_subscription_for_member(member)["id"] == "sub_gone"

    def test_a_missed_cancellation_is_recorded_first(self, app, member, monkeypatch):
        """Codex on PR #108: the deletion's webhook never came, so the member still reads as paid."""
        from aeronautics_members.services.membership import renewal_shown_on

        member.payment_status = "paid"
        db.session.commit()
        self._subscription(monkeypatch, "canceled")
        monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})

        assert billing.get_latest_stripe_subscription_for_member(member) is None
        assert member.payment_status == "canceled"
        assert member.stripe_customer_id is None and member.stripe_subscription_id is None
        assert member.membership_ends_on == YEAR_END and renewal_shown_on(member) is None

    def test_a_paid_year_the_ledger_missed_is_recorded_first(self, app, member, monkeypatch):
        """Codex on PR #108: the renewal's invoice.paid never came; the references must not go
        before that year is recorded, or nothing could repair it."""
        from datetime import datetime, timezone

        from aeronautics_members.db_models import MembershipPeriod
        from aeronautics_members.services import periods
        from aeronautics_members.services.periods import coverage_end

        year = date.today().year
        periods.grant_period(member, date(year, 1, 1), YEAR_END, MembershipPeriod.REASON_PAID,
                             stripe_invoice_id="in_this_year", stripe_subscription_id="sub_gone")
        member.payment_status, member.membership_ends_on = "paid", date(year + 1, 12, 31)
        db.session.commit()
        self._subscription(monkeypatch, "canceled")
        monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone", "deleted": True})
        start = int(datetime(year + 1, 1, 1, 6, tzinfo=timezone.utc).timestamp())
        monkeypatch.setattr(stripe.Invoice, "list", lambda *a, **k: {"data": [{
            "id": "in_next_year", "amount_paid": 1500, "status_transitions": {"paid_at": start},
            "lines": {"data": [{"period": {"start": start, "end": start + 365 * 86400}}]},
        }]})

        billing.get_latest_stripe_subscription_for_member(member)

        assert coverage_end(member) == date(year + 1, 12, 31)
        assert member.stripe_customer_id is None

    def test_an_ended_subscription_of_a_customer_still_there(self, app, member, monkeypatch):
        self._subscription(monkeypatch, "canceled")
        monkeypatch.setattr(stripe.Customer, "retrieve", lambda cid, *a, **k: {"id": "cus_gone"})

        assert billing.get_latest_stripe_subscription_for_member(member)["id"] == "sub_gone"
        assert member.stripe_customer_id == "cus_gone"

    def test_a_running_subscription_does_not_ask_for_the_customer(self, app, member, monkeypatch):
        self._subscription(monkeypatch, "active")

        def asked(*_a, **_k):
            raise AssertionError("asked Stripe for the customer")

        monkeypatch.setattr(stripe.Customer, "retrieve", asked)

        assert billing.get_latest_stripe_subscription_for_member(member)["id"] == "sub_gone"


class TestFoundByTheSecondReviews:
    """Haiku, Sonnet and Opus reviewing PR #108 (2026-12-29)."""

    def _renewing(self, status, ends_on):
        from aeronautics_members.db_models import MembershipPeriod
        from aeronautics_members.services import periods

        member = make_member(email=f"{status}@example.com", payment_status=status, is_active=True,
                             stripe_customer_id="cus_gone", stripe_subscription_id="sub_gone",
                             membership_ends_on=ends_on)
        last_year = date.today().year - 1
        periods.grant_period(member, date(last_year, 1, 1), date(last_year, 12, 31),
                             MembershipPeriod.REASON_PAID, stripe_invoice_id=f"in_{status}",
                             stripe_subscription_id="sub_gone")
        db.session.commit()
        return member

    @pytest.mark.parametrize("status", ["failed", "processing"])
    def test_deleted_while_a_renewal_was_being_collected(self, app, monkeypatch, status):
        """The year being collected is not coming: the cached end goes back, and the person is
        no longer counted as active (it stayed 31.12. of this year, is_active True)."""
        member = self._renewing(status, YEAR_END)

        billing.get_latest_stripe_subscription_for_member(member)

        assert member.membership_ends_on == date(date.today().year - 1, 12, 31)
        assert member.is_active is False and member.payment_status == "expired"
        assert member.stripe_customer_id is None

    def test_every_renewal_webhook_missed(self, app, monkeypatch):
        """Paid at Stripe, but neither invoice.paid nor the update came, so the cached end never
        moved: the paid invoices are asked for all the same before the references go."""
        from datetime import datetime, timezone

        from aeronautics_members.services.periods import coverage_end

        member = self._renewing("paid", date(date.today().year - 1, 12, 31))
        start = int(datetime(date.today().year, 1, 1, 6, tzinfo=timezone.utc).timestamp())
        monkeypatch.setattr(stripe.Invoice, "list", lambda *a, **k: {"data": [{
            "id": "in_this_year", "amount_paid": 1500, "status_transitions": {"paid_at": start},
            "lines": {"data": [{"period": {"start": start, "end": start + 365 * 86400}}]},
        }]})

        billing.get_latest_stripe_subscription_for_member(member)

        assert coverage_end(member) == YEAR_END and member.membership_ends_on == YEAR_END
        assert member.payment_status == "canceled" and member.is_active is True

    def test_a_rejoiners_first_payment_is_not_made_a_member(self, app, monkeypatch):
        """A paid year long ago, a new subscription whose first debit was still processing."""
        member = self._renewing("processing", YEAR_END)
        member.stripe_subscription_id = "sub_new"
        member.membership_periods[0].stripe_subscription_id = "sub_old"
        db.session.commit()
        monkeypatch.setattr(stripe.Subscription, "retrieve", lambda sid, *a, **k: {
            "id": "sub_new", "customer": "cus_gone", "status": "canceled"})

        billing.get_latest_stripe_subscription_for_member(member)

        assert member.payment_status != "canceled" and member.is_active is False

    def test_a_customer_stripe_does_not_know_changes_nothing(self, client, member, monkeypatch):
        """A wrong key or the other mode also answers "No such customer": only a deletion
        Stripe confirms ends anything."""
        member.payment_status = "paid"
        db.session.commit()
        monkeypatch.setattr(stripe.billing_portal.Session, "create", _no_such_customer)
        monkeypatch.setattr(stripe.Customer, "retrieve", _no_such_customer)

        response = send(signed_in(client, member.user), "POST", "/api/v1/account/billing")

        assert response.get_json()["error"]["code"] != "billing_gone"
        member = db.session.get(Member, member.id)
        assert member.payment_status == "paid" and member.stripe_customer_id == "cus_gone"

    def test_an_error_while_recording_keeps_the_references(self, app, monkeypatch):
        """A "no such ..." from the invoice lookup is not "subscription gone"."""
        member = self._renewing("paid", YEAR_END)

        def missing(*_a, **_k):
            raise stripe.InvalidRequestError("No such subscription", param="subscription", code="resource_missing")

        monkeypatch.setattr(stripe.Invoice, "list", missing)

        with pytest.raises(stripe.StripeError):
            billing.get_latest_stripe_subscription_for_member(member)
        assert member.stripe_customer_id == "cus_gone" and member.stripe_subscription_id == "sub_gone"
