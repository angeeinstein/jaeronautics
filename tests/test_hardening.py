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


class TestFoundInTheReviews:
    """Haiku, Sonnet and Opus reviewing these changes (2026-12-29)."""

    def _planted(self):
        member = make_member(email="owner2@example.com", email_work="planted2@edu.example.at")
        member.user.email_verified_at = None
        member.email_work_verified_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.session.commit()
        return member

    def test_a_reset_link_from_before_proves_nothing(self, app):
        member = self._planted()
        identity.finish_password_reset(member.user, {"user_id": member.user.id}, "a-new-password")
        assert member.user.email_verified_at is None and member.email_work_verified_at is not None

    def test_an_old_university_link_does_nothing_after_the_reset(self, app):
        member = self._planted()
        old_claims = identity.build_work_email_verification_claims(member)
        assert identity.finish_password_reset(
            member.user, _token_data(member.user, "owner2@example.com"), "a-new-password") is True
        assert identity.mark_work_email_verified_from_token(old_claims, member) is False
        assert member.email_work_verified_at is None

    def test_the_reset_sends_a_new_university_link_and_says_so(self, app, client, monkeypatch):
        from aeronautics_members.api import sign_in

        member = self._planted()
        sent = []
        monkeypatch.setattr(sign_in, "send_work_email_verification_email", lambda app, m: sent.append(m.id) or True)
        token = identity.build_password_reset_token(member.user, sent_to="owner2@example.com")
        db.session.commit()

        response = client.put(f"/api/v1/password-reset/{token}", json={"password": "a-good-new-password"},
                              headers={"Referer": "http://localhost/"})

        assert response.status_code == 200, response.get_json()
        assert sent == [member.id] and "owner2@example.com" in response.get_json()["text"]

    def test_the_institute_address_that_is_the_account_address_is_confirmed_with_it(self, app):
        member = make_member(email="staff@fh-joanneum.at", email_work="staff@fh-joanneum.at")
        member.user.email_verified_at = None
        member.email_work_verified_at = None
        db.session.commit()
        identity.finish_password_reset(member.user, _token_data(member.user, "staff@fh-joanneum.at"), "pw-123456")
        assert member.email_work_verified_at is not None

    def test_saving_an_unchanged_address_is_not_refused(self, app):
        from aeronautics_members.services.workflows import sync_member_primary_email

        owner = make_member(email="x@edu.example.at")
        other = make_member(email="b@example.com", email_work="x@edu.example.at")
        other.email_work_verified_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        db.session.commit()
        sync_member_primary_email(owner, "x@edu.example.at")  # no exception

        with pytest.raises(ValueError):
            sync_member_primary_email(make_member(email="c@example.com"), "x@edu.example.at")

    def test_another_accounts_login_cannot_be_confirmed_as_a_university_address(self, app):
        make_member(email="taken@edu.example.at")
        member = make_member(email="d@example.com", email_work="taken@edu.example.at")
        member.email_work_verified_at = None
        db.session.commit()
        claims = identity.build_work_email_verification_claims(member)
        assert identity.mark_work_email_verified_from_token(claims, member) is False

    def test_and_the_confirmation_page_says_so(self, app, client):
        """Codex on PR #109: the page said "confirmed" for a confirmation that was refused."""
        make_member(email="taken2@edu.example.at")
        member = make_member(email="e@example.com", email_work="taken2@edu.example.at")
        member.email_work_verified_at = None
        db.session.commit()
        token = identity.generate_token("verify-work-email", **identity.build_work_email_verification_claims(member))
        db.session.commit()

        client.get(f"/verify-work-email/{token}")

        with client.session_transaction() as session:
            flashes = session.get("_flashes", [])
        said = " ".join(message for _category, message in flashes)
        assert "cannot be confirmed" in said and "has been confirmed" not in said
        assert ("warning", next(m for c, m in flashes if "cannot be confirmed" in m)) in flashes
        assert db.session.get(type(member), member.id).email_work_verified_at is None

    @pytest.mark.parametrize("src", ["/static/%2e%2e/forum/logout", "/static/.%2E/forum/logout",
                                     "static/%2e%2e/forum/logout", "/static/%252e%252e/x", "/static\\..\\x"])
    def test_encoded_dots_do_not_get_past_the_image_rule(self, app, src):
        from aeronautics_members.services.markdown_images import image_allowed

        with app.test_request_context("/"):
            assert image_allowed(src) is False

    @pytest.mark.parametrize("src", ["https://%6dembers.test/forum", "https://ｍembers.test/forum",
                                     "https://x@members.test/forum", "https://members.test./forum",
                                     "https://MEMBERS.test/forum"])
    def test_the_portal_written_another_way_is_still_the_portal(self, app, monkeypatch, src):
        """Codex on PR #109: a browser turns an encoded or unusual host name back into the portal's."""
        from aeronautics_members.services import markdown_images

        monkeypatch.setattr(markdown_images, "_own_host", lambda: "members.test")
        assert markdown_images.image_allowed(src) is False
        assert markdown_images.image_allowed("https://example.org/a.png") is True

    def test_and_through_the_renderer(self, app, monkeypatch):
        """A second opinion on PR #109: the renderer rewrites non-ASCII host names (xn--...),
        relative addresses resolve against the page, and an unknown own host proves nothing."""
        from aeronautics_members.services import markdown_images
        from aeronautics_members.services.legal_texts import _markdown

        monkeypatch.setattr(markdown_images, "_own_host", lambda: "members.test")
        html = _markdown.render("![a](https://ｍｅｍｂｅｒｓ.test/forum/logout) ![b](static/x.png) "
                                "![c](https://example.org/ok.png)")
        assert "forum/logout" not in html and 'src="static/x.png"' not in html
        assert 'src="https://example.org/ok.png"' in html

        monkeypatch.setattr(markdown_images, "_own_host", lambda: "")
        assert markdown_images.image_allowed("https://members.test/forum/logout") is False

    def test_ordinary_page_names_are_kept(self, app):
        from aeronautics_members.services.messages import page_without_secrets

        assert page_without_secrets("/create-membership-profile") == "/create-membership-profile"
        assert page_without_secrets("/forum/some-long-topic-about-drone-building-2026") == \
            "/forum/some-long-topic-about-drone-building-2026"
        assert page_without_secrets("http://[x") is None

    def test_the_rate_limiters_reading_of_the_address_does_not_fail(self, app):
        from aeronautics_members.app import rate_limit_network_and_address

        body = "[" * 30000 + "]" * 30000
        with app.test_request_context("/api/v1/session", method="POST", data=body, content_type="application/json"):
            assert rate_limit_network_and_address()  # no RecursionError

    def test_a_device_body_without_its_length_is_limited_too(self, app, client):
        import io

        from aeronautics_members.config import DEVICE_MAX_BODY

        body = json.dumps({"pairing_id": "x" * (DEVICE_MAX_BODY + 10)}).encode()
        response = client.post("/api/v1/device/pair/poll", input_stream=io.BytesIO(body),
                               content_type="application/json",
                               environ_overrides={"wsgi.input_terminated": True, "CONTENT_LENGTH": ""})
        assert response.status_code == 413

    def test_the_uploads_own_file_name_is_never_used(self, app, tmp_path):
        from aeronautics_members import legal_pdf

        text = b"---\ntitle: T\ndocument: statutes\nlanguage: de\nversion: \neffective_from: 2027-01-01\n" \
               b"status: draft\n---\nText\n"
        path, *_rest, problems = legal_pdf._uploaded(tmp_path, text, "request.json", "German")
        assert problems == [] and path.name == "upload.md" and tmp_path.resolve() in path.resolve().parents
