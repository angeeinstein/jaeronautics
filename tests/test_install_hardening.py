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
