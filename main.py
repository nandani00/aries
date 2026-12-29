"""ARIES Personal AI Watchdog — Manual Launch Entry Point (run.bat)."""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from aries.config import APP_NAME, SPRITES_DIR
from aries.controller import AriesController
from aries.platform_win import GlobalHotkey
from aries.ui.floating_companion import CameraPreviewPopup, FloatingCompanionWindow
from aries.ui.main_window import MainWindow
from aries.ui.permission_dialog import confirm_permission
from aries.ui.theme import build_stylesheet


def _create_app_icon() -> QIcon:
    sprite = SPRITES_DIR / "sleeping.png"
    if sprite.exists():
        icon = QIcon(str(sprite))
        if not icon.isNull():
            return icon
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setBrush(QColor("#32343C"))
    p.setPen(QColor("#9B7EB8"))
    p.drawEllipse(6, 6, 52, 52)
    p.end()
    return QIcon(pix)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    controller = AriesController()
    app.setStyleSheet(build_stylesheet(controller.character_cfg.accent_color))
    app.setWindowIcon(_create_app_icon())

    hub = MainWindow(controller)
    floating = FloatingCompanionWindow(controller.character_cfg)
    cam_preview = CameraPreviewPopup()

    fx = int(controller.db.get_setting("floating_x", -1))
    fy = int(controller.db.get_setting("floating_y", -1))
    if fx >= 0 and fy >= 0:
        floating.move(fx, fy)
    else:
        floating.place_default()

    def _sync_floating() -> None:
        p = controller.perms
        floating.update_state(
            controller.current_mood,
            cam=p.camera_enabled,
            mic=p.mic_enabled,
            wake=p.wake_word_active,
            screen=p.screen_capture_allowed,
            offline=not p.aries_active,
        )

    def _toggle_hub() -> None:
        if hub.isVisible():
            hub.raise_()
            hub.activateWindow()
        else:
            hub.show()
            hub.raise_()
            hub.activateWindow()

    def _toggle_floating() -> None:
        if floating.isVisible():
            floating.hide()
        else:
            floating.show()
            floating.raise_()

    def _toggle_camera() -> None:
        if controller.perms.camera_enabled:
            controller.set_camera_enabled(False)
            cam_preview.clear_preview()
            cam_preview.hide()
            return
        if not controller.perms.camera_allowed:
            if not confirm_permission("camera", hub):
                return
            started = controller.set_camera_enabled(True, permission_granted_now=True)
        else:
            started = controller.set_camera_enabled(True)
        if started:
            cam_preview.move(max(16, hub.x() + hub.width() + 12), max(16, hub.y()))
            cam_preview.show()

    def _toggle_mic() -> None:
        if controller.perms.mic_enabled:
            controller.set_mic_enabled(False)
            return
        if not controller.db.get_setting("mic_permission_granted", False):
            if not confirm_permission("microphone", hub):
                return
            controller.set_mic_enabled(
                True,
                permission_granted_now=True,
                wake_word_mode=controller.voice_cfg.wake_word_enabled,
            )
        else:
            controller.set_mic_enabled(
                True, wake_word_mode=controller.voice_cfg.wake_word_enabled
            )

    def _toggle_screen() -> None:
        if controller.perms.screen_capture_allowed:
            controller.set_screen_access_enabled(False)
            return
        if confirm_permission("screen_window", hub):
            controller.set_screen_access_enabled(True)

    def _listen_now() -> None:
        if not controller.db.get_setting("mic_permission_granted", False):
            if not confirm_permission("microphone", hub):
                return
            controller.listen_command_now(permission_granted_now=True)
        else:
            controller.listen_command_now()

    def _on_voice_cam_perm(_enable: bool) -> None:
        if confirm_permission("camera", hub):
            if controller.set_camera_enabled(True, permission_granted_now=True):
                cam_preview.move(max(16, hub.x() + hub.width() + 12), max(16, hub.y()))
                cam_preview.show()

    def _on_voice_scr_perm(_enable: bool) -> None:
        if confirm_permission("screen_window", hub):
            controller.set_screen_access_enabled(True)

    hub.toggle_camera_requested.connect(_toggle_camera)
    hub.toggle_screen_requested.connect(_toggle_screen)
    hub.toggle_floating_requested.connect(_toggle_floating)
    hub.quit_requested.connect(app.quit)

    floating.toggle_camera_requested.connect(_toggle_camera)
    floating.toggle_mic_requested.connect(_toggle_mic)
    floating.toggle_screen_requested.connect(_toggle_screen)
    floating.toggle_panel_requested.connect(_toggle_hub)
    floating.open_settings_requested.connect(lambda: (hub.tabs.setCurrentIndex(3), _toggle_hub()))
    floating.listen_now_requested.connect(_listen_now)
    floating.toggle_voice_requested.connect(lambda: controller.set_voice_enabled(not controller.perms.voice_enabled))
    floating.stop_speech_requested.connect(controller.stop_speaking)
    floating.toggle_master_requested.connect(lambda: controller.set_aries_active(not controller.perms.aries_active))
    floating.position_changed.connect(
        lambda x, y: (
            controller.db.set_setting("floating_x", x),
            controller.db.set_setting("floating_y", y),
        )
    )
    floating.quit_requested.connect(app.quit)

    cam_preview.close_camera_requested.connect(
        lambda: (controller.set_camera_enabled(False), cam_preview.clear_preview(), cam_preview.hide())
    )

    controller.mood_changed.connect(lambda _m: _sync_floating())
    controller.permissions_changed.connect(lambda _p: _sync_floating())
    controller.speaking_changed.connect(floating.set_speaking)
    controller.camera_frame_ready.connect(
        lambda rgb, face: cam_preview.update_frame(rgb, face) if controller.perms.camera_enabled else None
    )
    controller.camera_observation_ready.connect(cam_preview.set_scene_note)
    controller.camera_state_changed.connect(
        lambda active, _m: (cam_preview.clear_preview(), cam_preview.hide()) if not active else None
    )
    controller.camera_permission_needed.connect(_on_voice_cam_perm)
    controller.screen_permission_needed.connect(_on_voice_scr_perm)
    controller.mic_level_changed.connect(
        lambda lvl: floating.character.set_mic_state(
            controller.perms.mic_enabled and not controller.perms.wake_word_active,
            lvl,
            wake_active=controller.perms.wake_word_active,
        )
    )
    controller.thinking_changed.connect(
        lambda busy: (
            floating.character.set_thinking(busy),
            floating.show_bubble("...", 15000) if busy else None,
        )
    )
    controller.reply_ready.connect(lambda text, _m, _s: floating.show_bubble(text, 8500))
    controller.system_notice.connect(
        lambda text, lvl: floating.show_bubble(text, 5500) if lvl in ("event", "warn") else None
    )

    # Genuine system-wide Ctrl+Alt+Q emergency stop via Win32 RegisterHotKey
    class _HotkeyBridge(QObject):
        fired = Signal()

    hk_bridge = _HotkeyBridge(app)
    hk_bridge.fired.connect(controller.emergency_stop)
    global_hk = GlobalHotkey(hk_bridge.fired.emit, vk_code=ord("Q"))
    global_hk_ok = global_hk.start()
    if not global_hk_ok:
        # Fallback to window-scoped shortcut if Ctrl+Alt+Q is already claimed by another app
        estop_sc = QShortcut(QKeySequence("Ctrl+Alt+Q"), hub)
        estop_sc.activated.connect(controller.emergency_stop)
    app.aboutToQuit.connect(global_hk.stop)

    # System tray
    tray = QSystemTrayIcon(_create_app_icon(), app)
    tray.setToolTip("ARIES — Personal AI Watchdog")
    tray_menu = QMenu()
    for label, slot in (
        ("Open Watchdog Hub", _toggle_hub),
        ("Toggle Mini Widget", _toggle_floating),
        ("Toggle Camera", _toggle_camera),
        ("Toggle Mic / Wake Word", _toggle_mic),
        ("Toggle Screen Access", _toggle_screen),
    ):
        act = QAction(label, tray_menu)
        act.triggered.connect(slot)
        tray_menu.addAction(act)
    tray_menu.addSeparator()
    act_quit = QAction("Quit Aries (Stops Cam/Mic/Screen)", tray_menu)
    act_quit.triggered.connect(app.quit)
    tray_menu.addAction(act_quit)
    tray.setContextMenu(tray_menu)
    tray.activated.connect(
        lambda r: _toggle_hub() if r == QSystemTrayIcon.ActivationReason.DoubleClick else None
    )
    tray.show()

    def _on_hub_close(event) -> None:
        event.ignore()
        hub.hide()
        tray.showMessage("ARIES", "Running in system tray. Quit from tray to stop mic/cam.", QSystemTrayIcon.MessageIcon.Information, 2200)

    hub.closeEvent = _on_hub_close  # type: ignore[method-assign]
    app.aboutToQuit.connect(controller.shutdown)

    # Open the functional Watchdog Hub directly on launch and greet casually once
    _sync_floating()
    hub.show()
    QTimer.singleShot(500, controller.announce_startup)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
