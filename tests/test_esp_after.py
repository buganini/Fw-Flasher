"""ESPBackend.flash: the profile's "after" applies once the whole procedure
is done, including eFuse burning. Run: env/bin/python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from FwFlasher import esp as espmod
from FwFlasher.esp import ESPBackend


def run_flash(profile):
    """Return the ordered steps: ("esptool", argv) and ("espefuse", argv)."""
    steps = []

    def spawn(cmd, *args, **kwargs):
        steps.append(("esptool", cmd))
        return 0
        yield

    loader = mock.Mock()
    loader.get_security_info.return_value = {
        "flash_crypt_cnt": 0, "parsed_flags": {"SECURE_BOOT_EN": False}}
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "app.bin"), "wb") as f:
            f.write(b"x")
        context = SimpleNamespace(main=SimpleNamespace(
            state=SimpleNamespace(erase_flash=False, root=d), manifest_dir=d, temp_dir=d))
        profile = dict({"type": "esp32c3", "write-flash": [["0x10000", "app.bin"]]}, **profile)
        with mock.patch.object(espmod, "spawn", spawn), \
             mock.patch.object(espmod.esptool.cmds, "detect_chip", return_value=loader), \
             mock.patch.object(ESPBackend, "exec_in_thread",
                               side_effect=lambda f, a: steps.append(("espefuse", a))):
            ESPBackend.flash(context, "/dev/x", profile)
    return steps, context


def after_of(argv):
    found = [a.split("=", 1)[1] for a in argv if a.startswith("--after=")]
    found += [argv[i + 1] for i, a in enumerate(argv) if a == "--after"]
    return found


class AfterTests(unittest.TestCase):
    def test_plain_profile_resets_after_write(self):
        steps, context = run_flash({"after": "hard-reset"})
        self.assertEqual([s[0] for s in steps], ["esptool"])
        self.assertEqual(after_of(steps[0][1]), ["hard-reset"])
        self.assertTrue(context.done and context.ok)

    def test_default_and_underscore_spelling(self):
        for after in (None, "hard_reset"):
            profile = {} if after is None else {"after": after}
            steps, _ = run_flash(profile)
            self.assertEqual(after_of(steps[0][1]), ["hard-reset"])

    def test_efuse_profile_resets_at_the_end(self):
        steps, context = run_flash({"after": "hard-reset",
                                    "efuse": [["SECURE_BOOT_EN", "1"]],
                                    "write-protect-efuse": ["DIS_ICACHE"]})
        self.assertEqual([s[0] for s in steps], ["esptool", "espefuse", "espefuse"])
        self.assertEqual(after_of(steps[0][1]), ["no-reset"])   # no boot before the eFuses
        self.assertIn("burn-efuse", steps[1][1])
        self.assertEqual(after_of(steps[1][1]), ["no-reset"])
        self.assertIn("write-protect-efuse", steps[2][1])
        self.assertEqual(after_of(steps[2][1]), ["hard-reset"])
        self.assertTrue(context.done and context.ok)

    def test_efuse_profile_with_no_reset_stays_in_bootloader(self):
        steps, _ = run_flash({"after": "no-reset", "efuse": [["SECURE_BOOT_EN", "1"]]})
        self.assertEqual([s[0] for s in steps], ["esptool", "espefuse"])
        self.assertEqual(after_of(steps[0][1]), ["no-reset"])
        self.assertEqual(after_of(steps[1][1]), ["no-reset"])

    def test_efuse_only_profile_resets_after_burn_efuse(self):
        steps, _ = run_flash({"after": "hard_reset", "efuse": [["SECURE_BOOT_EN", "1"]]})
        self.assertEqual(after_of(steps[1][1]), ["hard-reset"])

    def test_esptool_only_mode_maps_for_espefuse(self):
        steps, _ = run_flash({"after": "no-reset-stub", "write-protect-efuse": ["DIS_ICACHE"]})
        self.assertEqual(after_of(steps[1][1]), ["no-reset"])


if __name__ == "__main__":
    unittest.main()
