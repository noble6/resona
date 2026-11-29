"""Output modes never switch the microphone off (regression for the vanishing-mic report)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from resona import hardware  # noqa: E402

# the real profile list of a Realtek ALC (HDA Intel PCH) card
NAMES = ["output:analog-stereo+input:analog-stereo", "output:analog-stereo",
         "output:iec958-stereo+input:analog-stereo", "output:iec958-stereo",
         "output:analog-surround-21+input:analog-stereo", "output:analog-surround-51+input:analog-stereo",
         "output:analog-surround-21", "output:analog-surround-51",
         "output:iec958-ac3-surround-51+input:analog-stereo", "output:iec958-ac3-surround-51", "pro-audio"]
PROFILES = [{"name": n, "description": n, "available": True, "kind": hardware.profile_kind(n)} for n in NAMES]


class OutputModes(unittest.TestCase):
    def test_one_choice_per_output_and_no_pro_audio(self):
        modes = hardware.output_choices(PROFILES, "output:analog-stereo+input:analog-stereo")
        names = [m["name"] for m in modes]
        self.assertEqual(len(names), len(set(names)))
        self.assertNotIn("pro-audio", names)
        self.assertTrue(all("+" not in n and n.startswith("output:") for n in names))
        self.assertEqual([m["name"] for m in modes if m["selected"]], ["output:analog-stereo"])

    def test_every_choice_keeps_the_microphone(self):
        for active in ("output:analog-stereo+input:analog-stereo", "output:analog-surround-21"):
            for m in hardware.output_choices(PROFILES, active):
                picked = hardware.profile_for_output(PROFILES, active, m["name"])
                self.assertTrue(picked.endswith("+input:analog-stereo"), (active, m["name"], picked))

    def test_output_only_card_still_works(self):
        only = [p for p in PROFILES if "+input" not in p["name"]]
        self.assertEqual(hardware.profile_for_output(only, "output:analog-stereo", "output:analog-surround-21"),
                         "output:analog-surround-21")
        self.assertEqual(hardware.profile_for_output(only, "", "output:missing"), "")

    def test_stuck_mic_is_detected_and_fixable(self):
        self.assertTrue(hardware.mic_switched_off(PROFILES, "output:analog-surround-21"))
        self.assertFalse(hardware.mic_switched_off(PROFILES, "output:analog-surround-21+input:analog-stereo"))
        self.assertFalse(hardware.mic_switched_off(PROFILES, "pro-audio"))
        only = [p for p in PROFILES if "+input" not in p["name"]]
        self.assertFalse(hardware.mic_switched_off(only, "output:analog-surround-21"))

    def test_unavailable_variants_are_skipped(self):
        profs = [dict(p, available=not p["name"].startswith("output:analog-surround-21+")) for p in PROFILES]
        self.assertEqual(hardware.profile_for_output(profs, "output:analog-stereo+input:analog-stereo",
                                                     "output:analog-surround-21"), "output:analog-surround-21")


if __name__ == "__main__":
    unittest.main()
