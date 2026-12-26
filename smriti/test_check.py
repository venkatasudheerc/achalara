"""Each guardrail refuses what it should and leaves the rest. Run: python3 -m unittest discover smriti"""
import unittest

import check


def lines(found):
    return [message for _, message in found]


class Checks(unittest.TestCase):
    # Built from pieces, so this file does not trip the check it tests.
    def test_secrets(self):
        for secret in (
            "-----BEGIN RSA " + "PRIVATE KEY-----",
            "sk-ant-" + "a" * 30,
            "AKIA" + "A" * 16,
            "ghp_" + "a" * 36,
            "123456789:" + "AA" + "b" * 33,
            "re_" + "a" * 8 + "_" + "b" * 20,
            "access-production-" + "0" * 8 + "-0000-0000-0000-" + "0" * 12,
        ):
            found = lines(check.check_text("a.py", f'x = "{secret}"'))
            self.assertEqual(len(found), 1, secret[:12])
            self.assertNotIn(secret, found[0])

    def test_emails(self):
        self.assertTrue(lines(check.check_text("a.md", "pat@" + "somebank.com")))
        for fine in ("pat@example.com", "a@mail.example.com", "x@firm.example", "@router.get"):
            self.assertEqual(lines(check.check_text("a.md", fine)), [])

    def test_addresses(self):
        self.assertTrue(lines(check.check_text("a.md", "ssh 8.8." + "8.8")))
        for fine in ("127.0.0.1:5432", "0.0.0.0", "10.0.0.4", "1.2.3", "999.1.1.1"):
            self.assertEqual(lines(check.check_text("a.md", fine)), [])

    def test_example_settings_are_empty(self):
        path = "deploy/.env.example"
        self.assertTrue(lines(check.check_text(path, "PLAID_SECRET=abc123")))
        for fine in ("PLAID_SECRET=", "WEBULL_APP_KEY=your_webull_app_key_here", "LOG_LEVEL=INFO"):
            self.assertEqual(lines(check.check_text(path, fine)), [])

    def test_private_files(self):
        for path in ("deploy/.env", ".env.local", "docs/OPEN_ITEMS.md", "a/b.dump", "x.XLSX", "k.pem"):
            self.assertTrue(list(check.check_path(path)), path)
        for path in ("deploy/.env.example", "backend/app/config.py", "backend/app/md/keys.py"):
            self.assertEqual(list(check.check_path(path)), [], path)

    def test_data_files_only_among_the_fixtures(self):
        for path in ("backend/tests/fixtures/report.xlsx", "saa/tests/fixtures/closes.db"):
            self.assertEqual(list(check.check_path(path)), [], path)
        for path in ("backend/tests/report.xlsx", "backend/fixtures/report.xlsx",
                     "backend/tests/fixtures/.env", "backend/tests/fixtures/k.pem",
                     "backend/tests/fixtures/live.dump"):
            self.assertTrue(list(check.check_path(path)), path)

    def test_boundary(self):
        def found(path, code):
            return lines(check.check_boundary(path, code))

        self.assertTrue(found("saa/engine/run.py", "from app.md import read"))
        self.assertTrue(found("saa/engine/run.py", "def f():\n    import backend.app"))
        self.assertTrue(found("backend/app/main.py", "import saa.engine"))
        self.assertEqual(found("backend/app/main.py", "from app.md import read"), [])
        self.assertEqual(found("saa/engine/run.py", "from saa.engine import x\nfrom . import app"), [])

    def test_decisions(self):
        good = "# T\n\nStatus: Accepted\nDecided by: Sai, 2026-01-02\n"
        name = "smriti/decisions/2026-01-02-a-choice.md"
        self.assertEqual(lines(check.check_decision(name, good)), [])
        self.assertTrue(lines(check.check_decision("smriti/decisions/choice.md", good)))
        self.assertTrue(lines(check.check_decision(name, good.replace("Accepted", "Maybe"))))
        self.assertTrue(lines(check.check_decision(name, good.replace("Decided by", "By"))))


if __name__ == "__main__":
    unittest.main()
