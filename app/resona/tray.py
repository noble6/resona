"""System-tray menu shared by the desktop app and its tests."""
from __future__ import annotations

from PySide6.QtWidgets import QMenu


def build_tray_menu(backend, show, quit_action) -> QMenu:
    menu = QMenu()
    menu.addAction("Open Resona", show)

    toggle = menu.addAction("Effects on")
    toggle.setCheckable(True)

    def sync():
        # Updating the check mark must not echo back as a user toggle.
        toggle.blockSignals(True)
        toggle.setChecked(bool(backend.params.get("enable", 1)))
        toggle.blockSignals(False)

    backend.paramsChanged.connect(sync)
    sync()
    toggle.toggled.connect(lambda on: backend.setEnabled(on))

    profiles = QMenu("Sound profile", menu)
    menu.addMenu(profiles)
    for profile in backend.profiles:
        profiles.addAction(profile["name"], lambda name=profile["name"]: backend.applyProfile(name))

    presets = QMenu("My presets", menu)
    menu.addMenu(presets)

    def fill_presets():
        presets.clear()
        names = backend.userPresets
        if not names:
            presets.addAction("No saved presets").setEnabled(False)
            return
        for name in names:
            presets.addAction(name, lambda preset=name: backend.loadPreset(preset))

    fill_presets()
    backend.presetsChanged.connect(fill_presets)

    menu.addSeparator()
    menu.addAction("Quit", quit_action)
    return menu
