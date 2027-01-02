"""The systemd units the installer writes, checked without a machine to run on.

`ReadWritePaths=` is the one directive that turns a missing directory into a
service that will not start at all. systemd sets up the mount namespace before
the process exists, so a path that is not there is not a warning and not a
permission error -- it is

    Failed to set up mount namespacing: /var/www/jaeronautics/storage:
    No such file or directory
    status=226/NAMESPACE

and the service never runs. `storage/` is in .gitignore, so a fresh clone does
not have it, and every install until the first genuinely fresh one was an
update over a tree where the running application had already made it. Which is
exactly the kind of thing that waits until the migration to appear.
"""
import re
from pathlib import Path

import pytest

INSTALLER = Path(__file__).resolve().parent.parent / "install.sh"


@pytest.fixture(scope="module")
def installer():
    return INSTALLER.read_text(encoding="utf-8")


def _granted_paths(text):
    """Every path named in a ReadWritePaths= line, as written."""
    found = set()
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("ReadWritePaths="):
            continue
        found.update(line[len("ReadWritePaths="):].split())
    return found


def _created_paths(text):
    """Every directory the installer makes with install -d or mkdir -p.

    Every quoted word on such a line, not the first one: ``install -d`` carries
    the owner and the group in quotes ahead of the path, and matching the first
    would collect the user name and call the directory created.
    """
    found = set()
    for statement in re.finditer(r"(?:install -d|mkdir -p|portal_directory)[^\n]*", text):
        found.update(re.findall(r'"([^"]+)"', statement.group(0)))
    return found


def test_the_units_grant_something(installer):
    """If this ever finds nothing, the checks below prove nothing either."""
    assert _granted_paths(installer)


def test_every_granted_directory_is_one_the_installer_creates(installer):
    """Otherwise the service cannot start, and says so in namespace terms."""
    missing = _granted_paths(installer) - _created_paths(installer)
    assert not missing, (
        f"These are granted with ReadWritePaths and never created: "
        f"{sorted(missing)}. systemd refuses to start a unit whose "
        f"ReadWritePaths names a directory that is not there."
    )


def test_the_storage_directory_is_created_because_git_cannot_bring_it(installer):
    """It is in .gitignore, so a fresh clone has no storage/ at all."""
    assert '"${INSTALL_DIR}/storage"' in installer


def test_it_is_created_before_the_service_is_written(installer):
    """Making it after the unit starts would be making it too late."""
    creates = installer.index('portal_directory "${INSTALL_DIR}/storage"')
    writes_unit = installer.index("render_service_file() {")
    assert creates < writes_unit or "ensure_writable_directories" in installer


def test_it_belongs_to_the_application_user(installer):
    """Root-owned, the application could not write an avatar into it."""
    # Made by portal_directory, which owns it without following a link.
    assert 'portal_directory "${INSTALL_DIR}/storage"' in installer
    body = installer[installer.index("portal_directory() {"):]
    assert 'chown -h "${APP_USER}:${APP_GROUP}"' in body[:body.index("\n}")]


def test_the_staging_directory_comes_with_it(installer):
    """Where approved avatars wait; made now rather than on the first upload."""
    assert '"${INSTALL_DIR}/storage/forum_avatar_staging"' in installer


def test_a_fresh_install_reaches_it(installer):
    """ensure_repo_present runs on every install, update and repair."""
    body = installer[installer.index("ensure_repo_present() {"):]
    body = body[: body.index("\n}")]
    assert "ensure_writable_directories" in body


def _timer_blocks(text):
    """The body of every [Timer] section the installer writes."""
    blocks = []
    for chunk in text.split("[Timer]")[1:]:
        blocks.append(chunk.split("[Install]", 1)[0])
    return blocks


def test_every_interval_timer_also_runs_after_it_is_started(installer):
    """Found for real: a day of forum syncs and admin emails that never ran.

    OnUnitActiveSec counts from the service's last run, and OnBootSec from
    boot. On a machine that was already up when the installer started the
    timer, the first has no run to count from and the second is long past, so
    the timer shows "elapsed" with no next trigger and never fires. OnActiveSec
    counts from the timer starting, which is what an install does.
    """
    assert _timer_blocks(installer), "the installer writes timers"
    for block in _timer_blocks(installer):
        if "OnUnitActiveSec" in block:
            assert "OnActiveSec" in block or "OnCalendar" in block, block


def test_the_timers_are_restarted_not_only_enabled(installer):
    """enable --now leaves a timer that is stuck "elapsed" exactly as it is."""
    body = installer[installer.index("reload_services() {"):]
    body = body[: body.index("\n}")]
    assert 'systemctl restart "${SERVICE_NAME}-${timer}.timer"' in body
    for timer in ("billing-reconcile", "notifications", "cleanup-logs",
                  "forum-drift", "external-work", "automatic-updates", "update-runner"):
        assert timer in body


# --- An update while people use the portal -------------------------------------

JOB_TIMERS = ("billing-reconcile", "notifications", "cleanup-logs", "forum-drift", "external-work",
              "automatic-updates")


def _function(installer, name):
    """A shell function's text: up to the next function, since a heredoc inside may hold a "}" line."""
    start = installer.index(f"\n{name}() {{") + 1
    following = re.search(r"\n[a-z_]+\(\) \{", installer[start + 1:])
    return installer[start: start + 1 + following.start()] if following else installer[start:]


def test_an_update_pauses_the_jobs_before_the_new_code_arrives(installer):
    """A job started between the code arriving and the restart would run it
    against packages and a database not updated yet."""
    body = _function(installer, "install_or_update")
    calls = [line.strip() for line in body.splitlines()]
    assert calls.index("record_rollback_point") < calls.index("pause_background_jobs") < calls.index("ensure_repo_present")
    jobs = re.search(r"BACKGROUND_JOBS=\(([^)]*)\)", installer).group(1).split()
    assert tuple(jobs) == JOB_TIMERS
    # and every one of them is started again at the end
    assert all(timer in _function(installer, "reload_services") for timer in JOB_TIMERS)


def test_a_failed_update_starts_them_again(installer):
    assert "resume_background_jobs_after_failure" in _function(installer, "on_error")


def test_the_bootstrap_never_moves_the_live_checkout(installer):
    """It fetches into a copy of its own; the live one moves after the pause,
    so waiting for CI, or CI failing, leaves the running code alone."""
    body = _function(installer, "bootstrap_self_update")
    assert 'bootstrap_target="${INSTALL_DIR}"' not in body
    assert 'sync_repo_to_dir "${bootstrap_target}"' in body
    # A directory made anew for the run, under one only root can reach -- not a fixed path in /tmp.
    assert 'bootstrap_target="$(mktemp -d "${BOOTSTRAP_PARENT}/copy.XXXXXX")"' in body
    assert 'BOOTSTRAP_TARGET_REVISION="${TARGET_REVISION}"' in body
    # and the live checkout is moved to exactly the revision CI was asked about
    assert 'reset --hard "${TARGET_REVISION}"' in _function(installer, "ensure_repo_present")


def test_a_failure_before_the_database_step_puts_the_code_back_first(installer):
    for handler in ("on_error", "on_exit"):
        calls = [line.strip() for line in _function(installer, handler).splitlines()]
        undo = next(i for i, call in enumerate(calls) if call.startswith("undo_code_after_early_failure"))
        resume = next(i for i, call in enumerate(calls) if call.startswith("resume_background_jobs_after_failure"))
        assert undo < resume, handler
        assert calls[undo] == "undo_code_after_early_failure", "not in an || list: the undo must stop at a failure"


@pytest.mark.parametrize("undo, expected", [
    ("undo_update_code(){ echo undone; }", ["undone", "paused=0", "keep=0"]),
    # a failure inside stops the undo there, and the jobs stay paused
    ("undo_update_code(){ false; echo went-on; }", ["paused=1", "keep=1", "stay-paused"]),
])
def test_the_undo_after_an_early_failure(tmp_path, undo, expected):
    import subprocess

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "new"], check=True)
    text = INSTALLER.read_text(encoding="utf-8")
    functions = text[text.index("# The jobs the timers run"):text.index("usage() {")]
    git_in_dir = _function(text, "git_in_dir")
    script = (
        "set -Eeuo pipefail\nstep(){ :; }; info(){ :; }; warn(){ :; }; error(){ :; }; success(){ :; }\n"
        "systemctl(){ :; }\n" + git_in_dir + functions + undo + "\n"
        + f"INSTALL_DIR={repo}\nSERVICE_NAME=portal\nUNDO_STATE=0\nBACKGROUND_JOBS_PAUSED=1\n"
        + "ROLLBACK_POINT_REVISION=0123456789abcdef\n"
        + "undo_code_after_early_failure\necho paused=$BACKGROUND_JOBS_PAUSED\necho keep=$KEEP_JOBS_PAUSED\n"
        + "warn(){ echo stay-paused; }\nresume_background_jobs_after_failure\n"
    )
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == expected


def test_pausing_waits_for_a_running_job_and_a_failure_resumes(tmp_path):
    """The functions themselves, with a systemctl that reports one job still running."""
    import subprocess

    log = tmp_path / "systemctl.log"
    fake = tmp_path / "bin" / "systemctl"
    fake.parent.mkdir()
    fake.write_text(
        "#!/bin/bash\n"
        f'echo "$*" >> "{log}"\n'
        'if [[ "$1" == show ]]; then\n'
        f'  n=$(grep -c "show.*external-work.service" "{log}")\n'
        '  [[ "${@: -1}" == *external-work.service && $n -lt 3 ]] && echo activating || echo inactive\n'
        "fi\n"
    )
    fake.chmod(0o755)
    text = INSTALLER.read_text(encoding="utf-8")
    functions = text[text.index("# The jobs the timers run"):text.index("usage() {")]
    script = (
        "set -Eeuo pipefail\nstep(){ :; }; info(){ :; }; warn(){ :; }\nSERVICE_NAME=portal\n"
        + functions
        + "\npause_background_jobs\necho paused=$BACKGROUND_JOBS_PAUSED\n"
        + "resume_background_jobs_after_failure\necho paused=$BACKGROUND_JOBS_PAUSED\n"
    )
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                            env={"PATH": f"{fake.parent}:/usr/bin:/bin"})

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["paused=1", "paused=0"]
    calls = log.read_text().splitlines()
    assert [c for c in calls if c.startswith("stop")] == [f"stop portal-{t}.timer" for t in JOB_TIMERS]
    assert len([c for c in calls if "external-work.service" in c]) >= 3  # it waited
    assert [c for c in calls if c.startswith("start")] == [f"start portal-{t}.timer" for t in JOB_TIMERS]


# --- What the legal PDFs need from the system -----------------------------------


def test_the_pdf_libraries_are_installed_with_the_rest(installer):
    """Pango lays the PDFs out; HarfBuzz-Subset trims the fonts in them (WeasyPrint's
    fallback for it, fontTools, is going away)."""
    apt = _function(installer, "base_packages").split("dnf|yum)")[0]

    assert all(pkg in apt for pkg in ("libpango-1.0-0", "libpangoft2-1.0-0", "libharfbuzz-subset0"))


# --- The front end, built on every install and update --------------------------


def test_the_front_end_is_in_place_before_the_portal_restarts(installer):
    for function in ("install_or_update", "roll_back_installation"):
        calls = [line.strip() for line in _function(installer, function).splitlines()]
        assert calls.index("ensure_virtualenv") < calls.index("install_frontend") < calls.index("reload_services"), function


def test_ci_is_waited_for_before_anything_is_stopped(installer):
    """Waiting for CI's build, or CI having failed, must leave the running portal as it was."""
    calls = [line.strip() for line in _function(installer, "install_or_update").splitlines()]
    assert calls.index("prepare_frontend") < calls.index("backup_runtime_state") < calls.index("pause_background_jobs")


def _build(installer, tmp_path, *, fail=False, build_id):
    """The build made here (build_frontend_here, then swap_in_frontend) with a
    fake npm that writes a build named ``build_id``."""
    import subprocess

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    npm = bin_dir / "npm"
    npm.write_text(
        "#!/bin/bash\n"
        '[[ "$3" == ci ]] && exit 0\n'
        + ("exit 1\n" if fail else "")
        + 'out=""; while [[ $# -gt 0 ]]; do [[ "$1" == --outDir ]] && out="$2"; shift; done\n'
        f'mkdir -p "$out/assets"; echo page > "$out/index.html"; echo js > "$out/assets/index-{build_id}.js"\n'
    )
    npm.chmod(0o755)
    install_dir = tmp_path / "portal"
    (install_dir / "frontend").mkdir(parents=True, exist_ok=True)
    (install_dir / "frontend" / "package.json").write_text("{}")
    (install_dir / "aeronautics_members" / "static").mkdir(parents=True, exist_ok=True)
    script = (
        "set -Eeuo pipefail\n"
        "step(){ :; }; info(){ :; }; success(){ :; }; die(){ echo \"DIED: $*\"; exit 3; }\n"
        "run_as_app_user(){ \"$@\"; }; chown(){ :; }; install(){ mkdir -p \"${@: -1}\"; }\n"
        "ensure_nodejs(){ :; }; add_build_swap(){ :; }; remove_build_swap(){ :; }; run_build_step(){ \"$@\"; }\n"
        f"INSTALL_DIR={install_dir}; APP_NAME=portal; APP_USER=u; APP_GROUP=g\n"
        + _function(installer, "build_frontend_here").replace("/var/cache/", f"{tmp_path}/cache/")
        + "\n" + _function(installer, "swap_in_frontend")
        + '\nnext="$INSTALL_DIR/aeronautics_members/static/app.next"\n'
        + 'build_frontend_here "$next"\nswap_in_frontend "$next"\n'
    )
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                            env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    live = install_dir / "aeronautics_members" / "static" / "app"
    return result, live


def _assets(live):
    return sorted(path.name for path in (live / "assets").iterdir())


def test_a_build_is_swapped_in_whole(installer, tmp_path):
    result, live = _build(installer, tmp_path, build_id="one")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (live / "index.html").read_text() == "page\n" and _assets(live) == ["index-one.js"]
    assert not (live.parent / "app.next").exists() and not (live.parent / "app.previous").exists()


def test_open_pages_keep_the_previous_builds_scripts_and_no_older_ones(installer, tmp_path):
    _build(installer, tmp_path, build_id="one")
    _build(installer, tmp_path, build_id="two")
    _, live = _build(installer, tmp_path, build_id="three")

    assert _assets(live) == ["index-three.js", "index-two.js"]


def test_a_failed_build_stops_and_leaves_the_live_one(installer, tmp_path):
    _build(installer, tmp_path, build_id="one")

    result, live = _build(installer, tmp_path, build_id="two", fail=True)

    assert result.returncode == 3 and "Building the front end failed" in result.stdout
    assert _assets(live) == ["index-one.js"]


STATIC = Path(__file__).resolve().parent.parent / "aeronautics_members" / "static"


def test_nginx_shows_a_page_of_its_own_while_the_portal_does_not_answer(installer):
    """As 503, so Stripe sends its webhook again and browsers come back."""
    body = _function(installer, "render_nginx_config")
    assert body.count("error_page 502 503 504 =503 /maintenance.html;") == 2  # with and without TLS
    assert body.count("location = /maintenance.html {") == 2 and body.count("internal;") == 2
    deployed = (INSTALLER.parent / "deploy" / "nginx" / "aeronautics.conf").read_text(encoding="utf-8")
    assert "error_page 502 503 504 =503 /maintenance.html;" in deployed


def test_the_example_nginx_config_passes_the_visitors_address_on_as_the_installer_does(installer):
    """Without it every visitor is 127.0.0.1, and a limit per address is shared by all."""
    body = _function(installer, "render_nginx_config")
    deployed = (INSTALLER.parent / "deploy" / "nginx" / "aeronautics.conf").read_text(encoding="utf-8")
    for line in ("real_ip_header CF-Connecting-IP;", "real_ip_recursive on;", "set_real_ip_from 127.0.0.1;",
                 "set_real_ip_from ::1;", "client_max_body_size 20m;"):
        assert line in body and line in deployed, line


def test_the_devices_nothing_changed_is_not_logged_by_nginx(installer):
    """Every 2 seconds per device (docs/devices-plan.md): only the 304 to the
    sign of life is left out of the access log; a change, an error, every
    other request is logged."""
    body = _function(installer, "render_nginx_config")
    assert '\\"GET /api/v1/device 304\\" 0;' in body and "default 1;" in body
    assert body.count("${log_block}") == 2  # with and without TLS
    assert body.count("access_log /var/log/nginx/access.log combined if=\\$${log_flag};") == 2


def test_the_page_needs_nothing_from_the_portal():
    page = (STATIC / "maintenance.html").read_text(encoding="utf-8")
    assert '<meta http-equiv="refresh"' in page
    assert "<script" not in page and "style=" not in page and "<style" not in page  # the CSP forbids both
    for asset in re.findall(r'(?:href|src)="(/static/[^"]+)"', page):
        assert (STATIC / asset[len("/static/"):]).is_file(), asset


def test_a_larger_connection_tracking_table_is_kept_and_uninstall_removes_the_setting(installer):
    body = _function(installer, "configure_connection_tracking")
    assert "nf_conntrack_max = ${size}" in body and "(( current > size ))" in body
    uninstall = _function(installer, "uninstall_everything")
    assert '"/etc/modules-load.d/${SERVICE_NAME}-conntrack.conf"' in uninstall
    assert '"/etc/sysctl.d/60-${SERVICE_NAME}-conntrack.conf"' in uninstall


def test_the_example_settings_match_the_defaults():
    """Copied as they are, the example limits would undo the raise for intake evenings."""
    from aeronautics_members import config

    example = dict(
        line.split("=", 1) for line in (INSTALLER.parent / ".env.example").read_text().splitlines()
        if line.startswith("RATELIMIT_") and "=" in line
    )
    for name, value in example.items():
        if name != "RATELIMIT_STORAGE_URI":
            assert value == getattr(config, name), name


def test_an_update_leaves_the_live_checkout_alone_until_it_moves_it_to_the_checked_revision(tmp_path):
    """The real bootstrap and ensure_repo_present, against local repositories."""
    import subprocess

    def git(*args, cwd=None):
        return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd,
                              check=True, capture_output=True, text=True).stdout.strip()

    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    git("init", "-q", "--bare", "-b", "main", str(origin))
    git("clone", "-q", str(origin), str(work))
    (work / "install.sh").write_text("echo old\n")
    git("add", ".", cwd=work)
    git("commit", "-q", "-m", "old", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    old = git("rev-parse", "HEAD", cwd=work)
    live = tmp_path / "live"
    git("clone", "-q", str(origin), str(live))
    # The new version: an installer that reports what it was given.
    (work / "install.sh").write_text(
        'echo "target=${BOOTSTRAP_TARGET_REVISION} live=$(git -C "$BOOTSTRAP_INSTALL_DIR" rev-parse HEAD)"\n')
    git("commit", "-q", "-am", "new", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    new = git("rev-parse", "HEAD", cwd=work)

    lib = tmp_path / "lib.sh"
    lib.write_text(INSTALLER.read_text(encoding="utf-8").replace('\nmain "$@"\n', "\n: disabled\n"))
    script = f"""
source {lib}
trap - ERR EXIT
step(){{ :; }}; info(){{ :; }}; warn(){{ :; }}
detect_package_manager(){{ :; }}; bootstrap_packages(){{ :; }}; install_packages(){{ :; }}
ensure_writable_directories(){{ :; }}; chown(){{ :; }}
REPO_URL={origin}; BRANCH=main; INSTALL_DIR={live}; BOOTSTRAP_PARENT={tmp_path}/installer
ORIGINAL_ARGS=()
( bootstrap_self_update )
echo "live-after-bootstrap=$(git -C {live} rev-parse HEAD)"
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=120,
                            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    lines = result.stdout.split()
    assert f"target={new}" in lines and f"live={old}" in lines, "the new installer runs with the live code untouched"
    assert f"live-after-bootstrap={old}" in lines

    # Meanwhile the branch moves on; the update still installs what CI checked.
    (work / "later.txt").write_text("later\n")
    git("add", ".", cwd=work)
    git("commit", "-q", "-m", "later", cwd=work)
    git("push", "-q", "origin", "HEAD:main", cwd=work)
    script = f"""
source {lib}
trap - ERR EXIT
step(){{ :; }}; info(){{ :; }}; warn(){{ :; }}
ensure_writable_directories(){{ :; }}; chown(){{ :; }}
REPO_URL={origin}; BRANCH=main; INSTALL_DIR={live}; TARGET_REVISION={new}
ensure_repo_present
git -C {live} rev-parse HEAD
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=120,
                            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[-1] == new
