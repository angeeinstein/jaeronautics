"""Shared pytest fixtures for the membership app test suite.

The application normally targets MySQL and reads all of its configuration from
the process environment at import time. For tests we:

* set ``DATABASE_URL`` to a throwaway SQLite file (honored by ``create_app``),
* disable CSRF and rate limiting through ``config_overrides`` so form/webhook
  posts can be driven directly, and
* build the schema with ``db.create_all()`` instead of the MySQL-specific
  ``db-init`` command (which runs ``ALTER TABLE`` statements SQLite rejects).
"""

import os
import re
from urllib.parse import urlsplit
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Importing the app package reads config from the environment; make sure a
# SECRET_KEY exists so module import does not leave it as ``None``.
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from aeronautics_members import app as app_module  # noqa: E402
from aeronautics_members.services import (  # noqa: E402
    billing,
    clock,
    identity,
    members,
    membership,
    outbox,
    periods,
    privacy,
    webhook_inbox,
    workflows,
)
from aeronautics_members.db_models import (  # noqa: E402
    Member,
    ProcessedStripeEvent,
    User,
    db,
)

# Re-export commonly used names so tests can ``from conftest import app_module``.
__all__ = [
    "app_module", "Member", "User", "ProcessedStripeEvent", "db",
    "billing", "clock", "identity", "members", "membership", "outbox", "periods", "privacy",
    "webhook_inbox", "workflows",
]


def _expected_head():
    """The Alembic head the migration files define."""
    import re
    revisions, parents = set(), set()
    for path in (REPO_ROOT / "migrations" / "versions").glob("*.py"):
        text = path.read_text()
        revisions.add(re.search(r"^revision = ['\"](\w+)['\"]", text, re.M).group(1))
        # One parent, or a tuple of them where two lines of migrations meet.
        down = re.search(r"^down_revision = (.+)$", text, re.M).group(1)
        parents.update(re.findall(r"['\"](\w+)['\"]", down))
    return (revisions - parents).pop()


# A stand-in for the front end's build (frontend/, npm run build), so the
# pages it draws answer here without building it.
STUB_FRONTEND_INDEX = (
    '<!doctype html><html><head><meta name="csp-nonce" content="__CSP_NONCE__" /></head>'
    '<body><div id="root"></div></body></html>'
)


def _test_database_url():
    """TEST_DATABASE_URL, checked: every test empties the database it runs on, so only one whose
    name says it is for tests ("test" or "race" in it), and with pytest -n one per worker."""
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url:
        return ""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker and "{worker}" not in url:
        raise RuntimeError('TEST_DATABASE_URL with pytest -n needs "{worker}" in the database name: one each.')
    url = url.replace("{worker}", worker or "main")
    name = urlsplit(url).path.rsplit("/", 1)[-1].lower()
    # A word of its own in the name -- test_gw0, portal_race, races -- not "latest".
    if not re.search(r"(^|[_-])(tests?|races?)([_-]|$)", name):
        raise RuntimeError(f'TEST_DATABASE_URL: "{name}" does not look like a test database, and the tests empty it.')
    return url


@pytest.fixture
def app(tmp_path):
    db_file = tmp_path / "test.db"
    frontend = tmp_path / "frontend-build"
    frontend.mkdir()
    (frontend / "index.html").write_text(STUB_FRONTEND_INDEX)
    # TEST_DATABASE_URL runs the tests on another database -- the race tests need MariaDB
    # (tests/test_races_mariadb.py): an empty database, emptied again after each test.
    # With pytest -n, each worker its own: "{worker}" in the address becomes gw0, gw1, ...
    os.environ["DATABASE_URL"] = _test_database_url() or f"sqlite:///{db_file}"
    application = app_module.create_app(
        config_overrides={
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "WTF_CSRF_ENABLED": False,
            "RATELIMIT_ENABLED": False,
            "PUBLIC_BASE_URL": "https://members.test",
            # Never the repository's own storage/backups or storage/legal_pdf.
            "BACKUP_DIR": str(tmp_path / "backups"),
            "LEGAL_PDF_DIR": str(tmp_path / "legal_pdf"),
            "FIRMWARE_DIR": str(tmp_path / "firmware"),
            "DEVICE_CRASH_DIR": str(tmp_path / "crashes"),
            "FRONTEND_DIST_DIR": str(frontend),
            # The Stripe check reaches back as far as a test asks (live: 01.10.2026).
            "MONEY_RECORDS_SINCE": None,
            # Queued work runs when a test runs it, not in a thread of its own.
            "OUTBOX_START_AT_ONCE": False,
        }
    )
    with application.app_context():
        db.create_all()
        # create_all() builds the current schema but records no Alembic
        # revision, so stamp it to match a real deployment -- otherwise health
        # checks that compare applied against expected see a phantom mismatch.
        db.session.execute(db.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
        db.session.execute(db.text("DELETE FROM alembic_version"))
        db.session.execute(
            db.text("INSERT INTO alembic_version (version_num) VALUES (:rev)"),
            {"rev": _expected_head()},
        )
        db.session.commit()
        try:
            yield application
        finally:
            db.session.remove()
            db.drop_all()
    os.environ.pop("DATABASE_URL", None)


@pytest.fixture
def client(app):
    return app.test_client()


def make_member(email="member@example.com", **overrides):
    """Create and persist a Member (plus linked User) with valid required fields.

    Returns the committed Member. Must be called inside an application context.
    """
    member_fields = dict(
        salutation="Mr",
        first_name="Test",
        last_name="Member",
        street="Main Street",
        house_number="1",
        postal_code="8010",
        city="Graz",
        country="Austria",
        phone_private="+43000000000",
        email_private=email,
        year_group="2020",
        terms_accepted=True,
        payment_status="unpaid",
        is_active=False,
    )
    member_fields.update(overrides)
    member = Member(**member_fields)
    user = User(email=email, forum_username=None)
    user.set_password("initial-password")
    member.user = user
    db.session.add_all([user, member])
    db.session.commit()
    return member


@pytest.fixture(autouse=True)
def payment_pages_open(request, monkeypatch):
    """On 30 and 31 December the portal opens no membership payment page
    (membership.checkout_closed_until). Every other test runs as on any other day of the year,
    whenever it runs; only the tests of that rule see it."""
    if request.module.__name__.endswith("test_checkout_closed"):
        return
    monkeypatch.setattr("aeronautics_members.services.billing.checkout_closed_until", lambda now=None: None)
