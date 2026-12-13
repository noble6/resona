"""Headless keyboard regressions for the custom controls."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Property, QCoreApplication, QObject, QPointF, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
from resona import tray  # noqa: E402

COMPONENTS = (ROOT / "app/qml/components").as_uri()
PAGES = (ROOT / "app/qml/pages").as_uri()


class KeyboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = QCoreApplication.instance()
        if app is not None and not isinstance(app, QGuiApplication):
            raise RuntimeError("QML tests need a GUI application; run them in a separate process")
        cls.app = app or QApplication([])

    def load(self, control, audio=None, width=400, height=200):
        self.engine = QQmlApplicationEngine()
        self.audio = audio
        self.engine.rootContext().setContextProperty("audio", audio)
        self.engine.rootContext().setContextProperty("fontFamily", "sans-serif")
        self.engine.loadData(f'''
            import QtQuick
            import "{COMPONENTS}"
            import "{PAGES}" as Pages
            Window {{
                id: win; width: {width}; height: {height}; visible: true
                property int activations: 0
                property int shortcutActivations: 0
                Shortcut {{ sequence: "Space"; onActivated: win.shortcutActivations++ }}
                {control}
            }}
        '''.encode())
        self.assertTrue(self.engine.rootObjects())
        self.window = self.engine.rootObjects()[0]
        item = self.window.findChild(QQuickItem, "control")
        self.assertIsNotNone(item)
        item.forceActiveFocus()
        QTest.qWait(10)
        return item

    def tearDown(self):
        if hasattr(self, "window"):
            self.window.close()
        if hasattr(self, "engine"):
            del self.engine

    def test_button_activates_with_space_and_enter(self):
        self.load('Btn { objectName: "control"; text: "Test"; onClicked: win.activations++ }')
        QTest.keyClick(self.window, Qt.Key.Key_Space)
        QTest.keyClick(self.window, Qt.Key.Key_Return)
        self.assertEqual(self.window.property("activations"), 2)

    def test_switch_toggles_with_keyboard(self):
        item = self.load('M3Switch { objectName: "control"; onToggled: (on) => { checked = on; win.activations++ } }')
        QTest.keyClick(self.window, Qt.Key.Key_Space)
        self.assertTrue(item.property("checked"))
        QTest.keyClick(self.window, Qt.Key.Key_Return)
        self.assertFalse(item.property("checked"))
        self.assertEqual(self.window.property("activations"), 2)

    def test_chip_activates_with_keyboard(self):
        self.load('Chip { objectName: "control"; text: "Music"; onClicked: win.activations++ }')
        QTest.keyClick(self.window, Qt.Key.Key_Space)
        self.assertEqual(self.window.property("activations"), 1)

    def test_selection_menu_works_with_keyboard(self):
        item = self.load('SelectButton { objectName: "control"; options: ["One", "Two"]; current: "One"; '
                         'onPicked: (value) => { current = value; win.activations++ } }')
        QTest.keyClick(self.window, Qt.Key.Key_Space)
        QTest.qWait(20)
        QTest.keyClick(self.window, Qt.Key.Key_Down)
        QTest.keyClick(self.window, Qt.Key.Key_Return)
        self.assertEqual(item.property("current"), "Two")
        self.assertEqual(self.window.property("activations"), 1)

    def test_slider_arrows_and_range_keys(self):
        item = self.load('WavySlider { objectName: "control"; stepSize: 0.1; '
                         'onMoved: (next) => value = next }')
        QTest.keyClick(self.window, Qt.Key.Key_Right)
        self.assertAlmostEqual(item.property("value"), 0.6)
        QTest.keyClick(self.window, Qt.Key.Key_Home)
        self.assertEqual(item.property("value"), 0)
        QTest.keyClick(self.window, Qt.Key.Key_Left)
        self.assertEqual(item.property("value"), 0)
        QTest.keyClick(self.window, Qt.Key.Key_End)
        self.assertEqual(item.property("value"), 1)

    def test_settings_page_reveals_tab_focus_in_both_directions(self):
        values = dict(
            follow=True, sinks=[], output="", userPresets=[], captureAll=True,
            perDevice=True, appAuto=True, autoApp="", apps=[], profiles=[],
            dark=True, reducedMotion=True, accents=["#8B5CF6"], accent="#8B5CF6",
            updateInfo=dict(state="idle", freq="weekly", kind="user", auto=False,
                            notes="", message="", last=0),
            autostart=False, version="test", sampleRate=48000, outputLayout={"name": "Stereo"},
        )
        audio_type = type("SettingsAudio", (QObject,), {
            key: Property("QVariant", lambda self, key=key: values[key], constant=True)
            for key in values
        })
        audio = audio_type()
        page = self.load('Pages.SettingsPage { objectName: "control"; anchors.fill: parent }',
                         audio=audio, width=1040, height=760)
        self.assertGreater(page.property("contentHeight"), page.height())
        for modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
            scrolled = False
            visited = 0
            for _ in range(30):
                QTest.keyClick(self.window, Qt.Key.Key_Tab, modifiers)
                QTest.qWait(10)
                focus = self.window.activeFocusItem()
                ancestor = focus
                while ancestor is not None and ancestor != page:
                    ancestor = ancestor.parentItem()
                if focus is None or focus == page or ancestor is None:
                    continue
                visited += 1
                top = focus.mapToItem(page, QPointF(0, 0)).y()
                bottom = focus.mapToItem(page, QPointF(0, focus.height())).y()
                self.assertGreaterEqual(top, -1, f"focused control hidden above page: {top}")
                self.assertLessEqual(bottom, page.height() + 1, f"focused control hidden below page: {bottom}")
                scrolled |= page.property("contentY") > 0
            self.assertGreater(visited, 10)
            self.assertTrue(scrolled, "test must reach controls below the initial viewport")

    def send_wheel(self, x, y, notches=1):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QWheelEvent
        pos = QPointF(x, y)
        for _ in range(notches):
            event = QWheelEvent(pos, self.window.mapToGlobal(pos), QPoint(0, 0), QPoint(0, -120),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            QCoreApplication.sendEvent(self.window, event)
        QTest.qWait(30)

    def test_wheel_scrolls_the_page_and_never_changes_controls(self):
        values = dict(params={"bass_amt": 0.5}, reducedMotion=True, processing=False)
        audio_type = type("WheelAudio", (QObject,), {
            key: Property("QVariant", lambda self, key=key: values[key], constant=True) for key in values})
        audio = audio_type()
        page = self.load('''Pages.Page {
                objectName: "control"; anchors.fill: parent; title: "Wheel"
                WavySlider { width: 360; value: 0.5; objectName: "s0"; onMoved: (v) => value = v }
                WavySlider { width: 360; value: 0.5; objectName: "s1"; onMoved: (v) => value = v }
                WavySlider { width: 360; value: 0.5; objectName: "s2"; onMoved: (v) => value = v }
                Rectangle { width: 10; height: 1600 }
            }''', audio=audio, width=400, height=400)
        slider = self.window.findChild(QQuickItem, "s1")
        centre = slider.mapToItem(self.window.contentItem(), QPointF(slider.width() / 2, slider.height() / 2))
        self.send_wheel(centre.x(), centre.y())
        self.assertAlmostEqual(page.property("contentY"), 72 * 1.01, delta=0.5)
        self.assertEqual(slider.property("value"), 0.5)
        self.send_wheel(200, 200, notches=100)                 # clamps at the end of the page
        self.assertAlmostEqual(page.property("contentY") + page.height(), page.property("contentHeight"), delta=1)

    def test_effect_reset_button_appears_only_when_changed(self):
        class ResetAudio(QObject):
            def __init__(self):
                super().__init__()
                self.calls = []
            params = Property("QVariant", lambda self: {"bass_on": 1, "bass_amt": 0.9}, constant=True)
            profileParams = Property("QVariant", lambda self: {"bass_on": 1, "bass_amt": 0.45}, constant=True)
            processing = Property(bool, lambda self: False, constant=True)
            reducedMotion = Property(bool, lambda self: True, constant=True)

            from PySide6.QtCore import Slot

            @Slot(list)
            def resetEffect(self, keys):
                self.calls.append(list(keys))

            @Slot(str, float)
            def setParam(self, *_):
                pass
        audio = ResetAudio()
        card = self.load('''EffectCard { objectName: "control"; width: 380; title: "DeepBass"; toggleKey: "bass_on"
                                         resetKeys: ["bass_on", "bass_amt"] }''', audio=audio, width=400)
        self.assertTrue(card.property("changed"))
        button = next(b for b in self.window.findChildren(QQuickItem)
                      if b.property("icon") == "reset")
        self.assertTrue(button.isVisible() and button.isEnabled())
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         button.mapToItem(self.window.contentItem(), QPointF(20, 20)).toPoint())
        self.assertEqual(audio.calls, [["bass_on", "bass_amt"]])
        same = self.load('''EffectCard { objectName: "control"; width: 380; title: "Clarity"
                                         resetKeys: ["bass_on"] }''', audio=audio, width=400)
        self.assertFalse(same.property("changed"))


class TrayMenuTests(unittest.TestCase):
    class Signal:
        def __init__(self):
            self.slots = []

        def connect(self, slot):
            self.slots.append(slot)

        def emit(self):
            for slot in self.slots:
                slot()

    def backend(self):
        class Backend:
            def __init__(self):
                self.params = {"enable": 1}
                self.profiles = [{"name": "Dynamic"}, {"name": "Movie"}]
                self.userPresets = ["Warm room", "Late night"]
                self.paramsChanged = TrayMenuTests.Signal()
                self.presetsChanged = TrayMenuTests.Signal()
                self.loaded, self.applied, self.enabled = [], [], []

            def setEnabled(self, on):
                self.enabled.append(on)

            def applyProfile(self, name):
                self.applied.append(name)

            def loadPreset(self, name):
                self.loaded.append(name)

        return Backend()

    @classmethod
    def setUpClass(cls):
        app = QCoreApplication.instance()
        if app is not None and not isinstance(app, QGuiApplication):
            raise RuntimeError("tray tests need a GUI application; run them in a separate process")
        cls.app = app or QApplication([])

    def test_my_presets_are_reachable_from_the_panel_indicator(self):
        backend, show, quit_app = self.backend(), Mock(), Mock()
        menu = tray.build_tray_menu(backend, show, quit_app)
        presets = next(action.menu() for action in menu.actions() if action.text() == "My presets")
        self.assertEqual([action.text() for action in presets.actions()], ["Warm room", "Late night"])
        presets.actions()[1].trigger()
        self.assertEqual(backend.loaded, ["Late night"])
        backend.userPresets = []
        backend.presetsChanged.emit()
        self.assertEqual([action.text() for action in presets.actions()], ["No saved presets"])
        self.assertFalse(presets.actions()[0].isEnabled())

    def test_menu_actions_keep_working(self):
        backend, show, quit_app = self.backend(), Mock(), Mock()
        menu = tray.build_tray_menu(backend, show, quit_app)
        profile = next(action.menu() for action in menu.actions() if action.text() == "Sound profile")
        profile.actions()[1].trigger()
        self.assertEqual(backend.applied, ["Movie"])
        backend.params["enable"] = 0
        backend.paramsChanged.emit()
        toggle = next(action for action in menu.actions() if action.text() == "Effects on")
        self.assertFalse(toggle.isChecked())
        toggle.trigger()
        self.assertEqual(backend.enabled, [True])
        menu.actions()[-1].trigger()
        quit_app.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
