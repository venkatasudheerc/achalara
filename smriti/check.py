#!/usr/bin/env python3
"""The guardrails a machine can hold (smriti/README.md). Run: python3 smriti/check.py

Reads every file git tracks, or is about to. Standard library only, so it runs anywhere.
It knows the shapes below and no others: a client's name or figures still need a person.
"""
import ast
import ipaddress
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SECRETS = {
    "a private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "an Anthropic key": r"\bsk-ant-[\w-]{20,}",
    "an AWS access key": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "a GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_\w{50,})",
    "a Telegram bot token": r"\b\d{8,10}:AA[\w-]{33}(?![\w-])",
    "a Resend key": r"\bre_[A-Za-z0-9]{8,}_[A-Za-z0-9]{16,}",
    "a Plaid access token": r"\baccess-(?:sandbox|development|production)-[0-9a-f]{8}-[0-9a-f-]{27}",
}
SECRETS = {name: re.compile(pattern) for name, pattern in SECRETS.items()}

EMAIL = re.compile(r"[\w.%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
# Domains that belong to nobody, or that the tests already use for invented people.
INVENTED = {"example.com", "example.org", "example.net", "test.com", "acme.com", "nowhere-at-all.com"}
INVENTED_ENDINGS = (".example", ".invalid", ".test", ".localhost", ".example.com", ".example.org")
ALLOWED_EMAILS = {"noreply@anthropic.com"}
IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")

SETTING = re.compile(r"^\s*(\w*(?:KEY|SECRET|PASSWORD|TOKEN))\s*=\s*([^#\s]+)")
PRIVATE_FILES = re.compile(
    r"(^|/)(\.env(\.(?!example$)[^/]*)?|[^/]*\.(pem|key|p12|dump|sqlite3?|db|xlsx?|ofx|qfx))$", re.I
)
# The one place a data file may be committed. What is inside must be invented: this cannot tell.
FIXTURES = re.compile(r"^(backend|saa)/tests/fixtures/.*\.(sqlite3?|db|xlsx?|ofx|qfx)$", re.I)

DECISION = re.compile(r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.md")
STATUS = re.compile(r"^Status: (Proposed|Accepted|Replaced by \S+\.md)$", re.M)


def check_path(path):
    if path.startswith("docs/"):
        yield "docs/ is local only and never committed"
    if PRIVATE_FILES.search(path) and not FIXTURES.search(path):
        yield "this kind of file can hold secrets or client data and is never committed"


def check_text(path, text):
    """Problems in one file's text, as (line number, message). Never repeats what it found."""
    for number, line in enumerate(text.splitlines(), 1):
        for name, pattern in SECRETS.items():
            if pattern.search(line):
                yield number, f"looks like {name}"
        for match in EMAIL.finditer(line):
            domain = match[1].lower()
            if domain not in INVENTED and not domain.endswith(INVENTED_ENDINGS):
                if match[0].lower() not in ALLOWED_EMAILS:
                    yield number, "an email address that may be real; use example.com"
        for match in IPV4.finditer(line):
            try:
                public = ipaddress.ip_address(match[0]).is_global
            except ValueError:
                continue
            if public:
                yield number, "a public IP address"
        if path.endswith(".env.example"):
            setting = SETTING.match(line)
            if setting and not re.fullmatch(r"your_\w+_here", setting[2]):
                yield number, f"{setting[1]} has a value; leave it empty in an example"


def check_boundary(path, text):
    """backend/ and saa/ never import each other."""
    side = path.split("/")[0]
    forbidden = {"backend": {"saa"}, "saa": {"app", "backend"}}.get(side)
    if not forbidden or not path.endswith(".py"):
        return
    try:
        tree = ast.parse(text)
    except SyntaxError as error:
        yield error.lineno or 1, "cannot be read as Python, so its imports were not checked"
        return
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module]
        for name in names:
            if name.split(".")[0] in forbidden:
                yield node.lineno, f"{side}/ imports {name}; the two sides share no code"


def check_decision(path, text):
    if not path.startswith("smriti/decisions/"):
        return
    if not DECISION.fullmatch(path.split("/", 2)[2]):
        yield 1, "name a decision YYYY-MM-DD-short-name.md"
    if not STATUS.search(text):
        yield 1, "needs a line 'Status: Proposed', 'Accepted' or 'Replaced by <file>.md'"
    if not re.search(r"^Decided by: \S", text, re.M):
        yield 1, "needs a line 'Decided by: ...'"


def files():
    """Tracked files, and new ones git does not ignore."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, check=True, capture_output=True,
    ).stdout.decode()
    return sorted(set(filter(None, out.split("\0"))))


def main():
    problems, seen = [], 0
    for path in files():
        file = ROOT / path
        if not file.is_file():  # deleted, not yet committed
            continue
        seen += 1
        problems += [f"{path}: {message}" for message in check_path(path)]
        data = file.read_bytes()
        if b"\0" in data:
            continue
        text = data.decode("utf-8", errors="replace")
        for check in (check_text, check_boundary, check_decision):
            problems += [f"{path}:{line}: {message}" for line, message in check(path, text)]
    for problem in problems:
        print(problem)
    print(f"{seen} files checked, {len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
