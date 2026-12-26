"""Usage Meter for Windows."""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import win32api
from PyQt5.QtCore import QPoint, QRectF, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import (QApplication, QFileDialog, QInputDialog, QLabel, QMenu, QMessageBox,
                             QScrollArea, QShortcut, QSystemTrayIcon, QVBoxLayout, QWidget)

from clients import AUTH, Unavailable, poll_codex, refresh_claude, trusted_folder
from panel import (BG, GOLD, STYLE, SUB, WIDTH, Row, Section, Top, app_icon, font,
                   paint, pen)
from readings import Account, Book, CLAUDE, DATA, HOME, SOURCE_FILES, read_json, stamp

TITLE = "Usage Meter"
INTERVAL = 5 * 60
CLAUDE_INTERVAL = 15 * 60


def pc_in_use() -> bool:
    idle_ms = (win32api.GetTickCount() - win32api.GetLastInputInfo()) & 0xffffffff
    return idle_ms < CLAUDE_INTERVAL * 1000


def note(text: str, warning: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    label.setStyleSheet(f"color: {GOLD if warning else SUB}; background: transparent;")
    label.setFont(font(13))
    label.setContentsMargins(21, 5, 21, 10)
    label.setFixedHeight(label.heightForWidth(WIDTH - 2) + 2)
    return label


def startup_shortcut() -> Path:
    from win32com.shell import shell, shellcon

    return Path(shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, None, 0)) / (TITLE + ".lnk")


def owns_link(path: Path, script: Path = Path(__file__).resolve()) -> bool:
    from win32com.client import Dispatch

    return path.is_file() and Dispatch("WScript.Shell").CreateShortcut(str(path)).Arguments == f'-E -s "{script}"'


def shortcut(path: Path, script: Path = Path(__file__).resolve()) -> None:
    from win32com.client import Dispatch

    if path.exists() and not owns_link(path, script):
        raise FileExistsError(path)
    link = Dispatch("WScript.Shell").CreateShortcut(str(path))
    link.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))
    link.Arguments = f'-E -s "{script}"'
    link.WorkingDirectory = str(script.parent)
    link.IconLocation = str(DATA / "meter.ico") + ",0"
    link.Description = "Claude and Codex usage and reset times"
    link.Save()


class Meter(QWidget):
    finished = pyqtSignal(str, object, str)

    def __init__(self, book: Book, settings: QSettings, live: bool = True) -> None:
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.setWindowTitle(TITLE)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(WIDTH)
        self.setWindowIcon(app_icon())
        self.book, self.prefs, self.live = book, settings, live
        self.busy: set[str] = set()
        self.errors: dict[str, str] = {}
        self.rows: list[Row] = []
        self.drag: QPoint | None = None
        self.tray = None
        self.next_codex = self.next_claude = 0
        self.file_state = ()
        self.auth = stamp(AUTH) if live else 0
        self.top = Top()
        self.top.mode.setChecked(self.flag("remaining"))
        self.top.mode.toggled.connect(self.mode)
        self.top.refresh.clicked.connect(self.refresh)
        self.top.pin.setChecked(self.flag("pinned"))
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.top.pin.isChecked())
        self.top.pin.toggled.connect(self.pin)
        self.top.hide_button.clicked.connect(self.minimize)
        self.top.more.clicked.connect(self.options)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 10)
        layout.setSpacing(0)
        layout.addWidget(self.top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        layout.addWidget(self.scroll)
        self.finished.connect(self.receive)
        self.spinner = QTimer(self, interval=45)
        self.spinner.timeout.connect(self.spin)
        self.clock = QTimer(self, interval=10000)
        self.clock.timeout.connect(self.tick)
        for key, method in (("Ctrl+R", self.refresh), ("Esc", self.minimize),
                            ("Ctrl+Q", self.quit), ("Ctrl+L", self.top.mode.toggle)):
            QShortcut(QKeySequence(key), self, activated=method)
        if live and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip(TITLE)
            self.tray.activated.connect(self.tray_click)
            menu = QMenu(self)
            menu.addAction("Show usage", self.reveal)
            menu.addAction("Refresh", self.refresh)
            menu.addSeparator()
            menu.addAction("Quit", self.quit)
            self.tray.setContextMenu(menu)
            self.tray.show()
        if live:
            self.read_local()
            self.persist()
        self.rebuild(first=True)
        if live:
            self.clock.start()
            QTimer.singleShot(0, self.tick)

    def flag(self, key: str) -> bool:
        return self.prefs.value(key, False, type=bool)

    def paintEvent(self, event) -> None:
        p = paint(self)
        p.setPen(pen("#40506B", 1))
        p.setBrush(QColor(BG))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 17, 17)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.drag = event.globalPos() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self.drag is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self.drag)

    def mouseReleaseEvent(self, event) -> None:
        if self.drag is not None:
            self.drag = None
            self.place(self.pos())
            self.prefs.setValue("position", self.pos())

    def place(self, pos: QPoint | None) -> None:
        screen = (QApplication.screenAt(pos + QPoint(WIDTH // 2, 30))
                  if pos is not None else None) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        default = area.bottomRight() - QPoint(self.width() + 18, self.height() + 18)
        if pos is None or not area.intersects(self.rect().translated(pos)):
            pos = default
        self.move(max(area.left(), min(area.right() + 1 - self.width(), pos.x())),
                  max(area.top(), min(area.bottom() + 1 - self.height(), pos.y())))

    def rebuild(self, first: bool = False) -> None:
        bar = self.scroll.verticalScrollBar()
        y = bar.value()
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.rows.clear()
        for provider in ("Claude", "Codex"):
            items = self.book.visible(provider)
            if not items and any(x.provider == provider for x in self.book.accounts.values()):
                continue
            layout.addWidget(Section(provider, not layout.count()))
            for a in items:
                tile = Row(a, self.book.title(a), self.book.active(a), self.top.mode.isChecked())
                tile.clicked.connect(lambda _, a=a, tile=tile: self.account_menu(a, tile))
                layout.addWidget(tile)
                self.rows.append(tile)
            if provider in self.errors:
                layout.addWidget(note(self.errors[provider], True))
            elif not items:
                layout.addWidget(note("Check /usage in Claude Code or open Usage in Claude Desktop."
                                      if provider == "Claude" else "Checking Codex usage…"))
        if not layout.count():
            layout.addWidget(note("All accounts are hidden. Use the menu to show them again."))
        if "storage" in self.errors:
            layout.addWidget(note(self.errors["storage"], True))
        height = layout.sizeHint().height()
        body.setMinimumHeight(height)
        self.scroll.setWidget(body)
        body.setAutoFillBackground(False)
        pos = self.prefs.value("position") if first else self.pos()
        screen = (QApplication.screenAt(pos + QPoint(WIDTH // 2, 30)) if pos is not None
                  else None) or QApplication.primaryScreen()
        self.setFixedHeight(min(height + self.top.height() + 11,
                                screen.availableGeometry().height() - 30))
        self.place(pos)
        bar.setValue(y)
        self.set_tray_tip()

    def set_tray_tip(self) -> None:
        if self.tray:
            lines = ["Usage Meter   •   % used"]
            for row in self.rows:
                a = row.item
                if not self.book.active(a):
                    continue
                values = [f"{win.label} {win.display(False)}" for win in a.windows
                          if not win.expired(a.updated, time.time())]
                if values:
                    lines.append(a.provider + "   " + "   ".join(values))
            self.tray.setToolTip("\n".join(lines)[:126])

    def mode(self, checked: bool) -> None:
        self.prefs.setValue("remaining", checked)
        for row in self.rows:
            row.remaining = checked
            row.update()

    def pin(self, checked: bool) -> None:
        self.prefs.setValue("pinned", checked)
        here = self.pos()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        self.move(here)
        self.show()

    def account_menu(self, a: Account, tile: Row) -> None:
        menu = QMenu(self)
        menu.addAction(a.name.replace("&", "&&")).setEnabled(False)
        menu.addSeparator()
        rename = menu.addAction("Rename here…")
        reset = menu.addAction("Use original name") if a.key in self.book.aliases else None
        hide = menu.addAction("Hide account")
        choice = menu.exec_(tile.mapToGlobal(QPoint(20, 26)))
        menu.deleteLater()
        if not choice:
            return
        if choice == rename:
            value, ok = QInputDialog.getText(self, TITLE, "Account label", text=self.book.title(a))
            if ok and value.strip():
                self.book.aliases[a.key] = value.strip()[:80]
        elif choice == reset:
            self.book.aliases.pop(a.key, None)
        elif choice == hide:
            self.book.hidden.add(a.key)
        self.save_changes()

    def save_changes(self) -> None:
        self.book.changed = True
        self.persist()
        self.rebuild()

    def persist(self) -> None:
        try:
            self.book.save()
            self.errors.pop("storage", None)
        except OSError:
            self.errors["storage"] = "Couldn’t save readings. Check access to the widget folder."

    def choose_folder(self) -> bool:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a folder already trusted in Claude Code",
            self.prefs.value("claudeDirectory", str(HOME)))
        if not folder:
            return False
        if not trusted_folder(Path(folder), read_json(CLAUDE)):
            QMessageBox.information(self, TITLE,
                "Claude Code hasn’t marked this folder as trusted. Choose a project you already "
                "trust, or run /usage yourself and the widget will read the result.")
            return False
        self.prefs.setValue("claudeDirectory", folder)
        self.next_claude = 0
        self.errors.pop("Claude", None)
        self.rebuild()
        return True

    def options(self) -> None:
        menu = QMenu(self)
        help_action = menu.addAction("Track another account…")
        folder = menu.addAction("Choose Claude Code folder…")
        clear = menu.addAction("Forget Claude Code folder") if self.prefs.value("claudeDirectory") else None
        auto = menu.addAction("Check Claude every 15 min while active")
        auto.setCheckable(True)
        auto.setChecked(self.flag("autoClaude"))
        startup = menu.addAction("Start with Windows")
        startup.setCheckable(True)
        startup.setChecked(owns_link(startup_shortcut()))
        restore = {}
        if self.book.hidden:
            sub = menu.addMenu("Show hidden accounts")
            for key in self.book.hidden:
                if key in self.book.accounts:
                    a = self.book.accounts[key]
                    action = sub.addAction(f"{a.provider}    {self.book.title(a)}".replace("&", "&&"))
                    restore[action] = key
        menu.addSeparator()
        exit_action = menu.addAction("Quit Usage Meter")
        choice = menu.exec_(self.top.more.mapToGlobal(QPoint(-165, 34)))
        menu.deleteLater()
        if not choice:
            return
        if choice == help_action:
            QMessageBox.information(self, "Track another account",
                "Switch accounts in Codex or Claude, then click refresh here. In Claude Desktop, "
                "open Settings > Usage to make sure the app has a reading.\n\n"
                "Codex checks every five minutes. For Claude Code, run /usage or choose a "
                "trusted folder in the menu to let Refresh run /usage for you. Automatic Claude "
                "checks pause while idle. Running /usage can add an entry to Claude Code history.\n\n"
                "The forecast shows which limit you might hit first at your current pace. "
                "Hover over an account to see how each estimate was calculated.\n\n"
                "Saved readings show the last value seen before you switched. A dash means no "
                "reset time was reported or a reading expired. Click a name to rename or hide it.")
        elif choice == folder:
            self.choose_folder()
        elif choice == clear:
            self.prefs.remove("claudeDirectory")
            self.prefs.setValue("autoClaude", False)
            self.errors.pop("Claude", None)
            self.rebuild()
        elif choice == auto:
            if auto.isChecked() and not self.prefs.value("claudeDirectory") and not self.choose_folder():
                return
            self.prefs.setValue("autoClaude", auto.isChecked())
            self.next_claude = 0
        elif choice == startup:
            try:
                if startup.isChecked():
                    shortcut(startup_shortcut())
                elif owns_link(startup_shortcut()):
                    startup_shortcut().unlink(missing_ok=True)
            except Exception:
                QMessageBox.warning(self, TITLE, "Couldn’t update your Windows Startup shortcut.")
        elif choice in restore:
            self.book.hidden.discard(restore[choice])
            self.save_changes()
        elif choice == exit_action:
            self.quit()

    def spin(self) -> None:
        button = self.top.refresh
        button.angle = (button.angle + 14) % 360
        button.update()

    def read_local(self) -> None:
        self.file_state = tuple(stamp(path) for path in SOURCE_FILES)
        old = self.book.accounts.get(self.book.cli)
        try:
            self.book.collect()
            new = self.book.accounts.get(self.book.cli)
            if new and new.updated and (not old or new.updated > old.updated):
                self.errors.pop("Claude", None)
        except (ValueError, AttributeError, TypeError, KeyError):
            self.errors["Claude"] = "Couldn’t read Claude’s latest data. Showing saved readings."

    def tick(self) -> None:
        now = time.time()
        retry = self.book.retry_notice_at and now >= self.book.retry_notice_at
        if retry or self.file_state != tuple(stamp(path) for path in SOURCE_FILES):
            before = self.book.cli, self.book.desktop, self.errors.copy()
            self.read_local()
            if self.book.changed or before != (self.book.cli, self.book.desktop, self.errors):
                self.persist()
                self.rebuild()
        if self.book.changed:
            self.persist()
        if stamp(AUTH) != self.auth:
            self.auth = stamp(AUTH)
            self.book.codex = ""
            self.next_codex = 0
            self.rebuild()
        if now >= self.next_codex:
            self.start("Codex")
        if self.flag("autoClaude") and now >= self.next_claude:
            current = self.book.accounts.get(self.book.cli)
            if current and now - current.updated >= CLAUDE_INTERVAL and pc_in_use():
                self.start("Claude")
        for row in self.rows:
            row.update_details()
        self.set_tray_tip()

    def refresh(self) -> None:
        self.read_local()
        self.persist()
        self.start("Codex")
        self.start("Claude")
        self.rebuild()

    def start(self, provider: str) -> None:
        if provider in self.busy:
            return
        folder = self.prefs.value("claudeDirectory", "")
        if provider == "Claude" and not folder:
            return
        self.busy.add(provider)
        self.errors.pop(provider, None)
        if provider == "Codex":
            self.next_codex = time.time() + INTERVAL
        else:
            self.next_claude = time.time() + CLAUDE_INTERVAL
        self.spinner.start()
        auth_before = stamp(AUTH)

        def run() -> None:
            value, error = None, ""
            try:
                if provider == "Codex":
                    value = poll_codex()
                    if stamp(AUTH) != auth_before:
                        value = None
                        error = "Sign-in changed. Checking again…"
                else:
                    refresh_claude(Path(folder))
            except Unavailable as exc:
                error = str(exc)
            except Exception:
                error = f"Couldn’t refresh {provider}. Check the app’s sign-in."
            self.finished.emit(provider, value, error)

        threading.Thread(target=run, daemon=True, name=f"{provider} usage").start()

    def receive(self, provider: str, value: Account | None, error: str) -> None:
        self.busy.discard(provider)
        if not self.busy:
            self.spinner.stop()
            self.top.refresh.angle = 0
            self.top.refresh.update()
        if provider == "Codex":
            self.book.codex = value.key if value else ""
            if value:
                self.book.merge(value)
        else:
            self.read_local()
        if error:
            self.errors[provider] = error
        else:
            self.errors.pop(provider, None)
        self.persist()
        self.rebuild()

    def tray_click(self, reason: int) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.reveal()

    def reveal(self) -> None:
        self.showNormal()
        self.place(self.pos())
        self.raise_()
        self.activateWindow()

    def minimize(self) -> None:
        if self.tray:
            self.hide()
        else:
            self.showMinimized()

    def quit(self) -> None:
        self.prefs.setValue("position", self.pos())
        self.prefs.sync()
        if self.tray:
            self.tray.hide()
        QApplication.quit()


def create_app() -> QApplication:
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0]])
    app.setApplicationName(TITLE)
    app.setStyleSheet(STYLE)
    app.setFont(font(14))
    return app


def main() -> int:
    app = create_app()
    channel = "UsageMeter." + os.environ.get("USERNAME", "desktop")
    client = QLocalSocket()
    client.connectToServer(channel)
    if client.waitForConnected(400):
        client.disconnectFromServer()
        return 0
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    if not server.listen(channel):
        return 1
    DATA.mkdir(parents=True, exist_ok=True)
    window = Meter(Book(), QSettings(str(DATA / "settings.ini"), QSettings.IniFormat))

    def focus_existing() -> None:
        while server.hasPendingConnections():
            server.nextPendingConnection().deleteLater()
        window.reveal()

    server.newConnection.connect(focus_existing)
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
