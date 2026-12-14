import sys
import unittest

sys.path.insert(0, "Data_Inspection")

from check_availability import resolve_status


class TestAvailability(unittest.TestCase):

    def test_active_job(self):
        evidence = {
            ("ats", "greenhouse", "example", "101"): (
                "https://boards.greenhouse.io/example/jobs/101",
                "active",
                "2026-12-13T10:00:00+00:00"
            )
        }

        status, _, _ = resolve_status(evidence)
        self.assertEqual(status, "active")

    def test_closed_job(self):
        evidence = {
            ("ats", "greenhouse", "example", "101"): (
                None,
                "closed",
                "2026-12-13T10:00:00+00:00"
            )
        }

        status, _, _ = resolve_status(evidence)
        self.assertEqual(status, "closed")

    def test_unknown_job(self):
        evidence = {
            ("ats", "greenhouse", "example", "101"): (
                None,
                "unknown",
                None
            )
        }

        status, _, _ = resolve_status(evidence)
        self.assertEqual(status, "unknown")


if __name__ == "__main__":
    unittest.main()
