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


class TestFrontB(unittest.TestCase):
    def test_calibration_ini_roundtrip_and_conversion(self):
        from openhantek_mcp.calibration import (Calibration, load_ini,
                                               write_ini, bytes_to_offset,
                                               byte_to_gain)
        tmp = tempfile.TemporaryDirectory()
        cal = Calibration(offset={(0, 1000): 3.0}, gain={(0, 1000): 1.02})
        path = Path(tmp.name) / "DSO-6022BE_ABC_calibration.ini"
        write_ini(cal, path)
        loaded = load_ini(path)
        self.assertEqual(loaded.offset_for(0, 1000), 3.0)
        self.assertEqual(loaded.gain_for(0, 1000), 1.02)
        # QSettings alternate layout: [offset] ch0\1000mV=
        alt = Path(tmp.name) / "alt.ini"
        alt.write_text("[offset]\nch1\\500mV=-2.5\n[gain]\nch1\\500mV=0.99\n")
        loaded2 = load_ini(alt)
        self.assertEqual(loaded2.offset_for(1, 500), -2.5)
        self.assertEqual(bytes_to_offset(0x80, 0x80), 128.0)
        self.assertEqual(byte_to_gain(0xFF), 1.0)
        v = cal.counts_to_volts([128 + 3 + 24.75], 0, 1000)
        self.assertAlmostEqual(float(v[0]), 1.02, places=6)
        tmp.cleanup()

    def test_usb_backend_fake_transport(self):
        from openhantek_mcp.usb_backend import (FakeTransport, cal_freq_code,
                                               parse_intel_hex)
        self.assertEqual(cal_freq_code(1000), 1)
        self.assertEqual(cal_freq_code(32), 103)
        segs = parse_intel_hex(":020000040000FA\n:0400000001020304F2\n:00000001FF\n")
        self.assertEqual(segs, [(0, b"\x01\x02\x03\x04")])
        tmp = tempfile.TemporaryDirectory()
        fake = FakeTransport()
        dev = DeviceManager(backend="hantek6022", capture_dir=tmp.name,
                            usb_transport=fake)
        dev.connect()
        dev.set_channel("ch2", enabled=True)
        result = dev.capture(kind="scope")
        self.assertGreater(result["samples"], 1000)
        codes = [w[0] for w in fake.writes]
        for code in (0xE0, 0xE1, 0xE2, 0xE4, 0xE6, 0xE3):
            self.assertIn(code, codes)
        with self.assertRaises(Exception):
            dev.write_eeprom()  # guarded
        out = dev.write_eeprom(confirm="WRITE_EEPROM")
        self.assertEqual(out["eeprom_written_bytes"], 16)
        self.assertTrue(fake.eeprom_writes)
        tmp.cleanup()

    def test_sigrok_args_and_csv_parsing(self):
        from openhantek_mcp.config import ScopeConfig
        from openhantek_mcp.sigrok_io import parse_sigrok_csv, scope_args, vdiv_str
        self.assertEqual(vdiv_str(0.1), "100mV")
        self.assertEqual(vdiv_str(2.0), "2V")
        cfg = ScopeConfig()
        cfg.ch2.enabled = True
        args = scope_args(cfg, "out.csv")
        joined = " ".join(args)
        self.assertIn("channel_group=CH1:vdiv=1V", joined)
        self.assertIn("channel_group=CH2:vdiv=1V", joined)
        text = "; sigrok comment\n; more\n0.000,1.5,-2.5\n0.001,1.6,-2.4\n"
        arr = parse_sigrok_csv(text, 2)
        self.assertEqual(arr.shape, (2, 2))
        self.assertAlmostEqual(arr[0, 0], 1.5)
        arr2 = parse_sigrok_csv("CH1,CH2\n3,4\n5,6\n", 2)
        self.assertEqual(arr2.shape, (2, 2))

    def test_calibrate_offset_guided(self):
        tmp = tempfile.TemporaryDirectory()
        dev = DeviceManager(backend="simulator", capture_dir=tmp.name)
        with self.assertRaises(Exception):
            dev.calibrate_offset()  # inputs not shorted
        out = dev.calibrate_offset(inputs_shorted=True, write_ini_file=True)
        self.assertIn("ch1/1000mV", out["measured_offset_counts"])
        self.assertTrue(Path(out["ini_written"]).exists())
        tmp.cleanup()


class TestSigrokMock(unittest.TestCase):
    """Drive the sigrok backend with a fake sigrok-cli executable."""

    def _fake_cli(self, tmp: str) -> str:
        import os
        import stat
        import sys
        script = Path(tmp) / "fake_sigrok.py"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"open({str(Path(tmp) / 'args.json')!r}, 'a').write(json.dumps(args) + '\\n')\n"
            "if '--scan' in args:\n"
            "    print('fx2lafw - sigrok FX2 LA (16ch) with 16 channels')\n"
            "    raise SystemExit(0)\n"
            "out = args[args.index('--output-file') + 1]\n"
            "samples = int(args[args.index('--samples') + 1])\n"
            "logic = 'fx2lafw' in args\n"
            "with open(out, 'w') as fh:\n"
            "    fh.write('; fake sigrok comment\\n')\n"
            "    for i in range(samples):\n"
            "        fh.write('1,0\\n' if logic else '0.5,-0.5\\n')\n")
        if sys.platform == "win32":
            bat = Path(tmp) / "fake-sigrok-cli.bat"
            bat.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
            return str(bat)
        exe = Path(tmp) / "fake-sigrok-cli"
        exe.write_text(f"#!{sys.executable}\n" + script.read_text())
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        return str(exe)

    def test_scope_and_logic_via_mock(self):
        import json as _json
        tmp = tempfile.TemporaryDirectory()
        cli = self._fake_cli(tmp.name)
        dev = DeviceManager(backend="sigrok", capture_dir=tmp.name,
                            sigrok_cli=cli)
        dev.connect()
        dev.set_channel("ch2", enabled=True, volts_per_div=0.1)
        result = dev.capture(kind="scope")
        self.assertGreater(result["samples"], 1000)
        dev.set_logic(channels=[0, 1], channel_names={"0": "TX"},
                      trigger_pattern={"0": "rising", "1": "high"},
                      pretrigger_fraction=0.25, record_length=2000)
        logic = dev.capture(kind="logic")
        self.assertEqual(logic["samples"], 2000)
        calls = [_json.loads(line)
                 for line in (Path(tmp.name) / "args.json").read_text().splitlines()]
        scope_call = next(c for c in calls if "hantek-6xxx" in c)
        self.assertIn("channel_group=CH2:vdiv=100mV", scope_call)
        logic_call = next(c for c in calls if "fx2lafw" in c)
        joined = " ".join(logic_call)
        self.assertIn("captureratio=25", joined)
        self.assertIn("D0=r,D1=1", joined)
        self.assertIn("D0=TX", joined)
        tmp.cleanup()


class TestExperimentTemplates(unittest.TestCase):
    KNOWN_STEPS = {"set_scope", "set_channel", "set_trigger", "set_logic",
                   "capture", "measure", "wait_s", "start", "stop", "repeat",
                   "sweep", "assert", "trend", "autoset", "decode"}

    def _templates(self):
        root = Path(__file__).resolve().parents[1] / "examples" / "experiments"
        return sorted(root.glob("*.json"))

    def _check_steps(self, steps):
        for step in steps:
            kind = next(k for k in step if k != "steps")
            self.assertLessEqual(len(step), 2, step)
            self.assertIn(kind, self.KNOWN_STEPS)
            if kind == "repeat":
                self._check_steps(step["repeat"]["steps"] if isinstance(
                    step["repeat"], dict) else step.get("steps", []))
            if kind == "sweep":
                self._check_steps(step["sweep"].get("steps", []))

    def test_all_templates_valid(self):
        import json as _json
        files = self._templates()
        self.assertEqual(len(files), 20)
        for f in files:
            tpl = _json.loads(f.read_text())
            meta = tpl["meta"]
            for field in ("id", "title", "purpose", "wiring", "safety",
                          "expected_results"):
                self.assertTrue(meta.get(field), f"{f.name}: meta.{field}")
            self.assertFalse(meta["hardware_validated"])
            self._check_steps(tpl["steps"])

    def test_simulator_runnable_templates_execute(self):
        import json as _json
        for f in self._templates():
            tpl = _json.loads(f.read_text())
            if not tpl["meta"].get("simulator_runnable"):
                continue
            tmp = tempfile.TemporaryDirectory()
            dev = DeviceManager(backend="simulator", capture_dir=tmp.name)
            # keep the sweep's waits and record sizes test-friendly
            manifest = dev.experiment_run(tpl)
            self.assertIn("passed", manifest, f.name)
            self.assertTrue(Path(manifest["report_file"]).exists(), f.name)
            tmp.cleanup()


class TestThemesAndSpectrumPng(unittest.TestCase):
    def test_themes_render_and_default_dark(self):
        from openhantek_mcp import render
        tmp = tempfile.TemporaryDirectory()
        dev = DeviceManager(backend="simulator", capture_dir=tmp.name)
        self.assertEqual(dev.theme, "dark")  # default unchanged
        self.assertEqual(render.THEMES["dark"]["bg"], "#101418")
        self.assertEqual(render.THEMES["dark"]["ch1"], "#ffd23f")
        for theme in sorted(render.THEMES):
            result = dev.capture(kind="scope", label=theme, theme=theme)
            png = Path(result["files"]["png"])
            self.assertTrue(png.exists(), theme)
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(result["theme"], theme)
        with self.assertRaises(ValueError):
            dev.set_theme("neon")
        dev.set_theme("light")
        self.assertEqual(dev.capture(kind="logic")["theme"], "light")
        tmp.cleanup()

    def test_spectrum_png_and_peak(self):
        tmp = tempfile.TemporaryDirectory()
        dev = DeviceManager(backend="simulator", capture_dir=tmp.name)
        dev.capture(kind="scope")
        spec = dev.spectrum("ch1", theme="classic")
        self.assertAlmostEqual(spec["dominant_frequency_hz"], 1000.0, delta=60)
        png = Path(spec["png"])
        self.assertTrue(png.exists())
        self.assertEqual(png.name, "spectrum-ch1.png")
        self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        tmp.cleanup()
