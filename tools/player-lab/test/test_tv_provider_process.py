"""Offline fixtures for explicit PID state and the bounded ps fallback."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tv-provider-process.py"
SPEC = importlib.util.spec_from_file_location("provider_process", SCRIPT)
process = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(process)

PACKAGE = "com.kulchaflo.tv"


class ProcessProbeTests(unittest.TestCase):
    def test_pidof_absent_is_confirmed_and_does_not_use_fallback(self):
        result = process.parse_pidof(0, "__KF_PIDOF_STATUS=1\n")
        self.assertEqual((result["state"], result["diagnostic_status"], result["probe_method"]),
                         ("absent", "success", "pidof"))
        self.assertNotIn("fallback_required", result)

    def test_pidof_unavailable_remains_unknown_until_complete_ps_result(self):
        unavailable = process.parse_pidof(0, "sh: pidof: not found\n__KF_PIDOF_STATUS=127\n")
        self.assertEqual(unavailable["state"], "unknown")
        self.assertEqual(unavailable["diagnostic_status"], "command_unavailable")
        self.assertTrue(unavailable["fallback_required"])

        output = "PID NAME\n 412 " + PACKAGE + "\n__KF_PS_STATUS=0\n"
        result = process.parse_ps(0, output, PACKAGE)
        self.assertEqual((result["state"], result["process_id"], result["probe_method"]),
                         ("running", "412", "ps_fallback"))
        self.assertEqual(result["pidof_diagnostic_status"], "command_unavailable")

    def test_complete_ps_without_exact_process_confirms_absence(self):
        result = process.parse_ps(0, "PID NAME\n 1 init\n 2 system_server\n__KF_PS_STATUS=0\n", PACKAGE)
        self.assertEqual((result["state"], result["diagnostic_status"]), ("absent", "success"))
        self.assertEqual(result["fallback_status"], "success")

    def test_ambiguous_or_malformed_ps_never_becomes_absent(self):
        values = [
            "PID NAME\n 412 " + PACKAGE + "\n 413 " + PACKAGE + "\n__KF_PS_STATUS=0\n",
            "PID NAME\n 412 " + PACKAGE + ":gecko\n__KF_PS_STATUS=0\n",
            "PID NAME\n 412\n__KF_PS_STATUS=0\n",
            "USER PID CMD\nagent 412 " + PACKAGE + "\n__KF_PS_STATUS=0\n",
            "PID NAME\n 412 " + PACKAGE + "\n",
        ]
        for value in values:
            with self.subTest(value=value):
                result = process.parse_ps(0, value, PACKAGE)
                self.assertEqual(result["state"], "unknown")

    def test_probe_uses_ps_only_for_pidof_127(self):
        calls = []
        results = [
            {"status": "success", "stdout": "pidof: unavailable\n__KF_PIDOF_STATUS=127\n"},
            {"status": "success", "stdout": "PID NAME\n 412 " + PACKAGE + "\n__KF_PS_STATUS=0\n"},
        ]
        def fake_command(args, **kwargs):
            calls.append(args)
            return results.pop(0)

        with patch.object(process, "bounded_command", side_effect=fake_command):
            result = process.probe(PACKAGE)
        self.assertEqual(result["process_id"], "412")
        self.assertEqual(len(calls), 2)
        self.assertIn("pidof " + PACKAGE, calls[0][-1])
        self.assertIn("ps -A -o PID,NAME", calls[1][-1])

        with patch.object(process, "bounded_command", return_value={
                "status": "success", "stdout": "__KF_PIDOF_STATUS=1\n"}) as command:
            absent = process.probe(PACKAGE)
        self.assertEqual(absent["state"], "absent")
        command.assert_called_once()

    def test_pidof_and_ps_command_failures_are_not_absence(self):
        with patch.object(process, "bounded_command", return_value={"status": "timeout", "stdout": ""}):
            result = process.probe(PACKAGE)
        self.assertEqual((result["state"], result["diagnostic_status"]), ("unknown", "timeout"))

        with patch.object(process, "bounded_command", side_effect=[
                {"status": "success", "stdout": "pidof missing\n__KF_PIDOF_STATUS=127\n"},
                {"status": "output_truncated", "stdout": ""},
        ]):
            result = process.probe(PACKAGE)
        self.assertEqual((result["state"], result["diagnostic_status"]), ("unknown", "output_truncated"))


if __name__ == "__main__":
    unittest.main()
