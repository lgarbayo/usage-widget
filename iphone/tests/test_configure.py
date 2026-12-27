# SPDX-License-Identifier: MIT
import os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import configure


class Setup(unittest.TestCase):
    def test_asks_and_builds_the_config(self):
        with tempfile.TemporaryDirectory() as web:
            answers = iter(["fr", "es", "5", "2", "Work", "claude", web, "Work", "Phone", "antigravity",
                            web, "http://example.com", "https://example.com/files/"])
            with mock.patch("builtins.input", lambda _: next(answers)), mock.patch("builtins.print"):
                config = configure.usage.check_config(configure.ask_config())
            self.assertEqual([a["name"] for a in config["accounts"]], ["Work", "Phone"])
            self.assertEqual(config["language"], "es")
            secret = os.path.basename(config["output_dir"])
            self.assertGreaterEqual(len(secret), 32)
            self.assertEqual(config["url"], f"https://example.com/files/{secret}/")

    def test_generate_fills_the_templates(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("widget.js", "install.html"):
                with open(os.path.join(folder, name), "w") as f:
                    f.write('const URL = "__URL__", LANGUAGE = "__LANGUAGE__";')
            out = os.path.join(folder, "out")
            configure.generate({"output_dir": out, "url": "https://example.com/s/", "language": "es"}, folder)
            for name in ("widget.js", "index.html"):
                with open(os.path.join(out, name)) as f:
                    self.assertEqual(f.read(), 'const URL = "https://example.com/s/usage.json", LANGUAGE = "es";')

    def test_cron_keeps_other_lines(self):
        line = configure.cron_line()
        once = configure.with_cron_line("MAILTO=me\n0 3 * * * backup\n", line)
        self.assertEqual(once, f"MAILTO=me\n0 3 * * * backup\n{line}\n")
        self.assertEqual(configure.with_cron_line(once, line), once)


if __name__ == "__main__":
    unittest.main()
