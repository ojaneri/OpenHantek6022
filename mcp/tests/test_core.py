import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openhantek_mcp.device import DeviceManager  # noqa: E402


class TestSimulatorFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dev = DeviceManager(backend="simulator", capture_dir=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            self.dev.set_channel("ch1", volts_per_div=3.0)
        with self.assertRaises(ValueError):
            self.dev.set_scope(sample_rate=12345)
        cfg = self.dev.set_channel("ch2", enabled=True, volts_per_div=0.5,
                                   probe_attenuation=10)
        self.assertEqual(cfg["scope"]["ch2"]["probe_attenuation"], 10)

    def test_start_stop_single_capture_files(self):
        self.dev.set_channel("ch2", enabled=True)
        self.dev.set_trigger(mode="single", level_v=0.0, edge="rising")
        self.assertEqual(self.dev.start()["state"], "running")
        self.assertEqual(self.dev.stop()["state"], "stopped")
        result = self.dev.single()
        self.assertEqual(self.dev.state, "stopped")
        for path in result["files"].values():
            self.assertTrue(Path(path).exists(), path)
        with open(result["files"]["csv"]) as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], ["time_s", "ch1_v", "ch2_v"])
        self.assertGreater(len(rows), 1000)
        m = result["measurements"]["ch1"]
        # simulator: sine at cal_output_hz=1 kHz, amp 0.6*4 V
        self.assertAlmostEqual(m["frequency_hz"], 1000.0, delta=20)
        self.assertAlmostEqual(m["vpp"], 4.8, delta=0.3)
        self.assertIn("phase_ch2_vs_ch1_deg", result["measurements"])
        json.loads(Path(result["files"]["json"]).read_text())

    def test_logic_capture(self):
        self.dev.set_logic(channels=list(range(8)), record_length=10_000)
        result = self.dev.capture(kind="logic")
        self.assertEqual(result["kind"], "logic")
        self.assertTrue(Path(result["files"]["csv"]).exists())
        self.assertGreater(result["measurements"]["d0"]["transitions"], 0)

    def test_spectrum_and_experiment(self):
        self.dev.capture(kind="scope")
        spec = self.dev.spectrum("ch1")
        self.assertAlmostEqual(spec["dominant_frequency_hz"], 1000.0, delta=60)
        manifest = self.dev.experiment_run([
            {"set_trigger": {"level_v": 0.5}},
            {"repeat": 2, "steps": [{"capture": {"kind": "scope", "label": "x"}}]},
            {"measure": {}},
        ])
        self.assertTrue(Path(manifest["manifest_file"]).exists())
        self.assertEqual(len(self.dev.list_captures()), 3)


if __name__ == "__main__":
    unittest.main()


class TestFrontA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dev = DeviceManager(backend="simulator", capture_dir=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_autoset_wait_force_preview(self):
        out = self.dev.autoset()
        self.assertIn("ch1", out["basis"])
        # simulator sine Vpp ~4.9 V at 1x probe -> V/div must cover it at ~70%
        self.assertGreaterEqual(self.dev.scope.ch1.volts_per_div, 1.0)
        self.assertAlmostEqual(self.dev.scope.trigger.level_v, 0.0, delta=0.2)
        waited = self.dev.wait_trigger(timeout_s=2.0)
        self.assertTrue(waited["triggered"])
        self.dev.set_trigger(level_v=100.0)  # never reached
        timed_out = self.dev.wait_trigger(timeout_s=0.2, poll_s=0.01)
        self.assertFalse(timed_out["triggered"])
        forced = self.dev.force_trigger()
        self.assertTrue(forced["meta"]["forced"])
        preview = self.dev.waveform_preview(points=100)
        self.assertEqual(len(preview["time_s"]), 100)
        self.assertEqual(len(preview["ch1_v"]), 100)

    def test_clipping_and_profiles_and_doctor(self):
        self.dev.set_channel("ch1", volts_per_div=0.02)  # tiny range -> clipping
        result = self.dev.capture(kind="scope")
        m = result["measurements"]["ch1"]
        self.assertGreater(m["clipping_fraction"], 0.1)
        self.assertTrue(m["warnings"])
        self.dev.profile_save("bench-a")
        self.assertEqual(self.dev.profile_list()["profiles"], ["bench-a"])
        self.dev.set_channel("ch1", volts_per_div=5.0)
        self.dev.profile_load("bench-a")
        self.assertEqual(self.dev.scope.ch1.volts_per_div, 0.02)
        from openhantek_mcp import doctor as doc
        ids = doc.parse_usb_ids("Bus 001 Device 002: ID 04b4:602a Cypress")
        self.assertEqual(ids, ["04b4:602a"])
        scan = doc.parse_sigrok_scan("fx2lafw - sigrok FX2 LA (16ch) with 16 channels")
        self.assertEqual(scan["logic_channels"], 16)
        self.assertTrue(doc.infer_switch(ids, scan).startswith("H"))
        report = self.dev.doctor()
        self.assertIn("guidance", report)


class TestFrontD(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dev = DeviceManager(backend="simulator", capture_dir=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_sweep_assert_report(self):
        manifest = self.dev.experiment_run([
            {"sweep": {"parameter": "cal_output_hz", "values": [500, 1000],
                       "steps": [{"capture": {"kind": "scope", "label": "sw"}},
                                 {"assert": {"measurement": "ch1.vpp",
                                             "min": 4.0, "max": 5.5}}]}},
            {"assert": {"measurement": "ch1.frequency_hz", "approx": 1000, "tol": 50}},
            {"assert": {"measurement": "ch1.vpp", "min": 99}},  # must fail
        ], label="sweep-test")
        self.assertFalse(manifest["passed"])  # last assert fails on purpose
        self.assertEqual(len(manifest["asserts"]), 4)
        self.assertTrue(manifest["asserts"][0]["passed"])
        report = Path(manifest["report_file"]).read_text()
        self.assertIn("## Captures", report)
        self.assertIn("## Asserts", report)

    def test_trend(self):
        out = self.dev.trend_capture(duration_s=3, window_s=1, realtime=False)
        self.assertEqual(out["windows"], 3)
        rows = Path(out["files"]["csv"]).read_text().strip().splitlines()
        self.assertEqual(len(rows), 4)  # header + 3 windows
        self.assertIn("ch1_vpp", rows[0])
