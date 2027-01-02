"""install.sh's own functions, run in bash against stand-ins, for the third hardening batch:
what an update keeps of .env, links where the portal writes, the installer's copy of itself, the
CI gate of an update, and uninstalling or restoring without a copy. Nothing here needs root, a
network or a server."""
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

INSTALLER = Path(__file__).resolve().parent.parent / "install.sh"


@pytest.fixture
def lib(tmp_path):
    """install.sh without its last line (main "$@"), to source."""
    text = INSTALLER.read_text(encoding="utf-8")
    assert '\nmain "$@"\n' in text
    path = tmp_path / "installer-lib.sh"
    path.write_text(text.replace('\nmain "$@"\n', "\n"), encoding="utf-8")
    return path


@pytest.fixture
def bin_dir(tmp_path):
    """chown and systemctl stand-ins: they say what they were asked, and do nothing."""
    folder = tmp_path / "bin"
    folder.mkdir()
    for name in ("chown", "systemctl"):
        (folder / name).write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "{tmp_path}/calls"\n')
        (folder / name).chmod(0o755)
    return folder


def run(lib, bin_dir, script, **env):
    return subprocess.run(
        ["bash", "-c", f'set -Eeuo pipefail; source "{lib}"; {script}'],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", **env},
    )


class TestTheEnvironmentFile:
    SCRIPT = textwrap.dedent("""\
        ENV_FILE="$ENVF"; APP_GROUP=portal; SECRET_KEY=new-secret; LANGUAGES=en; DB_HOST=127.0.0.1
        DB_NAME=portal; DB_USER=portal; DB_PASSWORD=pw; DB_PORT=3306; STRIPE_SECRET_KEY=; STRIPE_PUBLISHABLE_KEY=
        STRIPE_PRICE_ID=; STRIPE_WEBHOOK_SECRET=; RATELIMIT_STORAGE_URI=redis://x; MAIL_ACCOUNTS_JSON=
        UPDATE_STATE_DIR=/s; UPDATE_RUNNER_DIR=/r; DOMAIN=_; ENABLE_SSL=0; USE_CLOUDFLARE_TUNNEL=0
        write_env_file""")

    def test_an_update_keeps_what_it_does_not_write(self, lib, bin_dir, tmp_path):
        env = tmp_path / ".env"
        env.write_text("SECRET_KEY='old-secret'\nTEST_SERVER=1\n# a note\nexport MEMBERSHIP_TIMEZONE='Europe/Vienna'\n"
                       "DB_PASSWORD='old'\n")

        result = run(lib, bin_dir, self.SCRIPT, ENVF=str(env))

        assert result.returncode == 0, result.stdout + result.stderr
        text = env.read_text()
        assert "TEST_SERVER=1" in text
        assert "export MEMBERSHIP_TIMEZONE='Europe/Vienna'" in text
        # What it writes, it writes once, new: no old value left beside it.
        lines = text.splitlines()
        assert sum(line.startswith("SECRET_KEY=") for line in lines) == 1 and "old-secret" not in text
        assert sum(line.startswith("DB_PASSWORD=") for line in lines) == 1
        assert "Kept 2 line(s)" in result.stdout

    def test_twice_does_not_pile_it_up(self, lib, bin_dir, tmp_path):
        env = tmp_path / ".env"
        env.write_text("TEST_SERVER=1\n")

        run(lib, bin_dir, self.SCRIPT, ENVF=str(env))
        run(lib, bin_dir, self.SCRIPT, ENVF=str(env))

        text = env.read_text()
        assert text.count("TEST_SERVER=1") == 1
        assert text.count("# Kept from before") == 1

    def test_a_fresh_install_writes_only_its_own(self, lib, bin_dir, tmp_path):
        env = tmp_path / ".env"

        result = run(lib, bin_dir, self.SCRIPT, ENVF=str(env))

        assert result.returncode == 0, result.stdout + result.stderr
        assert "Kept from before" not in env.read_text()


class TestALinkWhereThePortalWrites:
    """storage/ is the portal's to write: a link it planted there must not make root hand over a
    directory elsewhere."""

    def test_a_link_is_replaced_by_a_directory_and_the_target_left_alone(self, lib, bin_dir, tmp_path):
        target = tmp_path / "etc-somewhere"
        target.mkdir()
        staging = tmp_path / "storage" / "forum_avatar_staging"
        staging.parent.mkdir()
        staging.symlink_to(target)

        result = run(lib, bin_dir, f'APP_USER=portal; APP_GROUP=portal; portal_directory "{staging}"')

        assert result.returncode == 0, result.stdout + result.stderr
        assert staging.is_dir() and not staging.is_symlink()
        assert "was a link" in result.stdout
        calls = (tmp_path / "calls").read_text()
        assert f"chown -h portal:portal {staging}" in calls and str(target) not in calls

    def test_an_existing_directory_is_only_owned(self, lib, bin_dir, tmp_path):
        staging = tmp_path / "forum_avatar_staging"
        staging.mkdir()
        (staging / "waiting.png").write_text("x")

        result = run(lib, bin_dir, f'APP_USER=portal; APP_GROUP=portal; portal_directory "{staging}"')

        assert result.returncode == 0, result.stdout + result.stderr
        assert (staging / "waiting.png").exists()
        assert "chown -h portal:portal" in (tmp_path / "calls").read_text()


def test_the_installers_copy_of_itself_is_in_a_private_directory():
    text = INSTALLER.read_text(encoding="utf-8")
    assert 'BOOTSTRAP_PARENT="/var/lib/${APP_NAME}/installer"' in text
    assert 'install -d -o root -g root -m 0700 "${BOOTSTRAP_PARENT}"' in text
    assert "/tmp/${APP_NAME}-installer-bootstrap" not in text
    assert 'BOOTSTRAP_COPY_DIR="${bootstrap_target}"' in text  # the copy knows it is one, to clean up


class TestUninstallingAndRestoring:
    """Uninstalling dropped the database without a word, a restore replaced it without a copy."""

    def test_uninstall_without_a_terminal_removes_nothing(self, lib, bin_dir, tmp_path):
        result = subprocess.run(
            ["setsid", "bash", "-c", f'set -Eeuo pipefail; source "{lib}"; NONINTERACTIVE=0; DOMAIN=members.test; '
             'confirm_uninstall; echo GOING-ON'],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
            env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        )
        assert result.returncode == 1 and "GOING-ON" not in result.stdout
        assert "nothing was removed" in result.stdout

    def test_yes_is_the_confirmation_where_nobody_can_type(self, lib, bin_dir):
        result = run(lib, bin_dir, "NONINTERACTIVE=1; DOMAIN=members.test; confirm_uninstall; echo GOING-ON")
        assert "GOING-ON" in result.stdout

    def test_uninstall_keeps_a_copy_before_the_database_goes(self):
        text = INSTALLER.read_text(encoding="utf-8")
        body = text[text.index("uninstall_everything() {"):]
        body = body[:body.index("\n}\n")]
        assert body.index("confirm_uninstall") < body.index("DROP DATABASE")
        assert body.index('keep_database_copy "before-uninstall"') < body.index("DROP DATABASE")

    def test_a_restore_keeps_a_copy_before_the_portal_stops(self):
        text = INSTALLER.read_text(encoding="utf-8")
        body = text[text.index("restore_from_backup() {"):]
        body = body[:body.index("\n}\n")]
        assert body.index('keep_database_copy "before-restore"') < body.index("Stopping the portal while it is restored")
        assert body.index('keep_database_copy "before-restore"') < body.index("restore-backup")

    def _copy(self, lib, bin_dir, tmp_path, dump_body, **env):
        (bin_dir / "mariadb-dump").write_text(f"#!/usr/bin/env bash\n{dump_body}\n")
        (bin_dir / "mariadb-dump").chmod(0o755)
        return run(lib, bin_dir, f'BACKUP_DIR="{tmp_path}/backups"; DB_NAME=portal; DB_USER=u; DB_PASSWORD=p; '
                   'keep_database_copy before-uninstall; echo "KEPT=$KEPT_DB_COPY"', **env)

    def test_the_copy_is_kept_out_of_the_update_pruning(self, lib, bin_dir, tmp_path):
        result = self._copy(lib, bin_dir, tmp_path, "echo '-- MariaDB dump'; echo 'CREATE TABLE x (id int);'")

        assert result.returncode == 0, result.stdout + result.stderr
        [kept] = list((tmp_path / "backups").glob("kept-*-db-before-uninstall-*.sql.gz"))
        assert f"KEPT={kept}" in result.stdout
        assert oct(kept.stat().st_mode & 0o777) == "0o600"
        # prune_old_runtime_backups removes "<app>-*" beyond the newest three: not these.
        assert not kept.name.startswith("jaeronautics-")

    def test_a_failed_copy_stops_before_anything_is_removed(self, lib, bin_dir, tmp_path):
        result = self._copy(lib, bin_dir, tmp_path, "exit 2")

        assert result.returncode == 1 and "KEPT=" not in result.stdout
        assert "nothing was changed" in result.stdout
        assert not list((tmp_path / "backups").glob("kept-*"))

    def test_skip_db_backup_goes_on_without_it(self, lib, bin_dir, tmp_path):
        result = self._copy(lib, bin_dir, tmp_path, "exit 2", SKIP_DB_BACKUP="1")
        assert result.returncode == 0 and "--skip-db-backup" in result.stdout
