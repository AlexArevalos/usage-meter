"""Exercise Windows integration using only temporary files and mock client responses."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt5.QtCore import QPoint, QSettings, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QAction, QMenu, QShortcut, QSystemTrayIcon
from win32com.client import Dispatch
from win32com.shell import shellcon

from clients import Unavailable, codex_binary, poll_codex, refresh_claude, trusted_folder
from meter import Meter, create_app, owns_link, shortcut
from readings import Book


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_claude_requires_explicit_trust_for_the_selected_folder(self) -> None:
        projects = {self.folder.as_posix(): {"hasTrustDialogAccepted": True}}
        config = {"projects": projects}
        self.assertTrue(trusted_folder(self.folder, config))
        self.assertFalse(trusted_folder(self.folder.parent, config))
        self.assertFalse(trusted_folder(Path("."), config))
        self.assertFalse(trusted_folder(self.folder, {"projects": []}))
        projects[self.folder.as_posix()]["hasTrustDialogAccepted"] = False
        self.assertFalse(trusted_folder(self.folder, config))

    def test_lost_trust_blocks_a_refresh_before_launch(self) -> None:
        with patch("clients.read_json", return_value={"oauthAccount": {"accountUuid": "sample"}}), \
                patch("winpty.PtyProcess.spawn") as spawn:
            with self.assertRaises(Unavailable):
                refresh_claude(self.folder)
            spawn.assert_not_called()

    def test_codex_discovery_handles_path_and_both_npm_layouts(self) -> None:
        native = self.folder / "codex.exe"
        native.touch()
        with patch("clients.NPM", self.folder), patch("clients.LOCAL", self.folder), \
                patch("clients.os.get_exec_path", return_value=[".", str(self.folder)]):
            self.assertEqual(codex_binary(), native)
            for layout in ("bin", "codex"):
                exe = self.folder / "@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x64" / layout / "codex.exe"
                exe.parent.mkdir(parents=True)
                exe.touch()
                self.assertEqual(codex_binary(), exe)
                exe.unlink()

    def test_codex_discards_response_during_switch(self) -> None:
        replies = [{}, {"account": {"type": "chatgpt", "email": "one@example.com"}},
                   {"rateLimits": {"primary": {"usedPercent": 52}}},
                   {"account": {"type": "chatgpt", "email": "two@example.com"}}]
        process = Mock()
        process.stdout = io.StringIO("".join(json.dumps({"id": i, "result": value}) + "\n"
                                            for i, value in enumerate(replies)))
        with patch("clients.subprocess.Popen", return_value=process), \
                patch("clients.codex_binary", return_value=self.folder / "codex.exe"), \
                patch("clients.stamp", return_value=0):
            with self.assertRaisesRegex(Unavailable, "sign-in changed"):
                poll_codex()
        process.wait.assert_called_once()


class WindowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = create_app()

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def meter_with_tray(self) -> Meter:
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        meter = Meter(Book(self.root / "readings.json"), settings, live=False)
        self.addCleanup(meter.close)
        meter.tray = QSystemTrayIcon(meter)
        meter.setAttribute(Qt.WA_DontShowOnScreen)
        meter.show()
        return meter

    def test_minimize_button_and_escape_keep_the_taskbar_window(self) -> None:
        meter = self.meter_with_tray()
        escape = next(s for s in meter.findChildren(QShortcut) if s.key() == QKeySequence(Qt.Key_Escape))
        for minimize in (meter.top.minimize_button.click, escape.activated.emit):
            minimize()
            self.app.processEvents()
            self.assertTrue(meter.isMinimized())
            self.assertFalse(meter.isHidden())
            meter.rebuild()
            self.assertTrue(meter.isMinimized())
            meter.tray_click(QSystemTrayIcon.Trigger)
            self.assertTrue(meter.isVisible())
            self.assertFalse(meter.isMinimized())

    def test_hide_in_tray_is_a_separate_action(self) -> None:
        meter = self.meter_with_tray()

        def choose_hide(menu: QMenu, pos: QPoint) -> QAction:
            action = next(a for a in menu.actions() if a.text() == "Hide in system tray")
            action.trigger()
            return action

        with patch.object(QMenu, "exec_", choose_hide), \
                patch("meter.startup_shortcut", return_value=self.root / "startup.lnk"):
            meter.options()
        self.assertTrue(meter.isHidden())
        meter.tray_click(QSystemTrayIcon.Trigger)
        self.assertTrue(meter.isVisible())

    def test_claude_refresh_defaults_to_passive(self) -> None:
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        meter = Meter(Book(self.root / "readings.json"), settings, live=False)
        with patch("meter.threading.Thread") as worker:
            meter.start("Claude")
            worker.assert_not_called()
        self.assertFalse(meter.busy)
        self.assertFalse(meter.flag("autoClaude"))
        meter.close()

    def test_shortcut_uses_quoted_path_and_windowless_python(self) -> None:
        target = self.root / "Sample app" / "meter.py"
        target.parent.mkdir()
        target.touch()
        link = self.root / "Usage Meter.lnk"
        with patch("meter.DATA", self.root):
            shortcut(link, target)
        result = Dispatch("WScript.Shell").CreateShortcut(str(link))
        self.assertEqual(Path(result.TargetPath).name.lower(), "pythonw.exe")
        self.assertEqual(result.Arguments, f'-E -s "{target}"')
        self.assertEqual(Path(result.WorkingDirectory), target.parent)
        self.assertTrue(owns_link(link, target))
        with self.assertRaises(FileExistsError):
            shortcut(link, self.root / "different.py")
        self.assertTrue(owns_link(link, target))

    def test_windows_startup_uses_the_shell_folder(self) -> None:
        from meter import startup_shortcut

        with patch("win32com.shell.shell.SHGetFolderPath", return_value=str(self.root)) as resolve:
            self.assertEqual(startup_shortcut(), self.root / "Usage Meter.lnk")
            resolve.assert_called_once_with(0, shellcon.CSIDL_STARTUP, None, 0)


if __name__ == "__main__":
    unittest.main()
