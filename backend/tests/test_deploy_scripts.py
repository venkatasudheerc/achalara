"""The server's shell scripts, run against a stand-in for docker that records what it is asked.

Nothing reaches a real database or container: a fake ``docker`` on the PATH writes its
arguments and its standard input to files, and can be told to fail one command."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PASSWORD = "abc123def456"  # invented

FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$LOG/calls"
case "$*" in
    *pg_restore*) cat > /dev/null; echo 'pg_restore: error: could not execute query: ERROR:  role "xyz_login" does not exist' >&2; exit 1 ;;
    *psql*) cat > "$LOG/stdin" ;;
esac
exit 0
"""

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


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
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "LOG": str(log)}
    return deploy, log, env


def test_restore_starts_the_site_and_worker_again_and_shows_pg_restores_errors(tmp_path):
    deploy, log, env = _setup(tmp_path, ["restore.sh"])
    dump = tmp_path / "invented.dump"
    dump.write_bytes(b"not a real dump")
    run = subprocess.run(["sh", str(deploy / "restore.sh"), str(dump)], input="restore\n", env=env,
                         capture_output=True, text=True)
    calls = (log / "calls").read_text().splitlines()
    assert calls[0] == "compose stop backend md-worker"
    assert any("pg_restore --clean --if-exists --no-owner" in c for c in calls)
    assert not any("--no-privileges" in c for c in calls)  # md_reader keeps its grants
    assert calls.index("compose start backend md-worker") > next(i for i, c in enumerate(calls) if "pg_restore" in c)
    assert run.returncode == 1
    assert "pg_restore reported errors" in run.stdout
    assert 'role "xyz_login" does not exist' in run.stdout


@pytest.mark.parametrize("script, setting", [
    ("create-md-reader.sh", "MD_READER_PASSWORD"),
    ("create-saa-login.sh", "SAA_ENGINE_PASSWORD"),
])
def test_a_login_scripts_password_goes_on_standard_input_never_the_command_line(tmp_path, script, setting):
    deploy, log, env = _setup(tmp_path, [script], [f"{setting}={PASSWORD}"])
    run = subprocess.run(["sh", str(deploy / script)], env=env, capture_output=True, text=True)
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
    run = subprocess.run(["sh", str(deploy / script)], env=env, capture_output=True, text=True)
    assert run.returncode == 1 and "letters and digits only" in run.stderr
    assert not (log / "calls").exists()
