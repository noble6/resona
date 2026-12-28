"""Offline controller regressions; no audio server or GUI is started."""
import sys
import json
import subprocess
import threading
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QThread, QTimer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from resona.backend import Backend
from resona import eqcurve, persistence, presets
from resona.updates import UpdateController


class PresetTests(unittest.TestCase):
    def test_preset_keeps_correction_toggle_and_tuned_preamp(self):
        params = {}
        controller = SimpleNamespace(
            _state={}, _correction_request=0, _apply=params.update, _push_correction=Mock(), _touch=Mock(),
            stateChanged=SimpleNamespace(emit=Mock()), toast=SimpleNamespace(emit=Mock()),
        )
        controller._restore = MethodType(Backend._restore, controller)
        controller._set_correction = MethodType(Backend._set_correction, controller)
        data = {"params": {"corr_on": 0, "corr_preamp": -7},
                "correction": {"filters": [], "preamp": -3}}
        Backend._load_preset_data(controller, data, "disabled correction")
        self.assertEqual(params["corr_on"], 0)
        self.assertEqual(params["corr_preamp"], -7)

    def test_long_legacy_correction_does_not_discard_saved_settings(self):
        section = {"type": "RAW", "b0": 1, "b1": 0, "b2": 0, "a1": 0, "a2": 0}
        saved = {"params": {"bass_amt": 0.8}, "correction": {"filters": [section] * 25}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text(json.dumps(saved))
            with patch("resona.persistence.STATE_FILE", path):
                loaded = Backend._load(None)
        self.assertEqual(loaded["params"]["bass_amt"], 0.8)
        self.assertEqual(len(loaded["correction"]["filters"]), 24)

    def test_clean_preset_clears_previous_correction(self):
        for correction in (None, {}):
            controller = SimpleNamespace(
                _restore=Mock(), _set_correction=Mock(), clearCorrection=Mock(),
                toast=SimpleNamespace(emit=Mock()),
            )
            Backend._load_preset_data(controller, {"params": {}, "correction": correction}, "clean")
            controller.clearCorrection.assert_called_once_with()
            controller._set_correction.assert_not_called()

    def test_preset_with_correction_replaces_previous_correction(self):
        controller = SimpleNamespace(
            _restore=Mock(), _set_correction=Mock(), clearCorrection=Mock(),
            toast=SimpleNamespace(emit=Mock()),
        )
        correction = {"name": "test", "filters": []}
        Backend._load_preset_data(controller, {"params": {}, "correction": correction}, "test")
        controller._set_correction.assert_called_once_with(correction)
        controller.clearCorrection.assert_not_called()


class UpdateTests(unittest.TestCase):
    def test_only_manual_update_forces_restart(self):
        for automatic in (False, True):
            controller = SimpleNamespace(
                _upd={"state": "available"}, _upd_info={"version": "9.0"},
                _closed=False, _set_upd=Mock(),
                _restart_timer=SimpleNamespace(start=Mock()), _try_restart=Mock(),
                _async=lambda work, done: done("/unused/resona"),
            )
            UpdateController.installUpdate(controller, automatic=automatic)
            controller._try_restart.assert_called_once_with(force=not automatic)

    def test_backend_update_slots_delegate_without_changing_arguments(self):
        service = Mock()
        controller = SimpleNamespace(_updates=service)
        Backend.checkUpdates(controller)
        service.checkUpdates.assert_called_once_with()
        Backend.installUpdate(controller)
        Backend.installUpdate(controller, automatic=True)
        self.assertEqual(service.installUpdate.call_args_list, [unittest.mock.call(automatic=False),
                                                               unittest.mock.call(automatic=True)])
        Backend.setUpdateFreq(controller, "monthly")
        service.setUpdateFreq.assert_called_once_with("monthly")
        Backend.setUpdateAuto(controller, False)
        service.setUpdateAuto.assert_called_once_with(False)


class CorrectionTests(unittest.TestCase):
    def controller(self):
        from resona import presets

        params = dict(presets.DEFAULTS, bass_amt=0.8)
        controller = SimpleNamespace(
            _state={"profile": "Music"}, _params=params, _auto_base=None, _correction_request=0,
            _apply=params.update, _push_correction=Mock(), _touch=Mock(),
            shm=SimpleNamespace(sample_rate=48000), toast=SimpleNamespace(emit=Mock()),
        )
        controller._set_correction = MethodType(Backend._set_correction, controller)
        return controller

    def test_import_save_reload_normalizes_gain_without_losing_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for gain in (-30, 30):
                with self.subTest(gain=gain):
                    source = root / "correction.txt"
                    source.write_text(f"Filter: ON PK Fc 1000 Hz Gain {gain} dB Q 1")
                    controller = self.controller()
                    Backend.importCorrection(controller, str(source))
                    with patch("resona.persistence.STATE_FILE", root / "state.json"):
                        Backend._save(controller)
                        loaded = Backend._load(None)
                    self.assertEqual(loaded["profile"], "Music")
                    self.assertEqual(loaded["params"]["bass_amt"], 0.8)
                    self.assertEqual(loaded["correction"]["filters"][0]["gain"], max(-24, min(24, gain)))

    def test_legacy_gain_is_migrated_without_losing_settings(self):
        from resona import validation

        source = {"params": {"bass_amt": 0.8}, "correction": {
            "filters": [{"type": "PK", "freq": 1000, "gain": -30, "q": 1}]}}
        loaded = validation.state(source)
        self.assertEqual(loaded["params"]["bass_amt"], 0.8)
        self.assertEqual(loaded["correction"]["filters"][0]["gain"], -24)
        self.assertEqual(source["correction"]["filters"][0]["gain"], -30)

    def test_invalid_import_leaves_live_settings_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.txt"
            source.write_text("Filter: ON PK Fc 1000 Hz Gain 3 dB Q 0")
            controller = self.controller()
            previous = dict(controller._params)
            Backend.importCorrection(controller, str(source))
            self.assertNotIn("correction", controller._state)
            self.assertEqual(controller._params, previous)
            self.assertTrue(controller.toast.emit.call_args.args[0].startswith("Import failed:"))

    def test_ddc_is_bypassed_at_unsupported_rate_and_restored_at_supported_rate(self):
        controller = SimpleNamespace(
            _state={"correction": {"kind": "vdc", "text": "SR_48000:1,0,0,0,0", "filters": []}},
            _params={"corr_on": 1},
            shm=SimpleNamespace(sample_rate=96000, write_corr=Mock(), write=Mock()),
            toast=SimpleNamespace(emit=Mock()), correctionChanged=SimpleNamespace(emit=Mock()),
        )
        Backend._push_correction(controller)
        controller.shm.write_corr.assert_called_with([])
        controller.shm.write.assert_called_with({"corr_on": 0})
        controller.shm.sample_rate = 48000
        Backend._push_correction(controller)
        self.assertEqual(len(controller.shm.write_corr.call_args.args[0]), 1)
        controller.shm.write.assert_called_with({"corr_on": 1})

    def test_invalid_ddc_rate_section_never_reaches_shared_memory(self):
        for section in ("1,0,0,2,0", "1e999,0,0,0,0"):
            with self.subTest(section=section):
                info = {"kind": "vdc", "text": f"SR_48000:1,0,0,0,0\nSR_96000:{section}",
                        "filters": []}
                controller = SimpleNamespace(
                    _state={"correction": info}, _params={"corr_on": 1},
                    shm=SimpleNamespace(sample_rate=96000, write_corr=Mock(), write=Mock()),
                    toast=SimpleNamespace(emit=Mock()), correctionChanged=SimpleNamespace(emit=Mock()),
                )
                Backend._push_correction(controller)
                controller.shm.write_corr.assert_called_with([])
                controller.shm.write.assert_called_with({"corr_on": 0})
                self.assertEqual(controller._params["corr_on"], 1)
                self.assertIs(controller._state["correction"], info)
                controller.shm.sample_rate = 48000
                Backend._push_correction(controller)
                self.assertEqual(controller.shm.write_corr.call_args.args[0][0]["b0"], 1)
                controller.shm.write.assert_called_with({"corr_on": 1})


class EffectResetTests(unittest.TestCase):
    def controller(self, profile="Movie", device="headphones"):
        ref = dict(presets.DEFAULTS)
        ref.update(presets.profile_params(profile, device))
        params = dict(ref)
        c = SimpleNamespace(_state={"profile": profile, "device": device, "modified": False}, _params=params,
                            profile=profile, deviceMode=device, _NOT_PROFILE_KEYS=Backend._NOT_PROFILE_KEYS,
                            stateChanged=SimpleNamespace(emit=Mock()), applied=[])
        c._apply = lambda values: (c.applied.append(dict(values)), params.update(values))
        c._profile_reference = MethodType(Backend._profile_reference, c)
        c._eq_mode = MethodType(Backend._eq_mode, c)
        return c, ref

    def test_reset_restores_only_that_effect_to_the_profile(self):
        c, ref = self.controller()
        c._params.update(bass_type=3, bass_amt=0.05, bass_punch=1.0, clar_amt=0.9)
        c._state["modified"] = True
        Backend.resetEffect(c, ["bass_on", "bass_type", "bass_amt", "bass_punch", "bass_freq"])
        for k in ("bass_type", "bass_amt", "bass_punch", "bass_freq"):
            self.assertEqual(c._params[k], ref[k])
        self.assertEqual(c._params["clar_amt"], 0.9)          # other effects untouched
        self.assertTrue(c._state["modified"])                  # clarity is still customised

    def test_resetting_the_last_change_clears_modified(self):
        c, ref = self.controller("Gaming", "laptop")
        c._params["stage_width"] = 0.4
        c._state["modified"] = True
        Backend.resetEffect(c, ["stage_on", "stage_width", "stage_depth"])
        self.assertEqual(c._params["stage_width"], ref["stage_width"])
        self.assertFalse(c._state["modified"])
        c.stateChanged.emit.assert_called()

    def test_correction_and_unknown_keys_are_never_reset_from_the_profile(self):
        c, _ = self.controller()
        c._params.update(corr_on=1, corr_preamp=-6.5)
        Backend.resetEffect(c, ["corr_on", "corr_preamp", "not_a_param", "sysvol_db"])
        self.assertEqual(c.applied, [])
        self.assertEqual(c._params["corr_preamp"], -6.5)


class DetailedEqTests(unittest.TestCase):
    def controller(self, mode=0, **gains):
        params = dict(presets.DEFAULTS, eq_mode=mode, **gains)
        c = SimpleNamespace(_params=params, _state={"profile": "Dynamic", "device": "headphones"},
                            profile="Dynamic", deviceMode="headphones", stateChanged=SimpleNamespace(emit=Mock()))
        c._apply = params.update
        for name in ("_eq_mode", "_eq_bands", "_set_eq_curve", "_eq_curve"):
            setattr(c, name, MethodType(getattr(Backend, name), c))
        return c

    def bands(self, c):
        return [c._params[f"eq{i}"] for i in range(len(presets.EQ_MODES[Backend._eq_mode(c)]["freqs"]))]

    def test_switching_modes_preserves_the_curve(self):
        c = self.controller(0, eq7=6.0)                 # +6 dB at 4 kHz on the 10-band EQ
        original = eqcurve.response(0, self.bands(c))
        Backend.setEqMode(c, 2)
        self.assertEqual(c._params["eq_mode"], 2)
        fitted = eqcurve.response(2, self.bands(c))
        self.assertLess(max(abs(fitted - original)), 0.5)
        f31 = presets.EQ_MODES[2]["freqs"]
        self.assertGreater(c._params[f"eq{f31.index(4000)}"], 2)
        self.assertGreater(c._params[f"eq{f31.index(3150)}"], 1)
        self.assertLess(abs(c._params[f"eq{f31.index(1000)}"]), 0.15)
        Backend.setEqMode(c, 0)                         # and back: 4 kHz is still +6, extra bands cleared
        self.assertAlmostEqual(c._params["eq7"], 6.0, places=2)
        self.assertTrue(all(c._params[f"eq{i}"] == 0 for i in range(10, 31)))

    def test_switching_away_and_back_keeps_a_narrow_band(self):
        c = self.controller(1, eq3=-6.0)                # 100 Hz on the 15-band layout
        original = eqcurve.response(1, self.bands(c))
        Backend.setEqMode(c, 0)
        coarse = eqcurve.response(0, self.bands(c))
        self.assertLess(max(abs(coarse - original)), 2.5)
        Backend.setEqMode(c, 1)                         # returning must not erode the dip
        self.assertAlmostEqual(c._params["eq3"], -6.0, places=1)
        self.assertLess(max(abs(eqcurve.response(1, self.bands(c)) - original)), 0.1)
        self.assertTrue(all(abs(c._params[f"eq{i}"]) < 0.1 for i in range(15) if i != 3))

    def test_presets_and_profiles_follow_the_mode_without_changing_it(self):
        c = self.controller(2)
        Backend.applyEq(c, "Bass Boost")
        self.assertEqual(c._params["eq_mode"], 2)
        self.assertEqual(c._params["eq0"], 6)                  # 20 Hz holds the lowest preset point
        self.assertEqual(c._params["eq30"], 0)                 # 20 kHz is flat in Bass Boost
        values = presets.profile_params("Movie", "headphones", 2)
        self.assertNotIn("eq_mode", values)                    # profiles never switch the layout
        self.assertEqual(len([k for k in values if k.startswith("eq") and k[2:].isdigit()]), 31)

    def test_invalid_mode_is_ignored(self):
        c = self.controller(1)
        Backend.setEqMode(c, 7)
        self.assertEqual(c._params["eq_mode"], 1)
        c._params["eq_mode"] = float("nan")
        self.assertEqual(Backend._eq_mode(c), 0)


class JackSwitchTests(unittest.TestCase):
    """3.5 mm plugs switch the port inside one output: each jack keeps its own sound."""
    SINK = "alsa_output.pci-0000_00_1f.3.analog-stereo"
    LINE = {"name": "analog-output-lineout", "description": "Line Out", "headphones": False}
    PHONES = {"name": "analog-output-headphones", "description": "Headphones", "headphones": True}

    def controller(self, port, memory=None, **state):
        c = SimpleNamespace(
            _state={"per_device": True, "last_target": self.SINK, "device": "speakers", "profile": "Music",
                    "device_memory": dict(memory or {}), **state},
            _closing=False, _running=True, _busy=False, _auto_base=None, pipe=SimpleNamespace(target=self.SINK),
            _sinks=[{"name": self.SINK, "description": "Built-in Audio", "kind": "speakers"}],
            sound="speaker-tuned", toasts=[], profiles_applied=[], _touch=Mock())
        c.toast = SimpleNamespace(emit=c.toasts.append)
        c._snapshot = lambda: {"sound": c.sound, "device": c._state["device"]}
        def restore(snap):
            c.sound = snap["sound"]
            c._state["device"] = snap["device"]
        c._restore = restore
        def apply_profile(name):
            c.profiles_applied.append((name, c._state["device"]))
            c.sound = f"{name}-{c._state['device']}"
        c.applyProfile = apply_profile
        c.profile = "Music"
        for m in ("_check_port", "_device_kind", "_device_switched"):
            setattr(c, m, MethodType(getattr(Backend, m), c))
        self.port = port
        return c

    def plug(self, c, port):
        self.port = port
        with patch("resona.backend.pipeline.sink_port", lambda name: self.port if name == self.SINK else None), \
                patch("resona.backend.is_laptop", return_value=False):
            c.deviceMode = c._state["device"]
            Backend._check_port(c)

    def test_plug_unplug_replug(self):
        line_key = f"{self.SINK}#analog-output-lineout"
        phones_key = f"{self.SINK}#analog-output-headphones"
        c = self.controller(self.LINE, last_device=line_key)

        self.plug(c, self.PHONES)                                    # plug headphones in
        self.assertEqual(c._state["last_device"], phones_key)
        self.assertEqual(c._state["device"], "headphones")
        self.assertEqual(c.profiles_applied, [("Music", "headphones")])
        self.assertEqual(c._state["device_memory"][line_key]["sound"], "speaker-tuned")
        self.assertIn("Headphones plugged in", c.toasts)

        c.sound = "headphone-tuned"                                  # the user tunes for headphones
        self.plug(c, self.LINE)                                      # unplug: speakers come back
        self.assertEqual(c.sound, "speaker-tuned")
        self.assertEqual(c._state["device"], "speakers")
        self.assertIn("Restored your sound for Line Out", c.toasts)

        self.plug(c, self.PHONES)                                    # plug again: headphone tuning returns
        self.assertEqual(c.sound, "headphone-tuned")
        self.assertEqual(c._state["device"], "headphones")

    def test_memory_from_before_jacks_were_told_apart(self):
        legacy = {self.SINK: {"sound": "old-speaker", "device": "speakers"}}
        c = self.controller(self.LINE, memory=legacy)
        with patch("resona.backend.pipeline.sink_port", return_value=self.LINE):
            c.deviceMode = "speakers"
            Backend._device_switched(c, None, f"{self.SINK}#analog-output-lineout")
        self.assertEqual(c.sound, "old-speaker")                     # speaker jack inherits it
        self.assertNotIn(self.SINK, c._state["device_memory"])
        c2 = self.controller(self.PHONES, memory=legacy)
        with patch("resona.backend.pipeline.sink_port", return_value=self.PHONES), \
                patch("resona.backend.is_laptop", return_value=False):
            c2.deviceMode = "speakers"
            Backend._device_switched(c2, None, f"{self.SINK}#analog-output-headphones", jack=self.PHONES)
        self.assertEqual(c2._state["device"], "headphones")          # headphones never get speaker sound
        self.assertIn(self.SINK, c2._state["device_memory"])

    def test_nothing_happens_without_a_real_jack_change(self):
        line_key = f"{self.SINK}#analog-output-lineout"
        c = self.controller(self.LINE, last_device=line_key)
        self.plug(c, self.LINE)                                      # volume change, same jack
        self.assertEqual((c.toasts, c.profiles_applied), ([], []))
        c._busy = True
        self.plug(c, self.PHONES)                                    # engine restarting: leave it
        self.assertEqual(c._state["last_device"], line_key)
        c._busy, c._running = False, False
        self.plug(c, self.PHONES)
        self.assertEqual(c._state["last_device"], line_key)

    def test_per_device_off_only_tracks_the_jack(self):
        line_key = f"{self.SINK}#analog-output-lineout"
        c = self.controller(self.LINE, last_device=line_key, per_device=False)
        self.plug(c, self.PHONES)
        self.assertEqual(c._state["last_device"], f"{self.SINK}#analog-output-headphones")
        self.assertEqual(c.profiles_applied, [])
        self.assertEqual(c._state["device"], "speakers")


class AppearanceTests(unittest.TestCase):
    def test_reduced_motion_is_saved_and_notified(self):
        controller = SimpleNamespace(_state={}, stateChanged=SimpleNamespace(emit=Mock()), _touch=Mock())
        Backend.setReducedMotion(controller, True)
        self.assertTrue(controller._state["reduced_motion"])
        controller.stateChanged.emit.assert_called_once_with()
        controller._touch.assert_called_once_with()


class ShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict("os.environ", {"RESONA_SCREENSHOT": "unused"}))
        self.stack.enter_context(patch("resona.backend.SharedState"))
        self.pipe = Mock(target=None, wait_ready=Mock(return_value=False), last_log=Mock(return_value="stopped"))
        self.stack.enter_context(patch("resona.backend.pipeline.Pipeline", return_value=self.pipe))
        self.run = self.stack.enter_context(patch("resona.backend.pipeline._run", return_value="[]"))
        self.stack.enter_context(patch("resona.backend.QProcess"))
        self.stack.enter_context(patch.object(Backend, "_load", return_value={}))
        for name in ("_recompute_curve", "_push_correction", "_refresh_sinks", "refreshHardware", "_save"):
            self.stack.enter_context(patch.object(Backend, name))
        self.backend = Backend()
        # one output device: with none at all the engine (correctly) waits instead of starting
        self.backend._sinks = [{"name": "test_out", "description": "Test output", "kind": "speakers"}]
        self.addCleanup(self.backend.shutdown)

    def pump(self, milliseconds=30):
        loop = QEventLoop()
        QTimer.singleShot(milliseconds, loop.quit)
        loop.exec()

    def test_shutdown_cancels_initial_start_and_delayed_app_scan(self):
        self.backend.shutdown()
        self.pump(1600)
        self.pipe.spawn.assert_not_called()
        self.run.assert_not_called()

    def test_late_start_results_do_not_revive_closed_backend(self):
        self.backend._busy = True
        self.backend._start_output_request = 0
        self.backend.shutdown()
        changed, toast = Mock(), Mock()
        self.backend.stateChanged.connect(changed)
        self.backend.toast.connect(toast)
        self.backend._device_switched = Mock()
        for success in (True, False):
            self.backend._startDone.emit(success, "late-device")
        self.assertFalse(self.backend.running)
        self.assertFalse(self.backend.busy)
        self.backend._device_switched.assert_not_called()
        changed.assert_not_called()
        toast.assert_not_called()
        self.assertFalse(self.backend._save_timer.isActive())
        self.assertFalse(self.backend._app_timer.isActive())

    def test_shutdown_is_idempotent(self):
        self.backend.shutdown()
        self.backend.shutdown()
        self.pipe.stop.assert_called_once_with(restore_default=True)
        self.backend.shm.close.assert_called_once_with()

    def test_no_output_device_waits_instead_of_starting_without_a_target(self):
        self.backend._busy = False
        self.backend._sinks = []
        self.pipe.spawn.reset_mock()
        self.backend.startEngine()
        self.pipe.spawn.assert_not_called()
        self.assertTrue(self.backend._waiting_output)
        self.assertEqual(self.backend.status, "Waiting for an output device")
        self.assertTrue(self.backend._wait_timer.isActive())
        self.backend._running = True
        self.backend._check_engine()                       # waiting is not a crash
        self.assertEqual(self.backend._restarts, 0)
        self.backend._sinks = [{"name": "test_out", "description": "Test output", "kind": "speakers"}]
        self.backend._retry_waiting()                      # the device came back
        self.pipe.spawn.assert_called_once()
        self.assertEqual(self.pipe.spawn.call_args.args[0], "test_out")
        self.assertFalse(self.backend._waiting_output)
        self.assertFalse(self.backend._wait_timer.isActive())

    def test_failed_start_retries_a_few_times_then_stops(self):
        self.backend._busy = False
        self.pipe.spawn.reset_mock()
        for attempt in range(1, 5):
            self.backend._on_started(False, "output vanished")
            self.assertEqual(self.backend._start_failures, attempt)
            self.assertEqual(self.backend._wait_timer.isActive(), attempt <= 3, attempt)
            self.backend._wait_timer.stop()
        self.backend._start_output_request = self.backend._output_request
        self.backend._on_started(True, "test_out")             # a success resets the budget
        self.assertEqual(self.backend._start_failures, 0)

    def test_inflight_readiness_cannot_revive_backend_after_shutdown(self):
        entered, release, delivered = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def wait_ready(**kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("readiness worker was not released")
            return True

        self.pipe.wait_ready.side_effect = wait_ready
        self.backend._startDone.connect(lambda success, target: delivered.set())
        self.backend.startEngine()
        self.assertTrue(entered.wait(5))
        self.backend.shutdown()
        release.set()
        for _ in range(100):
            self.pump(10)
            if delivered.is_set():
                break
        self.assertTrue(delivered.is_set())
        self.assertFalse(self.backend.running)
        self.assertFalse(self.backend.busy)
        self.pipe.spawn.assert_called_once()
        self.pipe.stop.assert_called_once_with(restore_default=True)
        self.assertFalse(self.backend._app_timer.isActive())

    def test_open_backend_delivers_worker_result_on_gui_thread(self):
        # Do not let the unrelated initial startup run while testing dispatch.
        self.backend._busy = True
        results, threads = [], []

        def done(result):
            results.append(result)
            threads.append(QThread.currentThread())

        self.backend._async(lambda: "result", done)
        for _ in range(100):
            self.pump(10)
            if results:
                break
        self.assertEqual(results, ["result"])
        self.assertEqual(threads, [self.app.thread()])

    def test_late_pactl_event_does_not_rearm_timers(self):
        self.backend.shutdown()
        self.backend._sub.readAllStandardOutput.return_value = b"Event 'new' on sink #1\n"
        self.backend._on_pactl_event()
        self.backend._sub.readAllStandardOutput.assert_not_called()
        for timer in (self.backend._evt_timer, self.backend._hw_timer, self.backend._vol_timer):
            self.assertFalse(timer.isActive())

    def test_worker_result_after_shutdown_is_not_delivered(self):
        entered, release, emitted = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        done = Mock()

        def work():
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test worker was not released")
            return "late-result"

        self.backend._call.connect(lambda callback, result: emitted.set())
        self.backend._async(work, done)
        self.assertTrue(entered.wait(5))
        self.backend.shutdown()
        release.set()
        for _ in range(100):
            self.pump(10)
            if emitted.is_set():
                break
        self.assertTrue(emitted.is_set())
        done.assert_not_called()

    def test_closed_backend_does_not_schedule_new_workers(self):
        self.backend.shutdown()
        with patch("resona.backend.threading.Thread") as worker:
            self.backend._async(Mock(), Mock())
        worker.assert_not_called()

    def test_worker_scheduling_errors_are_delivered_to_the_callback(self):
        for phase in ("create", "start"):
            with self.subTest(phase=phase), patch("resona.backend.threading.Thread") as worker:
                error = RuntimeError("cannot start worker")
                if phase == "create":
                    worker.side_effect = error
                else:
                    worker.return_value.start.side_effect = error
                work, done = Mock(), Mock()
                self.backend._async(work, done)
                work.assert_not_called()
                done.assert_called_once_with(error)

    def test_worker_scheduling_failure_does_not_leave_updates_checking(self):
        with patch("resona.backend.threading.Thread", side_effect=RuntimeError("cannot start worker")):
            self.backend.checkUpdates()
        self.assertEqual(self.backend.updateInfo["state"], "error")
        self.assertIn("cannot start worker", self.backend.updateInfo["message"])
        self.assertNotIn("update_last", self.backend._state)

    def test_worker_scheduling_failure_does_not_leave_auto_eq_searching(self):
        with patch("resona.backend.threading.Thread", side_effect=RuntimeError("cannot start worker")):
            self.backend.searchAutoEq("test")
        self.assertFalse(self.backend.searching)
        self.assertIsNone(self.backend._aeq_index)


class AppProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.save_backend = Backend._save
        ShutdownTests.setUp(self)
        self.backend._anim.stop()
        self.backend._capture_bypass = Mock()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.stack.enter_context(patch.object(persistence, "STATE_FILE", self.root / "state.json"))
        self.stack.enter_context(patch.object(persistence, "PRESET_DIR", self.root / "presets"))
        self.backend._state.update(profile="Dynamic", device="headphones", eq_preset="Flat",
                                   modified=True, app_rules={"player": "Music"}, update_freq="monthly")
        self.backend._params.update(bass_amt=0.31, preamp=-3, output=-1, corr_on=0, corr_preamp=0)
        self.base = self.backend._snapshot()

    def scan(self, active):
        inputs = [{"properties": {"application.process.binary": "player", "application.name": "Player"},
                   "corked": False}] if active else []
        with patch("resona.backend.pipeline._run", return_value=json.dumps(inputs)):
            self.backend._scan_apps()

    def change_global_controls(self):
        for name, value in (("preamp", -8), ("output", -2), ("corr_on", 1), ("corr_preamp", -4), ("enable", 0)):
            self.backend.setParam(name, value)

    def test_automatic_profile_reports_its_actual_eq_preset(self):
        self.scan(True)
        self.assertEqual(self.backend.profile, "Music")
        self.assertEqual(self.backend.eqPreset, "Warm")

    def test_save_uses_base_metadata_without_changing_live_state(self):
        self.scan(True)
        before = dict(self.backend._state)
        self.save_backend(self.backend)
        saved = persistence.load_state()
        for key in ("profile", "device", "modified", "eq_preset"):
            self.assertEqual(saved[key], self.base[key])
        self.assertEqual(saved["params"]["bass_amt"], 0.31)
        self.assertEqual(saved["update_freq"], "monthly")
        self.assertEqual(self.backend._state, before)
        self.assertEqual(self.backend.profile, "Music")

    def test_save_keeps_current_global_controls_during_app_override(self):
        self.scan(True)
        self.change_global_controls()
        self.save_backend(self.backend)
        saved = persistence.load_state()
        for name in ("preamp", "output", "corr_on", "corr_preamp", "enable"):
            self.assertEqual(saved["params"][name], self.backend.params[name])
        self.assertEqual(saved["params"]["bass_amt"], 0.31)

    def test_app_exit_restores_effects_but_keeps_global_controls(self):
        self.scan(True)
        self.change_global_controls()
        self.scan(False)
        self.assertEqual(self.backend.profile, "Dynamic")
        self.assertEqual(self.backend.params["bass_amt"], 0.31)
        self.assertEqual([self.backend.params[name] for name in ("preamp", "output", "corr_on", "corr_preamp", "enable")],
                         [-8, -2, 1, -4, 0])

    def test_disabling_app_auto_keeps_current_gain(self):
        self.scan(True)
        self.backend.setParam("preamp", -8)
        with patch("resona.backend.pipeline._run", return_value="[]"):
            self.backend.setAppAuto(False)
        self.assertEqual(self.backend.params["preamp"], -8)
        self.assertEqual(self.backend.profile, "Dynamic")

    def test_loaded_preset_is_not_undone_when_the_app_exits(self):
        self.scan(True)
        self.backend._load_preset_data({"profile": "Gaming", "params": {"bass_amt": 0.8}}, "Chosen")
        self.scan(False)
        self.save_backend(self.backend)
        self.assertEqual(self.backend.profile, "Gaming")
        self.assertEqual(persistence.load_state()["params"]["bass_amt"], 0.8)
        self.assertIsNone(self.backend._auto_base)
        self.assertEqual(self.backend.autoApp, "")

    def test_imported_preset_replaces_the_old_app_base(self):
        self.scan(True)
        source = self.root / "Imported.json"
        source.write_text(json.dumps({"profile": "Gaming", "params": {"bass_amt": 0.8}}))
        self.backend.importPreset(str(source))
        self.scan(False)
        self.assertEqual(self.backend.profile, "Gaming")
        self.assertEqual(self.backend.params["bass_amt"], 0.8)
        self.assertIsNone(self.backend._auto_base)

    def test_invalid_preset_does_not_cancel_the_app_override(self):
        self.scan(True)
        base = self.backend._auto_base
        with self.assertRaises(ValueError):
            self.backend._load_preset_data({"params": {"bass_amt": 99}}, "Invalid")
        self.assertIs(self.backend._auto_base, base)
        self.assertEqual(self.backend.profile, "Music")
        self.assertEqual(self.backend.autoApp, "player")

    def stream(self, corked, binary="player"):
        return {"properties": {"application.process.binary": binary, "application.name": "Client"},
                "corked": corked}

    def scan_streams(self, streams):
        with patch("resona.backend.pipeline._run", return_value=json.dumps(streams)):
            self.backend._scan_apps()

    def test_any_playing_stream_keeps_the_app_active_in_either_order(self):
        for flags in ((True, False), (False, True)):
            with self.subTest(flags=flags):
                self.scan_streams([self.stream(flag) for flag in flags])
                self.assertEqual(len(self.backend.apps), 1)
                self.assertFalse(self.backend.apps[0]["corked"])
                self.assertEqual(self.backend.autoApp, "player")
                self.assertEqual(self.backend.profile, "Music")

    def test_all_idle_streams_leave_the_base_profile_active(self):
        self.scan_streams([self.stream(True), self.stream(True)])
        self.assertEqual(len(self.backend.apps), 1)
        self.assertTrue(self.backend.apps[0]["corked"])
        self.assertEqual(self.backend.profile, "Dynamic")
        self.assertIsNone(self.backend._auto_base)

    def test_activity_is_merged_without_enabling_disabled_auto_profiles(self):
        self.backend._state["app_auto"] = False
        self.scan_streams([self.stream(True), self.stream(False)])
        self.assertFalse(self.backend.apps[0]["corked"])
        self.assertEqual(self.backend.profile, "Dynamic")
        self.assertIsNone(self.backend._auto_base)

    def test_group_activity_changes_notify_and_restore_the_base(self):
        changed = Mock()
        self.backend.appsChanged.connect(changed)
        self.scan_streams([self.stream(True), self.stream(True)])
        self.scan_streams([self.stream(True), self.stream(False)])
        self.assertEqual(self.backend.profile, "Music")
        self.scan_streams([self.stream(True), self.stream(True)])
        self.assertEqual(self.backend.profile, "Dynamic")
        self.assertEqual(changed.call_count, 3)

    def test_distinct_binaries_with_the_same_name_are_not_merged(self):
        self.backend._state["app_rules"]["game"] = "Gaming"
        self.scan_streams([self.stream(False), self.stream(False, binary="game")])
        self.assertEqual([app["binary"] for app in self.backend.apps], ["player", "game"])
        self.assertEqual(self.backend.profile, "Gaming")

    def test_missing_corked_flag_counts_as_playing(self):
        playing = self.stream(False)
        playing.pop("corked")
        self.scan_streams([self.stream(True), playing])
        self.assertFalse(self.backend.apps[0]["corked"])
        self.assertEqual(self.backend.profile, "Music")

    def test_failed_or_invalid_queries_do_not_discard_last_known_activity(self):
        for response in ("", "invalid", "null", "{}", '["invalid"]', '[{"properties": null}]'):
            with self.subTest(response=response):
                self.scan_streams([self.stream(False)])
                base = self.backend._auto_base
                apps = list(self.backend.apps)
                with patch("resona.backend.pipeline._run", return_value=response):
                    self.backend._scan_apps()
                self.assertEqual(self.backend.profile, "Music")
                self.assertEqual(self.backend.apps, apps)
                self.assertIs(self.backend._auto_base, base)

    def test_valid_empty_query_still_restores_the_base(self):
        self.scan_streams([self.stream(False)])
        self.scan_streams([])
        self.assertEqual(self.backend.profile, "Dynamic")
        self.assertEqual(self.backend.apps, [])
        self.assertEqual(self.backend.autoApp, "")


class HardwareSettingTests(unittest.TestCase):
    def controller(self):
        return SimpleNamespace(
            _hw=[], output="physical", toast=SimpleNamespace(emit=Mock()),
            hardwareChanged=SimpleNamespace(emit=Mock()), _hw_timer=SimpleNamespace(start=Mock()),
        )

    def test_hires_failure_is_reported_without_a_success_message(self):
        for error in (PermissionError("disk denied"), RuntimeError("PipeWire rejected settings")):
            with self.subTest(error=error):
                controller = self.controller()
                with patch("resona.backend.hardware.set_hires", side_effect=error):
                    Backend.setHiRes(controller, True)
                controller.toast.emit.assert_called_once()
                self.assertIn("failed", controller.toast.emit.call_args.args[0])
                self.assertNotIn("Hi-Res on:", controller.toast.emit.call_args.args[0])
                controller.hardwareChanged.emit.assert_called_once_with()

    def test_resampler_failure_is_reported_without_a_success_message(self):
        controller = self.controller()
        with patch("resona.backend.hardware.set_hq_resampler", side_effect=PermissionError("disk denied")):
            Backend.setHqResampler(controller, True)
        controller.toast.emit.assert_called_once()
        self.assertIn("failed", controller.toast.emit.call_args.args[0])
        self.assertNotIn("Studio-grade", controller.toast.emit.call_args.args[0])
        controller.hardwareChanged.emit.assert_called_once_with()

    def test_successful_hires_change_keeps_existing_message(self):
        controller = self.controller()
        with patch("resona.backend.hardware.set_hires", return_value=[44100, 48000]) as apply:
            Backend.setHiRes(controller, True)
        apply.assert_called_once_with(True, 192000)
        controller.toast.emit.assert_called_once_with("Hi-Res on: native 44.1, 48 kHz, no resampling")
        controller._hw_timer.start.assert_called_once_with()

    def test_successful_resampler_change_keeps_existing_message(self):
        controller = self.controller()
        with patch("resona.backend.hardware.set_hq_resampler"):
            Backend.setHqResampler(controller, True)
        controller.toast.emit.assert_called_once_with("Studio-grade resampling applies after an audio restart")
        controller.hardwareChanged.emit.assert_called_once_with()


class AutoEqRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        ShutdownTests.setUp(self)
        self.pending = []
        self.stack.enter_context(patch.object(self.backend, "_async", side_effect=lambda work, done: self.pending.append(done)))
        self.entries = [dict(name=name, source="Test", path=name) for name in ("First", "Second")]
        self.backend._results = list(self.entries)
        self.toast = Mock()
        self.backend.toast.connect(self.toast)

    def text(self, gain=2):
        return f"Preamp: -3 dB\nFilter: ON PK Fc 1000 Hz Gain {gain} dB Q 1\n"

    def test_index_load_uses_the_latest_query(self):
        self.backend.searchAutoEq("First")
        self.backend.searchAutoEq("Second")
        self.assertEqual(len(self.pending), 1)
        self.pending[0](self.entries)
        self.assertEqual(self.backend.autoEqResults, self.entries[1:])
        self.assertFalse(self.backend.searching)

    def test_clearing_query_during_index_load_keeps_results_empty(self):
        self.backend.searchAutoEq("First")
        self.backend.searchAutoEq("")
        self.pending[0](self.entries)
        self.assertEqual(self.backend.autoEqResults, [])

    def test_newer_download_wins_when_responses_arrive_out_of_order(self):
        self.backend.applyAutoEq(0)
        self.backend.applyAutoEq(1)
        self.pending[1](self.text())
        notices = self.toast.call_count
        self.pending[0](self.text(4))
        self.assertEqual(self.backend._state["correction"]["name"], "Second")
        self.assertEqual(self.toast.call_count, notices)

    def test_reselecting_same_entry_still_ignores_older_response(self):
        self.backend.applyAutoEq(0)
        self.backend.applyAutoEq(0)
        self.pending[1](self.text())
        self.pending[0](self.text(4))
        self.assertEqual(self.backend._state["correction"]["filters"][0]["gain"], 2)

    def test_old_download_error_does_not_replace_latest_feedback(self):
        self.backend.applyAutoEq(0)
        self.backend.applyAutoEq(1)
        self.pending[1](self.text())
        notices = self.toast.call_count
        self.pending[0](OSError("old download failed"))
        self.assertEqual(self.toast.call_count, notices)
        self.assertEqual(self.backend._state["correction"]["name"], "Second")

    def test_clear_cancels_pending_download(self):
        self.backend.applyAutoEq(0)
        self.backend.clearCorrection()
        self.pending[0](self.text())
        self.assertNotIn("correction", self.backend._state)
        self.assertEqual(self.backend.params["corr_on"], 0)

    def test_import_cancels_pending_download(self):
        self.backend.applyAutoEq(0)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "Imported.txt"
            source.write_text(self.text(6))
            self.backend.importCorrection(str(source))
        self.pending[0](self.text())
        self.assertEqual(self.backend._state["correction"]["name"], "Imported")
        self.assertEqual(self.backend._state["correction"]["filters"][0]["gain"], 6)

    def test_preset_cancels_pending_download_and_keeps_disabled_correction(self):
        self.backend.applyAutoEq(0)
        self.backend._load_preset_data({"params": {"corr_on": 0}, "correction": {
            "name": "Preset", "filters": [{"type": "PK", "freq": 1000, "gain": 4}]}}, "Preset")
        self.pending[0](self.text())
        self.assertEqual(self.backend._state["correction"]["name"], "Preset")
        self.assertEqual(self.backend.params["corr_on"], 0)

    def test_off_toggle_cancels_pending_download(self):
        self.backend._params["corr_on"] = 1
        self.backend.applyAutoEq(0)
        self.backend.setParam("corr_on", 0)
        self.pending[0](self.text())
        self.assertEqual(self.backend.params["corr_on"], 0)
        self.assertNotIn("correction", self.backend._state)

    def test_invalid_selection_does_not_cancel_pending_download(self):
        self.backend.applyAutoEq(0)
        self.backend.applyAutoEq(-1)
        self.assertEqual(len(self.pending), 1)
        self.pending[0](self.text())
        self.assertEqual(self.backend._state["correction"]["name"], "First")

    def test_failed_import_does_not_cancel_pending_download(self):
        self.backend.applyAutoEq(0)
        with tempfile.TemporaryDirectory() as directory:
            self.backend.importCorrection(str(Path(directory) / "missing.txt"))
        self.pending[0](self.text())
        self.assertEqual(self.backend._state["correction"]["name"], "First")


class CaptureFailureTests(unittest.TestCase):
    def setUp(self):
        self.controller = SimpleNamespace(
            _running=True, _busy=False, _state={"capture_all": True}, _captured=set(),
            pipe=SimpleNamespace(target="physical", out_name="resona_output", sink_name="resona_sink"),
            toast=SimpleNamespace(emit=Mock()),
        )
        self.inputs = [dict(index=index, sink=1, properties={"application.name": name})
                       for index, name in ((10, "First"), (11, "Second"))]
        patcher = patch("resona.backend.pipeline._run", return_value=json.dumps([dict(name="physical", index=1)]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_move_errors_do_not_block_other_streams_or_later_retries(self):
        for error in (OSError("pactl unavailable"), subprocess.TimeoutExpired("pactl", 3)):
            with self.subTest(error=error):
                self.controller._captured.clear()
                self.controller.toast.emit.reset_mock()
                with patch("resona.backend.subprocess.run", side_effect=[error, subprocess.CompletedProcess([], 0)]) as move:
                    Backend._capture_bypass(self.controller, self.inputs)
                self.assertEqual(move.call_count, 2)
                self.assertEqual(self.controller._captured, {"Second"})
                self.controller.toast.emit.assert_called_once_with(
                    "Second was bypassing Resona. Routed it through, volume keys work now")
                with patch("resona.backend.subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
                    Backend._capture_bypass(self.controller, self.inputs[:1])
                self.assertEqual(self.controller._captured, {"First", "Second"})

    def test_rejected_move_does_not_claim_success(self):
        with patch("resona.backend.subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
            Backend._capture_bypass(self.controller, self.inputs)
        self.assertEqual(self.controller._captured, set())
        self.controller.toast.emit.assert_not_called()

    def test_engine_and_opted_out_streams_are_not_moved(self):
        inputs = [dict(index=index, sink=1, properties=properties) for index, properties in (
            (10, {"node.name": "resona_output"}), (11, {"node.dont-move": "true"}))]
        with patch("resona.backend.subprocess.run") as move:
            Backend._capture_bypass(self.controller, inputs)
        move.assert_not_called()


class WatchdogTests(unittest.TestCase):
    def controller(self, running=True, ready_since=100.0, restarts=5):
        return SimpleNamespace(
            _closing=False, _busy=False, _waiting_output=False, _running=True, _ready_since=ready_since,
            _restarts=restarts, pipe=SimpleNamespace(running=running), startEngine=Mock(),
            toast=SimpleNamespace(emit=Mock()), stateChanged=SimpleNamespace(emit=Mock()),
        )

    def test_stable_engine_gets_a_fresh_retry_budget(self):
        controller = self.controller()
        with patch("resona.backend.time.monotonic", return_value=130.0):
            Backend._check_engine(controller)
        self.assertEqual(controller._restarts, 0)
        controller.pipe.running = False
        Backend._check_engine(controller)
        controller.startEngine.assert_called_once_with()
        self.assertEqual(controller._restarts, 1)

    def test_short_healthy_run_keeps_the_retry_count(self):
        controller = self.controller()
        with patch("resona.backend.time.monotonic", return_value=129.9):
            Backend._check_engine(controller)
        self.assertEqual(controller._restarts, 5)
        controller.startEngine.assert_not_called()

    def test_dead_engine_does_not_reset_budget_from_elapsed_time(self):
        controller = self.controller(running=False)
        with patch("resona.backend.time.monotonic", return_value=1000.0):
            Backend._check_engine(controller)
        self.assertEqual(controller._restarts, 5)
        controller.startEngine.assert_not_called()
        self.assertEqual(controller._status, "Engine keeps crashing, see logs")

    def test_repeated_crashes_still_stop_after_five_retries(self):
        controller = self.controller(running=False, restarts=0)
        with patch("resona.backend.time.monotonic", return_value=101.0):
            for _ in range(6):
                controller._running = True
                Backend._check_engine(controller)
        self.assertEqual(controller.startEngine.call_count, 5)
        self.assertEqual(controller._restarts, 5)
        self.assertFalse(controller._running)

    def test_unready_engine_does_not_reset_budget(self):
        controller = self.controller(ready_since=None)
        Backend._check_engine(controller)
        self.assertEqual(controller._restarts, 5)

    def test_closed_or_busy_backend_does_not_restart(self):
        for field in ("_closing", "_busy"):
            controller = self.controller(running=False, restarts=0)
            setattr(controller, field, True)
            Backend._check_engine(controller)
            controller.startEngine.assert_not_called()


class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        ShutdownTests.setUp(self)
        self.backend._anim.stop()
        self.stack.enter_context(patch.object(self.backend, "_pick_target", return_value="physical"))
        self.backend._device_switched = Mock()
        self.backend._state["output"] = "physical"
        self.pipe.target = "physical"

    pump = ShutdownTests.pump

    def settle(self):
        for _ in range(100):
            self.pump(10)
            if self.pipe.spawn.called and not self.backend.busy:
                break
        self.assertFalse(self.backend.busy, "startup did not leave the busy state")

    def test_readiness_failure_stops_child_and_keeps_output_choice(self):
        self.settle()
        self.assertFalse(self.backend.running)
        self.pipe.stop.assert_called_once_with(restore_default=True)
        self.assertEqual(self.backend._state["output"], "physical")
        self.assertNotIn("last_target", self.backend._state)
        self.assertEqual(self.backend.status, "Engine failed to start: stopped")

    def test_readiness_exception_reports_failure(self):
        self.pipe.wait_ready.side_effect = OSError("readiness failed")
        with patch("threading.excepthook") as unhandled:
            self.settle()
        unhandled.assert_not_called()
        self.assertFalse(self.backend.running)
        self.pipe.stop.assert_called_once_with(restore_default=True)
        self.assertEqual(self.backend.status, "Engine failed to start: readiness failed")

    def test_worker_launch_failure_stops_spawned_child(self):
        with patch("resona.backend.threading.Thread") as worker:
            worker.return_value.start.side_effect = RuntimeError("worker launch failed")
            self.settle()
        self.assertFalse(self.backend.running)
        self.pipe.stop.assert_called_once_with(restore_default=True)
        self.assertEqual(self.backend.status, "Engine failed to start: worker launch failed")

    def test_spawn_error_is_not_hidden_by_an_old_log(self):
        self.pipe.spawn.side_effect = OSError("launch failed")
        with patch("resona.backend.threading.Thread") as worker:
            self.settle()
        worker.assert_not_called()
        self.assertEqual(self.backend.status, "Engine failed to start: launch failed")

    def test_failed_output_can_be_selected_again_to_retry(self):
        self.settle()
        self.pipe.wait_ready.return_value = True
        self.backend.setOutput("physical")
        self.settle()
        self.assertEqual(self.pipe.spawn.call_count, 2)
        self.assertTrue(self.backend.running)
        self.assertEqual(self.backend._status, "Ready")
        self.assertEqual(self.backend._state["output"], "physical")


class OutputRequestTests(unittest.TestCase):
    def test_busy_start_keeps_the_inflight_generation(self):
        controller = SimpleNamespace(_closing=False, _busy=True, _output_request=2, _start_output_request=1,
                                     _ir_timer=SimpleNamespace(start=Mock()))
        Backend.startEngine(controller)
        self.assertEqual(controller._start_output_request, 1)
        controller._ir_timer.start.assert_called_once_with()

    def controller(self, requested, started):
        return SimpleNamespace(
            _closing=False,
            _state={"output": requested, "last_target": "previous"},
            _start_output_request=1, _output_request=1 if requested == started else 2,
            _device_switched=Mock(), _touch=Mock(), _sync_volume=Mock(),
            _app_timer=SimpleNamespace(start=Mock()), stateChanged=SimpleNamespace(emit=Mock()),
        )

    def test_completed_start_does_not_overwrite_a_newer_output_request(self):
        controller = self.controller("latest-choice", "starting-choice")
        Backend._on_started(controller, True, "starting-choice")
        self.assertEqual(controller._state["output"], "latest-choice")
        self.assertEqual(controller._state["last_target"], "starting-choice")
        controller._device_switched.assert_called_once_with("previous", "starting-choice")

    def test_normal_start_updates_output_to_selected_fallback(self):
        controller = self.controller("missing-device", "missing-device")
        Backend._on_started(controller, True, "fallback-device")
        self.assertEqual(controller._state["output"], "fallback-device")

    def test_returning_output_request_is_not_replaced_by_inflight_fallback(self):
        controller = self.controller("returning-device", "returning-device")
        controller._start_output_request = 1
        controller._output_request = 2
        Backend._on_started(controller, True, "temporary-fallback")
        self.assertEqual(controller._state["output"], "returning-device")

    def test_reselecting_inflight_target_cancels_another_pending_choice(self):
        controller = SimpleNamespace(_state={"output": "queued-choice"},
                                     _output_request=1, pipe=SimpleNamespace(target="starting-choice"), startEngine=Mock())
        Backend.setOutput(controller, "starting-choice")
        self.assertEqual(controller._state["output"], "starting-choice")
        self.assertEqual(controller._output_request, 2)
        controller.startEngine.assert_called_once_with()

    def test_reselecting_unchanged_output_does_not_restart(self):
        controller = SimpleNamespace(_state={"output": "same"}, _output_request=1,
                                     _running=True, _busy=False,
                                     pipe=SimpleNamespace(target="same"), startEngine=Mock())
        Backend.setOutput(controller, "same")
        controller.startEngine.assert_not_called()
        self.assertEqual(controller._output_request, 1)

    def test_reselecting_inflight_output_does_not_queue_another_start(self):
        controller = SimpleNamespace(_state={"output": "same"}, _output_request=1,
                                     _running=False, _busy=True,
                                     pipe=SimpleNamespace(target="same"), startEngine=Mock())
        Backend.setOutput(controller, "same")
        controller.startEngine.assert_not_called()
        self.assertEqual(controller._output_request, 1)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.state_file = self.root / "state.json"
        self.preset_dir = self.root / "presets"
        for name, value in (("STATE_FILE", self.state_file), ("PRESET_DIR", self.preset_dir)):
            patcher = patch.object(persistence, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.params = dict(presets.DEFAULTS, bass_amt=0.4, sysvol_db=-6, layout=2)
        self.controller = SimpleNamespace(
            _state={"profile": "Music"}, _params=self.params, _auto_base=None,
            profile="Music", deviceMode="headphones", modified=True, eqPreset="Flat",
            _apply=self.params.update, _set_correction=Mock(), clearCorrection=Mock(),
            stateChanged=SimpleNamespace(emit=Mock()), presetsChanged=SimpleNamespace(emit=Mock()),
            toast=SimpleNamespace(emit=Mock()),
        )
        for name in ("_snapshot", "_restore", "_preset_path", "_load_preset_data"):
            setattr(self.controller, name, MethodType(getattr(Backend, name), self.controller))

    def test_state_save_excludes_transient_controls_and_reloads(self):
        Backend._save(self.controller)
        saved = persistence.load_state()
        self.assertEqual(saved["profile"], "Music")
        self.assertEqual(saved["params"]["bass_amt"], 0.4)
        self.assertNotIn("sysvol_db", saved["params"])
        self.assertNotIn("layout", saved["params"])

    def test_state_save_uses_base_sound_during_temporary_app_profile(self):
        self.controller._auto_base = {"params": {"bass_amt": 0.2}}
        self.params["bass_amt"] = 0.9
        Backend._save(self.controller)
        expected = {k: v for k, v in self.params.items() if k not in ("sysvol_db", "layout")}
        expected["bass_amt"] = 0.2
        self.assertEqual(persistence.load_state()["params"], expected)
        self.assertEqual(self.params["bass_amt"], 0.9)

    def test_state_save_failure_logs_without_damaging_previous_state(self):
        Backend._save(self.controller)
        before = self.state_file.read_bytes()
        self.params["bass_amt"] = 0.9
        with patch.object(persistence.os, "replace", side_effect=PermissionError("denied")), \
                patch("resona.backend.print") as log:
            Backend._save(self.controller)
        self.assertEqual(self.state_file.read_bytes(), before)
        self.assertEqual(log.call_args.args[0], "resona: could not save state:")
        self.assertEqual(list(self.root.rglob("*.tmp")), [])
        self.controller._state["invalid"] = object()
        with patch("resona.backend.print") as log:
            Backend._save(self.controller)
        log.assert_called_once()
        self.assertEqual(self.state_file.read_bytes(), before)

    def test_preset_save_and_load_preserve_sound_and_correction(self):
        correction = {"filters": [{"type": "PK", "freq": 1000, "gain": 3, "q": 1}]}
        self.controller._state["correction"] = correction
        Backend.savePreset(self.controller, "Saved")
        saved = persistence.read_json(persistence.preset_path("Saved"))
        self.assertEqual(saved["resona_preset"], 1)
        self.assertEqual(saved["correction"], correction)
        self.controller.presetsChanged.emit.assert_called_once_with()
        self.controller.toast.emit.assert_called_with("Saved “Saved”")
        self.params["bass_amt"] = 0.1
        Backend.loadPreset(self.controller, "Saved")
        self.assertEqual(self.params["bass_amt"], 0.4)
        self.controller._set_correction.assert_called_once_with(correction)
        self.controller.toast.emit.assert_called_with("Loaded “Saved”")

    def test_failed_preset_save_reports_error_without_success_signal(self):
        destination = persistence.preset_path("Saved")
        persistence.write_json(destination, {"params": {"bass_amt": 0.2}})
        before = destination.read_bytes()
        with patch.object(persistence.os, "fsync", side_effect=OSError("disk full")):
            Backend.savePreset(self.controller, "Saved")
        self.assertEqual(destination.read_bytes(), before)
        self.controller.presetsChanged.emit.assert_not_called()
        self.controller.toast.emit.assert_called_once_with("Preset: disk full")
        self.assertEqual(list(self.root.rglob("*.tmp")), [])

    def test_blank_preset_name_is_a_no_op(self):
        Backend.savePreset(self.controller, "  ")
        self.assertFalse(self.preset_dir.exists())
        self.controller.presetsChanged.emit.assert_not_called()
        self.controller.toast.emit.assert_not_called()

    def test_failed_import_does_not_change_live_audio_or_existing_preset(self):
        source = self.root / "Imported.json"
        source.write_text(json.dumps({"params": {"bass_amt": 0.8}}))
        destination = persistence.preset_path(source.stem)
        persistence.write_json(destination, {"params": {"bass_amt": 0.2}})
        before = destination.read_bytes()
        previous_params = dict(self.params)
        previous_state = dict(self.controller._state)
        with patch.object(persistence.os, "replace", side_effect=PermissionError("denied")):
            Backend.importPreset(self.controller, str(source))
        self.assertEqual(self.params, previous_params)
        self.assertEqual(self.controller._state, previous_state)
        self.assertEqual(destination.read_bytes(), before)
        self.controller._set_correction.assert_not_called()
        self.controller.clearCorrection.assert_not_called()
        self.controller.presetsChanged.emit.assert_not_called()
        self.controller.toast.emit.assert_called_once_with("Import failed: denied")

    def test_successful_import_preserves_raw_file_and_applies_validated_sound(self):
        source = self.root / "Imported.json"
        content = b'{ "params": {"bass_amt": 0.8}, "correction": {"filters": [{"type":"PK", "freq":1000, "gain":-30, "q":1}]} }\n'
        source.write_bytes(content)
        Backend.importPreset(self.controller, source.as_uri())
        self.assertEqual(persistence.preset_path(source.stem).read_bytes(), content)
        self.assertEqual(self.params["bass_amt"], 0.8)
        self.assertEqual(self.controller._set_correction.call_args.args[0]["filters"][0]["gain"], -24)
        self.controller.presetsChanged.emit.assert_called_once_with()
        self.controller.toast.emit.assert_called_once_with("Loaded “Imported”")

    def test_export_extension_listing_and_delete_keep_existing_ui_contract(self):
        Backend.savePreset(self.controller, "Saved")
        self.assertEqual(Backend.userPresets.fget(self.controller), ["Saved"])
        Backend.exportPreset(self.controller, "Saved", str(self.root / "Export.txt"))
        self.assertEqual((self.root / "Export.json").read_bytes(), persistence.preset_path("Saved").read_bytes())
        self.assertFalse((self.root / "Export.txt").exists())
        self.controller.toast.emit.assert_called_with("Exported to Export.json")
        Backend.deletePreset(self.controller, "Saved")
        self.assertEqual(Backend.userPresets.fget(self.controller), [])


if __name__ == "__main__":
    unittest.main()
