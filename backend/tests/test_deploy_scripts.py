"""The server's shell scripts, run against a stand-in for docker that records what it is asked.

Nothing reaches a real database or container: a fake ``docker`` on the PATH writes its
arguments and its standard input to files, and can be told to fail one command."""
import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PASSWORD = "abc123def456"  # invented

ROLE_MISSING = 'pg_restore: error: could not execute query: ERROR:  role "xyz_login" does not exist'
CUT_OFF = "pg_restore: error: could not read from input file: end of file"

FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$LOG/calls"
case "$*" in
    *pg_restore*)
        cat > /dev/null
        if [ -n "${HOLD:-}" ]; then touch "$LOG/restoring"; sleep 3; fi
        printf '%s\\n' "$PG_RESTORE_SAYS" >&2; exit 1 ;;
    *psql*) cat > "$LOG/stdin" ;;
esac
exit 0
"""

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
# The server's sh is dash; use it where it is installed, so signals behave as they will there.
SH = shutil.which("dash") or "sh"


def _setup(tmp_path, scripts, env_lines=()):
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    for name in scripts:
        shutil.copy(REPO / "deploy" / name, deploy / name)
    (deploy / ".env").write_text("\n".join(env_lines) + "\n")
    (tmp_path / "saa" / "sql").mkdir(parents=True)
    shutil.copy(REPO / "saa" / "sql" / "create_login.sql", tmp_path / "saa" / "sql" / "create_login.sql")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log"
    log.mkdir()
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "LOG": str(log),
           "PG_RESTORE_SAYS": ROLE_MISSING}
    return deploy, log, env


def _restore(tmp_path, says, **extra):
    deploy, log, env = _setup(tmp_path, ["restore.sh"])
    env.update(PG_RESTORE_SAYS=says, **extra)
    dump = tmp_path / "invented.dump"
    dump.write_bytes(b"not a real dump")
    return deploy, log, env, dump


def _calls(log):
    return (log / "calls").read_text().splitlines()


def test_restore_starts_the_site_and_worker_again_and_says_the_data_restored(tmp_path):
    deploy, log, env, dump = _restore(tmp_path, ROLE_MISSING)
    run = subprocess.run([SH, str(deploy / "restore.sh"), str(dump)], input="restore\n", env=env,
                         capture_output=True, text=True)
    calls = _calls(log)
    assert calls[0] == "compose stop backend md-worker"
    assert any("pg_restore --clean --if-exists --no-owner" in c for c in calls)
    assert not any("--no-privileges" in c for c in calls)  # md_reader keeps its grants
    assert calls.index("compose start backend md-worker") > next(i for i, c in enumerate(calls) if "pg_restore" in c)
    assert run.returncode == 1
    assert "The data has restored" in run.stdout and "FAILED" not in run.stdout
    assert 'role "xyz_login" does not exist' in run.stdout


@pytest.mark.parametrize("says", [
    CUT_OFF,  # a dump cut off part way
    ROLE_MISSING + "\n" + 'pg_restore: error: could not execute query: ERROR:  relation "abc" does not exist',
    "",  # failed and said nothing
], ids=["cut-off dump", "a missing role and another error", "nothing said"])
def test_restore_says_it_failed_unless_every_error_is_a_missing_role(tmp_path, says):
    deploy, log, env, dump = _restore(tmp_path, says)
    run = subprocess.run([SH, str(deploy / "restore.sh"), str(dump)], input="restore\n", env=env,
                         capture_output=True, text=True)
    assert run.returncode == 1
    assert "THE RESTORE FAILED" in run.stdout
    assert "may be incomplete" in run.stdout and "Restore another backup" in run.stdout
    assert "The data has restored" not in run.stdout
    if says:
        assert says.splitlines()[-1] in run.stdout
    assert _calls(log)[-1] == "compose start backend md-worker"


@pytest.mark.parametrize("sig, code", [(signal.SIGHUP, 129), (signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_an_interrupted_restore_still_starts_the_site_and_worker_again(tmp_path, sig, code):
    deploy, log, env, dump = _restore(tmp_path, CUT_OFF, HOLD="1")
    run = subprocess.Popen([SH, str(deploy / "restore.sh"), str(dump)], stdin=subprocess.PIPE, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    run.stdin.write("restore\n")
    run.stdin.flush()
    for _ in range(100):
        if (log / "restoring").exists():
            break
        time.sleep(0.05)
    run.send_signal(sig)
    run.communicate(timeout=10)
    assert run.returncode == code
    assert _calls(log)[-1] == "compose start backend md-worker"


@pytest.mark.parametrize("script, setting", [
    ("create-md-reader.sh", "MD_READER_PASSWORD"),
    ("create-saa-login.sh", "SAA_ENGINE_PASSWORD"),
])
def test_a_login_scripts_password_goes_on_standard_input_never_the_command_line(tmp_path, script, setting):
    deploy, log, env = _setup(tmp_path, [script], [f"{setting}={PASSWORD}"])
    run = subprocess.run([SH, str(deploy / script)], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    calls = (log / "calls").read_text()
    assert "psql" in calls and PASSWORD not in calls
    assert (log / "stdin").read_text().splitlines()[0] == f"\\set pw '{PASSWORD}'"


@pytest.mark.parametrize("script, setting", [
    ("create-md-reader.sh", "MD_READER_PASSWORD"),
    ("create-saa-login.sh", "SAA_ENGINE_PASSWORD"),
])
def test_a_password_with_other_characters_is_refused(tmp_path, script, setting):
    deploy, log, env = _setup(tmp_path, [script], [f"{setting}=abc'def"])
    run = subprocess.run([SH, str(deploy / script)], env=env, capture_output=True, text=True)
    assert run.returncode == 1 and "letters and digits only" in run.stderr
    assert not (log / "calls").exists()
