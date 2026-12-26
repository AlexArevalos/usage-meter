"""Paint the meter and the small, keyboard-accessible controls around it."""
from __future__ import annotations

import time
from datetime import datetime

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (QColor, QFont, QFontMetrics, QIcon, QPainter, QPen,
                         QPixmap, QPolygonF)
from PyQt5.QtWidgets import QAbstractButton, QHBoxLayout, QWidget

from readings import Account, Forecast

BG = "#161F32"
LINE = "#2D3950"
HOVER = "#202C42"
TEXT = "#F1F5FC"
SUB = "#ADBDD5"
BLUE = "#80BEFF"
MINT = "#5EDBC0"
CORAL = "#FFA17C"
RED = "#FF8088"
GOLD = "#FFD17B"
TRACK = "#35435B"
WIDTH = 386
PAD = 21
STYLE = """
QToolTip { color: #f1f5fc; background: #28354b; border: 1px solid #485775; padding: 5px; }
QMenu { background: #202c42; color: #f1f5fc; padding: 5px; border: 1px solid #414e66; }
QMenu::item { padding: 7px 26px; border-radius: 4px; }
QMenu::item:selected { background: #354865; }
QMenu::item:disabled { color: #adbbcf; }
QMenu::separator { background: #3c4a61; height: 1px; margin: 5px 8px; }
QScrollArea, QScrollArea > QWidget > QWidget { background:transparent; border:0; }
QScrollBar:vertical { background: transparent; width: 5px; }
QScrollBar::handle:vertical { background: #5a6c87; border-radius: 2px; min-height: 25px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QDialog, QMessageBox { background: #202c42; color: #f1f5fc; }
QLabel { color: #f1f5fc; }
QPushButton { color: #f1f5fc; background: #354865; padding: 5px 14px; border-radius: 4px; }
QPushButton:hover, QPushButton:focus { background: #485f83; }
QLineEdit { color: #f1f5fc; background: #161f32; padding: 5px; border: 1px solid #52627c; }
"""


def font(size: int, weight: int = QFont.Normal, heading: bool = False) -> QFont:
    f = QFont("Avenir Next" if heading else "Segoe UI")
    f.setWeight(weight)
    f.setPixelSize(size)
    return f


def paint(widget: QWidget) -> QPainter:
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    return p


def pen(color: str, width: float = 1.5) -> QPen:
    return QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def label(p: QPainter, s: str, x: float, mid: float, width: float, f: QFont,
          color: str = TEXT, align: int = Qt.AlignLeft) -> None:
    p.setPen(QColor(color))
    p.setFont(f)
    text = QFontMetrics(f).elidedText(s, Qt.ElideRight, max(0, int(width)))
    p.drawText(QRectF(x, mid - 14, width, 28), align | Qt.AlignVCenter, text)


def box(p: QPainter, rect: QRectF, color: str, radius: float) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(rect, radius, radius)


def mark(p: QPainter, x: float, y: float, s: float) -> None:
    p.save()
    p.translate(x, y)
    p.scale(s / 24, s / 24)
    for i, (h, color) in enumerate(((10, MINT), (20, BLUE), (15, CORAL))):
        box(p, QRectF(1 + i * 8, 22 - h, 5.6, h), color, 2.7)
    p.restore()


def app_icon() -> QIcon:
    icon = QIcon()
    for size in [16, 24, 32, 48, 64, 128, 256]:
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        box(p, QRectF(0, 0, size, size), BG, size * .23)
        mark(p, size * .12, size * .12, size * .76)
        p.end()
        icon.addPixmap(pix)
    return icon


def age(seconds: float) -> str:
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


def countdown(seconds: float) -> str:
    if seconds <= 0:
        return "Due"
    mins = int(seconds // 60)
    if mins < 1:
        return "<1m"
    hours, m = divmod(mins, 60)
    days, h = divmod(hours, 24)
    if days:
        return f"{days}d {h}h"
    if hours:
        return f"{hours}h {m:02d}m"
    return f"{mins}m"


def exact(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%a, %b %d at %I:%M %p").replace(" 0", " ")


def forecast_text(estimate: Forecast, now: float) -> str:
    if estimate.hit_at is None:
        label = "weekly" if estimate.label == "Weekly" else estimate.label
        left = ("<1" if estimate.left < 1 else ">99" if estimate.left > 99
                else str(round(estimate.left)))
        return f"Est. {left}% left at {label} reset"
    seconds = estimate.hit_at - now
    if seconds <= 0:
        return f"{estimate.label} may be at its limit. Refresh to check."
    if seconds < 3600:
        mins = max(5, round(seconds / 300) * 5)
        return f"{estimate.label} limit in about {mins} min"
    step = 900 if seconds < 6 * 3600 else 3600
    when = exact(round(estimate.hit_at / step) * step).replace(":00 ", " ")
    return f"{estimate.label} limit around {when}"


class Button(QAbstractButton):
    def __init__(self, name: str, caption: str, width: int = 31) -> None:
        super().__init__()
        self.kind = name
        self.setFixedSize(width, 32)
        self.setAccessibleName(caption)
        self.setToolTip(caption)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.angle = 0

    def enterEvent(self, event) -> None:
        self.update()

    def leaveEvent(self, event) -> None:
        self.update()

    def paintEvent(self, event) -> None:
        p = paint(self)
        bg = QRectF(1, 1, self.width() - 2, 30)
        if self.kind == "mode":
            box(p, bg, "#0F1728", 9)
            left = self.isChecked()
            box(p, QRectF(50 if left else 3, 3, 47, 26), "#374B68", 7)
            for i, text in enumerate(("Used", "Left")):
                label(p, text, 3 + i * 47, 15, 47, font(13, QFont.DemiBold),
                      TEXT if left == i else SUB, Qt.AlignCenter)
        else:
            if self.underMouse() or self.isChecked():
                box(p, bg, LINE, 8)
            color = BLUE if self.isChecked() else (TEXT if self.underMouse() else SUB)
            p.translate(self.width() / 2, 16)
            p.setBrush(Qt.NoBrush)
            p.setPen(pen(color, 1.65))
            if self.kind == "refresh":
                p.rotate(self.angle)
                p.drawArc(QRectF(-7, -7, 14, 14), 28 * 16, 290 * 16)
                p.drawPolyline(QPolygonF([QPointF(1, -3.4), QPointF(6.6, -3.4), QPointF(6.6, -9)]))
            elif self.kind == "pin":
                if not self.isChecked():
                    p.rotate(38)
                p.drawLine(-4, -7, 4, -7)
                p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in
                                          [(-3, -7), (-3, -1), (-6, 3), (6, 3), (3, -1), (3, -7)]]))
                p.drawLine(0, 3, 0, 8)
            elif self.kind == "more":
                p.setPen(pen(color, 3.2))
                for x in (-6, 0, 6):
                    p.drawPoint(x, 0)
            else:
                p.drawLine(-6, 0, 6, 0)
            p.resetTransform()
        if self.hasFocus():
            p.setPen(pen(BLUE))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(bg, 8, 8)


class Top(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(59)
        self.mode = Button("mode", "Toggle percentage used or left", 100)
        self.mode.setCheckable(True)
        self.refresh = Button("refresh", "Check Codex and reload Claude usage (Ctrl+R)")
        self.pin = Button("pin", "Keep the widget on top")
        self.pin.setCheckable(True)
        self.more = Button("more", "Options and accounts")
        self.minimize_button = Button("minimize", "Minimize to taskbar (Esc)")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 11, 0)
        row.setSpacing(1)
        row.addStretch()
        row.addWidget(self.mode)
        row.addSpacing(6)
        for item in [self.refresh, self.pin, self.more, self.minimize_button]:
            row.addWidget(item)

    def paintEvent(self, event) -> None:
        p = paint(self)
        mark(p, PAD, 18, 22)
        label(p, "Usage", PAD + 30, 29, 82, font(21, QFont.Bold, True))
        p.fillRect(1, self.height() - 1, self.width() - 2, 1, QColor(LINE))


class Section(QWidget):
    def __init__(self, provider: str, first: bool) -> None:
        super().__init__()
        self.provider = provider
        self.first = first
        self.setFixedHeight(43 if first else 49)
        self.setAccessibleName(provider)

    def paintEvent(self, event) -> None:
        p = paint(self)
        w = self.width()
        if not self.first:
            p.fillRect(PAD, 4, w - 2 * PAD, 1, QColor(LINE))
        mid = self.height() - 18
        p.save()
        p.translate(PAD + 11, mid)
        if self.provider == "Claude":
            p.setPen(pen(CORAL, 2.85))
            for i, length in enumerate((9, 10, 8, 10, 9, 10, 8, 10, 9, 10, 8, 10)):
                p.drawLine(0, 0, 0, -length)
                p.rotate(30)
        else:
            box(p, QRectF(-11, -10, 22, 20), MINT, 6)
            p.setPen(pen(BG, 2))
            p.drawPolyline(QPolygonF([QPointF(-5, -4), QPointF(-1, 0), QPointF(-5, 4)]))
            p.drawLine(1, 4, 6, 4)
        p.restore()
        label(p, self.provider, PAD + 31, mid, 158, font(17, QFont.Bold, True))
        label(p, "Resets in", w - PAD - 90, mid + 1, 90, font(12, QFont.DemiBold), SUB, Qt.AlignRight)


def meter(p: QPainter, x: float, y: float, span: float, pct: float, color: str) -> None:
    ticks = 30
    step = span / ticks
    fill = pct * ticks / 100
    for i in range(ticks):
        a, b = round(i * step), round((i + 1) * step) - 2
        rect = QRectF(x + a, y - 4, b - a, 8)
        box(p, rect, TRACK, 1.4)
        if fill > i:
            rect.setWidth(max(1.5, rect.width() * min(1, fill - i)))
            box(p, rect, color, 1.4)


class Row(QAbstractButton):
    def __init__(self, item: Account, name: str, active: bool, remaining: bool) -> None:
        super().__init__()
        self.item = item
        self.name = name
        self.active = active
        self.remaining = remaining
        details = sum(22 for win in item.windows if win.used == 100 and win.reset)
        self.show_pace = active and any(w.reset and w.minutes and 0 < w.used < 100
                                        for w in item.windows)
        if self.show_pace:
            details += 23
        self.setFixedHeight(40 + max(1, len(item.windows)) * 25 + details)
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda _: self.click())
        self.update_details()

    def update_details(self) -> None:
        a = self.item
        now = time.time()
        lines = [f"{a.provider}   {a.name}"]
        if a.updated:
            lines.append(f"{a.source}   {exact(a.updated)}")
        if not self.active:
            lines.append("Saved reading. Switch back to get a fresh percentage.")
        estimates = a.forecasts(now) if self.show_pace else []
        self.outlook = ""
        self.outlook_color = SUB
        if estimates:
            first = estimates[0]
            self.outlook = forecast_text(first, now)
            self.outlook_color = GOLD if first.hit_at else MINT
        elif self.show_pace and any(not w.expired(a.updated, now) for w in a.windows):
            self.outlook = "Refresh for an estimate" if now - a.updated > 3600 else "Measuring your pace"
        for win in a.windows:
            reset = f"Resets {exact(win.reset)}" if win.reset else "Reset time unavailable"
            expired = win.expired(a.updated, now)
            if expired and win.reset:
                reset = f"Reset time passed on {exact(win.reset)}"
            val = "Reading expired" if expired else win.display(False) + " used"
            lines.append(f"{win.label}   {val}    {reset}")
            for estimate in estimates:
                if estimate.label == win.label:
                    basis = (f"last {countdown(estimate.span)}" if estimate.recent
                             else "average since the window began")
                    lines.append(f"    {forecast_text(estimate, now)} ({basis})")
        self.setAccessibleName(". ".join(lines))
        self.setToolTip("\n".join(lines + ["Click for account options."]))
        self.update()

    def enterEvent(self, event) -> None:
        self.update()

    def leaveEvent(self, event) -> None:
        self.update()

    def paintEvent(self, event) -> None:
        p = paint(self)
        w = self.width()
        now = time.time()
        a = self.item
        if self.underMouse() or self.hasFocus():
            box(p, QRectF(10, 1, w - 20, self.height() - 2), HOVER, 8)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(pen(BLUE, 1))
            p.drawRoundedRect(QRectF(10, 1, w - 20, self.height() - 2), 8, 8)
        if a.updated:
            seconds = max(0, now - a.updated)
            recent = self.active and seconds <= 360
            age_text = age(seconds)
            if not self.active:
                age_text = "Saved " + age_text
        else:
            age_text, recent = "Waiting", False
        badge_font = font(12)
        age_width = QFontMetrics(badge_font).horizontalAdvance(age_text) + 3
        right = w - PAD - age_width
        label(p, age_text, right, 15, age_width, badge_font, SUB, Qt.AlignRight)
        if recent:
            box(p, QRectF(right - 10, 13, 6, 6), MINT, 3)
        title_font = font(14, QFont.DemiBold)
        badge = (QFontMetrics(badge_font).horizontalAdvance(a.plan) + 14 if a.plan else 0)
        name_width = min(QFontMetrics(title_font).horizontalAdvance(self.name) + 3,
                         right - PAD - 21 - badge)
        label(p, self.name, PAD, 15, name_width, title_font)
        if a.plan:
            x = PAD + name_width + 5
            box(p, QRectF(x, 7, badge, 18), LINE, 5)
            label(p, a.plan, x, 15, badge, badge_font, SUB, Qt.AlignCenter)
        if not a.windows:
            label(p, "Run /usage or open Usage in Claude Desktop", PAD, 41, w - 2 * PAD, font(13), SUB)
        y = 41
        for win in a.windows:
            color = CORAL if a.provider == "Claude" else MINT
            if win.used >= 90:
                color = RED
            elif win.used >= 75:
                color = GOLD
            expired = win.expired(a.updated, now)
            num_right = w - PAD - 80
            label(p, win.label, PAD, y, 66, font(13), SUB)
            if expired:
                label(p, "Needs refresh", PAD + 68, y, 121, font(12), SUB)
            else:
                pct = (100 - win.used) if self.remaining else win.used
                meter(p, PAD + 67, y + .5, num_right - PAD - 122, pct, color)
            label(p, "–" if expired else win.display(self.remaining),
                  num_right - 59, y, 59, font(16, QFont.Bold, True),
                  SUB if expired else (color if win.used >= 75 else TEXT), Qt.AlignRight)
            until = countdown(win.reset - now) if win.reset and not expired else "–"
            label(p, until, w - PAD - 72, y, 72, font(13), SUB, Qt.AlignRight)
            if win.used == 100 and win.reset:
                y += 22
                p.setBrush(Qt.NoBrush)
                p.setPen(pen(SUB, 1.25))
                p.drawEllipse(QPointF(PAD + 7, y + 1), 5.8, 5.8)
                p.drawPolyline(QPolygonF([QPointF(PAD + 7, y - 2), QPointF(PAD + 7, y + 1),
                                          QPointF(PAD + 10, y + 2.5)]))
                prefix = "Reset time was" if expired else "Resets"
                label(p, f"{prefix} {exact(win.reset)}", PAD + 21, y, w - 2 * PAD - 21,
                      font(13), SUB if expired else TEXT)
            y += 25
        if self.outlook:
            p.setBrush(Qt.NoBrush)
            p.setPen(pen(self.outlook_color, 1.5))
            p.drawPolyline(QPolygonF([QPointF(PAD + x, y + dy) for x, dy in
                                      [(0, 3), (5, -2), (9, 1), (15, -5)]]))
            p.drawPolyline(QPolygonF([QPointF(PAD + x, y + dy) for x, dy in
                                      [(10, -5), (15, -5), (15, 0)]]))
            label(p, self.outlook, PAD + 22, y - 1, w - 2 * PAD - 22,
                  font(13, QFont.DemiBold), self.outlook_color)
