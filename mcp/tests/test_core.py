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


def _uart_signal(text=b"Hi!", baud=1000, rate=100_000):
    bit = rate // baud
    samples = [1] * bit
    for byte in text:
        samples += [0] * bit
        for k in range(8):
            samples += [(byte >> k) & 1] * bit
        samples += [1] * bit
    samples += [1] * bit
    v = __import__("numpy").array(samples)
    return __import__("numpy").arange(len(v)) / rate, v


class TestFrontC(unittest.TestCase):
    def test_uart_spi_i2c_onewire_can(self):
        import numpy as np
        from openhantek_mcp import decoders as dec
        t, v = _uart_signal()
        tx = dec.decode_uart(t, v, baud=1000)
        self.assertEqual([x["value"] for x in tx], [72, 105, 33])

        # SPI mode 0, MOSI=0xA5, CS active low
        clk, mosi, cs = [0], [0], [1]
        for k in range(7, -1, -1):
            bit = (0xA5 >> k) & 1
            clk += [0, 1]; mosi += [bit, bit]; cs += [0, 0]
        clk += [0]; mosi += [0]; cs += [1]
        tx = dec.decode_spi(np.arange(len(clk)) / 1e6, np.array(clk),
                            np.array(mosi), None, np.array(cs), mode=0)
        self.assertEqual(tx[0]["mosi"], 0xA5)

        # I2C write 0x42 to address 0x27, ACKs
        scl, sda = [1, 1], [1, 0]  # START
        for byte in (0x27 << 1, 0x42):
            for k in range(7, -1, -1):
                scl += [0, 1]; sda += [(byte >> k) & 1] * 2
            scl += [0, 1]; sda += [0, 0]  # ACK
        scl += [0, 1, 1]; sda += [0, 0, 1]  # STOP
        tx = dec.decode_i2c(np.arange(len(scl)) / 1e6, np.array(scl), np.array(sda))
        self.assertEqual(tx[0]["address"], 0x27)
        self.assertEqual(tx[0]["data"], [0x42])
        self.assertEqual(tx[0]["acks"], [True, True])

        # 1-Wire reset + presence + byte 0xCC, 1 us/sample
        v = [1] * 10 + [0] * 480 + [1] * 30 + [0] * 100 + [1] * 50
        for k in range(8):
            low = 6 if (0xCC >> k) & 1 else 60
            v += [0] * low + [1] * 70
        tx = dec.decode_onewire(np.arange(len(v)) / 1e6, np.array(v))
        kinds = [x["type"] for x in tx]
        self.assertIn("onewire_reset", kinds)
        self.assertIn("onewire_presence", kinds)
        self.assertEqual([x["value"] for x in tx if x["type"] == "onewire_byte"], [0xCC])

        # CAN classic frame id=0x123 data=[0xDE,0xAD], 10 samples/bit
        bits = [0] + [(0x123 >> k) & 1 for k in range(10, -1, -1)] + [0, 0, 0]
        bits += [(2 >> k) & 1 for k in range(3, -1, -1)]
        for byte in (0xDE, 0xAD):
            bits += [(byte >> k) & 1 for k in range(7, -1, -1)]
        bits += [0] * 15 + [1] * 12  # CRC+delim+ACK+EOF (not verified)
        stuffed, run, last = [], 0, None
        for b in bits[:19 + 16 + 15]:
            stuffed.append(b)
            run = run + 1 if b == last else 1
            last = b
            if run == 5:
                stuffed.append(1 - b); run, last = 0, None
        stuffed += [1] * 12
        v = np.repeat(np.array([1] * 5 + stuffed), 10)
        tx = dec.decode_can(np.arange(len(v)) / 5e6, v, baud=500_000)
        self.assertEqual(tx[0]["id"], 0x123)
        self.assertEqual(tx[0]["data"], [0xDE, 0xAD])

    def test_logic_names_pattern_vcd_decode_tool(self):
        tmp = tempfile.TemporaryDirectory()
        dev = DeviceManager(backend="simulator", capture_dir=tmp.name)
        dev.set_logic(channels=[0, 1, 8], channel_names={"0": "TX", "1": "RX"},
                      trigger_pattern={"0": "rising", "1": "high"},
                      record_length=5000)
        result = dev.capture(kind="logic")
        self.assertEqual(result["measurements"]["d0"]["name"], "TX")
        vcd = Path(result["meta"]["vcd"]).read_text()
        self.assertIn("TX", vcd)
        self.assertIn("$timescale", vcd)
        out = dev.decode("uart", {"tx": 8}, {"baud": 1000})
        self.assertEqual(out["protocol"], "uart")
        tmp.cleanup()
