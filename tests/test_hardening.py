"""Hardening, December 2026: checks that one address, one link, one upload or one request does no
more than it should. Each test failed before its change."""
import json
from datetime import datetime, timezone

import pytest

from api_helpers import signed_in
from conftest import db, make_member
from aeronautics_members.db_models import User
from aeronautics_members.services import identity


def _token_data(user, sent_to):
    token = identity.build_password_reset_token(user, sent_to=sent_to)
    return identity.read_token(token, "reset-password", identity.TOKEN_MAX_AGE_PASSWORD_RESET)


class TestAPasswordReset:
    def _member(self):
        member = make_member(email="owner@example.com", email_work="planted@edu.example.at")
        member.user.email_verified_at = None
        member.email_work_verified_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.session.commit()
        return member

    def test_through_the_private_address_confirms_it(self, app):
        member = self._member()
        identity.finish_password_reset(member.user, _token_data(member.user, "owner@example.com"), "a-new-password")
        assert member.user.email_verified_at is not None

    def test_and_an_earlier_university_address_must_be_confirmed_again(self, app):
        member = self._member()
        identity.finish_password_reset(member.user, _token_data(member.user, "owner@example.com"), "a-new-password")
        assert member.email_work_verified_at is None
        # So a reset asked with it now goes to the private address.
        assert identity.password_reset_address(member.user, "planted@edu.example.at") == "owner@example.com"

    def test_through_the_university_address_confirms_nothing(self, app):
        member = self._member()
        identity.finish_password_reset(member.user, _token_data(member.user, "planted@edu.example.at"),
                                       "a-new-password")
        assert member.user.email_verified_at is None and member.email_work_verified_at is not None


class TestAConfirmedUniversityAddress:
    def test_cannot_become_somebody_elses_login(self, app, client):
        from test_api_signup import FORM

        member = make_member(email="real@example.com", email_work="nora.new@edu.fh-joanneum.at")
        member.email_work_verified_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.session.commit()

        # A partner may sign up with any address -- the way a stranger took a member's.
        response = client.post("/api/v1/signup", json={
            **FORM, "email_private": "nora.new@edu.fh-joanneum.at", "email_work": None,
            "member_category": "partner", "year_group": None, "company_name": "Acme"})

        assert response.status_code == 409, response.get_json()
        assert db.session.execute(db.select(User).filter_by(email="nora.new@edu.fh-joanneum.at")).first() is None

    def test_signs_in_only_spelled_exactly(self, app, monkeypatch):
        """The database's comparison takes accented spellings for the same address; the portal
        then compares itself."""
        user = make_member(email="active@example.org").user

        class Found:
            def scalar_one_or_none(self):
                return user

            def scalars(self):
                return self

            def all(self):
                return []

        monkeypatch.setattr(db.session, "execute", lambda *a, **k: Found())
        assert identity.user_for_login_address("áctive@example.org") is None
        assert identity.user_for_login_address("active@example.org") is user


class TestAnUploadedText:
    @pytest.mark.parametrize("language", ["../../outside", "/tmp/elsewhere", "de/../../x", "fr"])
    def test_is_never_written_outside_its_folder(self, app, tmp_path, language):
        from aeronautics_members import legal_pdf

        root = tmp_path / "case"
        folder = root / "upload"
        folder.mkdir(parents=True)
        text = (f"---\ntitle: T\ndocument: statutes\nlanguage: {json.dumps(language)}\nversion: \n"
                f"effective_from: 2027-01-01\nstatus: draft\n---\nText\n").encode()

        path, *_rest, problems = legal_pdf._uploaded(folder, text, "request.json", "German")

        assert path is None and problems
        assert sorted(p.name for p in root.rglob("*") if p.is_file()) == []


class TestARequest:
    def test_nested_too_deep_is_refused_not_a_server_error(self, app, client):
        body = "[" * 30000 + "]" * 30000  # deep, though well within a device's size limit
        response = client.post("/api/v1/device/pair/poll", data=body, content_type="application/json")
        assert response.status_code == 400

    def test_from_a_device_has_its_own_size_limit(self, app, client):
        from aeronautics_members.config import DEVICE_MAX_BODY

        body = json.dumps({"pairing_id": "x" * (DEVICE_MAX_BODY + 10)})
        response = client.post("/api/v1/device/pair/poll", data=body, content_type="application/json")
        assert response.status_code == 413

    def test_a_devices_budget_is_its_own_and_its_networks(self, app):
        from aeronautics_members.api.devices import device_rate_key

        with app.test_request_context("/api/v1/device", headers={"Authorization": "Bearer jadev_keyid_secret"},
                                      environ_base={"REMOTE_ADDR": "203.0.113.7"}):
            first = device_rate_key()
        with app.test_request_context("/api/v1/device", headers={"Authorization": "Bearer jadev_keyid_secret"},
                                      environ_base={"REMOTE_ADDR": "198.51.100.9"}):
            second = device_rate_key()
        assert first != second


class TestAContactMessage:
    def test_keeps_no_token_from_the_page_it_came_from(self, app):
        from aeronautics_members.services.messages import page_without_secrets

        page = "https://members.example.at/reset-password/IjEyMyI.Zx9_abcdEFGHijklmnop-qrs?x=1"
        assert page_without_secrets(page) == "https://members.example.at/reset-password/…"
        assert page_without_secrets("/teams/drone-tech/rules") == "/teams/drone-tech/rules"


class TestAnImageInAText:
    def test_cannot_point_at_the_portal(self, app):
        from aeronautics_members.services.legal_texts import _markdown

        html = _markdown.render("![x](/forum/logout) ![y](https://example.org/a.png) ![z](/static/a.png)")
        assert "/forum/logout" not in html
        assert 'src="https://example.org/a.png"' in html and 'src="/static/a.png"' in html

    def test_fetching_the_sign_out_does_not_sign_out(self, app, client):
        member = make_member(email="reader@example.com")
        signed_in(client, member.user)

        client.get("/forum/logout", headers={"Sec-Fetch-Dest": "image"})
        assert client.get("/api/v1/account").status_code == 200

        client.get("/forum/logout", headers={"Sec-Fetch-Dest": "document"})
        assert client.get("/api/v1/account").status_code == 401
