# -*- coding: utf-8 -*-
"""
MOOC 助手 - 极简现代 GUI（无边框圆角窗口）
==========================================
技术栈：Python + PySide6（Qt6）
底部三个 Tab：功能 / API Key / 运行控制台
所有功能默认关闭；全部动画参数：
  - Tab 切换：左右滑动 + 淡入淡出（OutCubic 300~340ms）
  - 底部导航选中：图标/文字平滑变色（OutCubic 300ms）
  - 教程折叠：maximumHeight 高度过渡（OutCubic 320ms）
  - Switch：滑块 OutBack 弹簧阻尼（300ms）+ 轨道平滑变色（240ms）
  - 输入框：聚焦边框高亮动画（OutCubic 240ms）
  - 按钮：按压缩放（200ms）+ 水波纹（~500ms）
  - 终端日志：平滑滚动到底（OutCubic 300ms）
  - 启动/停止：状态指示灯平滑变色（400ms）
底层复用 mooc_web.py 的全部功能（弹题作答、讨论、倍速伪时长等）。
"""
import json
import math
import os
import queue
import shutil
import sys
import threading
import time
import urllib.request

from PySide6.QtCore import (Qt, QTimer, QEasingCurve, QPropertyAnimation,
                            QParallelAnimationGroup, QVariantAnimation,
                            QPoint, QPointF, QRectF, QEvent, Signal)
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QIcon
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QPlainTextEdit,
                               QFrame, QDialog,
                               QSizePolicy, QScrollArea)


# ------------------------------------------------------------------ 运行目录
def resource_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)      # 打包后 = exe 所在目录
    return os.path.dirname(os.path.abspath(__file__))


BASE = resource_dir()
if getattr(sys, "frozen", False):
    # 每次启动：mooc_web.py / icon.ico 强制覆盖（代码与图标，保证和 exe 版本一致）；
    # config.json 只在不存在时解压（用户配置，不覆盖）
    for _name, _force in (("mooc_web.py", True), ("icon.ico", True), ("config.json", False)):
        _src = os.path.join(sys._MEIPASS, _name)
        _dst = os.path.join(BASE, _name)
        if os.path.exists(_src) and (_force or not os.path.exists(_dst)):
            try:
                shutil.copyfile(_src, _dst)
            except Exception:
                pass

sys.path.insert(0, BASE)
import mooc_web   # noqa: E402  （全部核心功能在这里）

# ------------------------------------------------------------------ 版本与公告
VERSION = "1.1.0"

# 每次更新/修 bug：把 VERSION 上调，并在 CHANGELOG 最前面加一条新版本说明
CHANGELOG = {
    "1.1.0": [
        "优化：讨论 / 文档「有些做了有些没做」的问题",
        "· 失败的条目会自动补做（最多 2 轮），不再单轮跳过",
        "· 扫描结束输出总结：成功 / 跳过 / 未完成数量 + 失败原因",
        "· 未完成的不会记入完成记录，下次开启会再次尝试",
    ],
    "1.0.1": [
        "修复：API Key 保存失败的问题",
        "· 配置文件带 BOM 时读取会报错（Unexpected UTF-8 BOM），现在已兼容",
        "· 用记事本等工具改过 config.json 也能正常保存",
    ],
    "1.0.0": [
        "正式版发布",
        "· 全新无边框圆角界面 + 丝滑过渡动画",
        "· 功能：视频弹题自动作答 / 超神自动做讨论 / 超神自动看文档 / 视频倍速（测试中）",
        "· 使用第一步：在「功能」页点「打开浏览器」按钮（由程序自动弹出浏览器）",
        "· 功能开关可先设置，点「打开浏览器」后自动生效",
        "· 修复：开关状态回传、边框级联、窗口关闭卡顿、图标缺失等问题",
    ],
}

ANN_SEEN_KEY = "last_seen_version"


def current_changelog_text():
    lines = CHANGELOG.get(VERSION, ["版本更新"])
    return "\n".join(lines)


# ------------------------------------------------------------------ 日志与命令管道
class QueueStream:
    """把 print 重定向到 GUI 日志队列。"""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        for line in str(s).splitlines():
            line = line.rstrip()
            if line:
                self.q.put(line)

    def flush(self):
        pass


class CmdStream:
    """代替 stdin：GUI 通过队列向底层脚本发命令（k/b/d/s/q）。"""

    def __init__(self, q):
        self.q = q

    def readline(self, *a, **k):
        while True:
            item = self.q.get()
            if isinstance(item, str) and item.startswith("cmd:"):
                return item[4:] + "\n"

    def read(self, *a, **k):
        return ""

    def flush(self):
        pass


LOG_Q = queue.Queue()
CMD_Q = queue.Queue()
sys.stdout = QueueStream(LOG_Q)
sys.stderr = QueueStream(LOG_Q)
sys.stdin = CmdStream(CMD_Q)


# ------------------------------------------------------------------ 主题色
ACCENT = QColor("#4F7CFF")
ACCENT_D = QColor("#3B63E0")
BG = QColor("#F4F6FB")
TEXT = QColor("#1F2430")
TEXT_S = QColor("#8A94A6")
LINE = QColor("#E4E8F0")
GREEN = QColor("#34C759")
GRAY = QColor("#B4BBC7")
RED = QColor("#FF3B30")


def lerp_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return QColor(int(c1.red() + (c2.red() - c1.red()) * t),
                  int(c1.green() + (c2.green() - c1.green()) * t),
                  int(c1.blue() + (c2.blue() - c1.blue()) * t),
                  int(c1.alpha() + (c2.alpha() - c1.alpha()) * t))


# ------------------------------------------------------------------ 动画栈（Tab 页面：左右滑动 + 淡入淡出）
class AnimatedStack(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages = []
        self.current = 0
        self._anim = None

    def add_page(self, w):
        w.setParent(self)
        w.hide()
        self.pages.append(w)

    def show_first(self):
        self.current = 0
        for i, w in enumerate(self.pages):
            if i == 0:
                w.show()
                w.move(0, 0)
                w.resize(self.size())
            else:
                w.hide()

    def resizeEvent(self, e):
        for w in self.pages:
            w.resize(self.size())
        super().resizeEvent(e)

    def show_page(self, index):
        if index == self.current or not (0 <= index < len(self.pages)):
            return
        if self._anim is not None:
            self._anim.stop()
        prev = self.current
        self.current = index
        old, new = self.pages[prev], self.pages[index]
        w = max(self.width(), 1)
        direction = 1 if index > prev else -1
        slide = int(w * 0.45)

        old.move(0, 0)
        old.show()
        new.show()
        new.raise_()
        new.move(direction * slide, 0)

        # 只做滑动（不加透明度动画）：透明度动画在透明窗口上每帧全窗口重绘，会卡顿
        a_old_pos = QPropertyAnimation(old, b"pos", self)
        a_old_pos.setDuration(300)
        a_old_pos.setEasingCurve(QEasingCurve.Type.OutCubic)
        a_old_pos.setStartValue(QPoint(0, 0))
        a_old_pos.setEndValue(QPoint(-direction * slide, 0))

        a_new_pos = QPropertyAnimation(new, b"pos", self)
        a_new_pos.setDuration(340)
        a_new_pos.setEasingCurve(QEasingCurve.Type.OutCubic)
        a_new_pos.setStartValue(QPoint(direction * slide, 0))
        a_new_pos.setEndValue(QPoint(0, 0))

        g = QParallelAnimationGroup(self)
        g.addAnimation(a_old_pos)
        g.addAnimation(a_new_pos)

        def finish():
            old.hide()
            new.move(0, 0)

        g.finished.connect(finish)
        self._anim = g
        g.start()


# ------------------------------------------------------------------ 底部导航按钮（选中平滑变色）
class NavButton(QWidget):
    clicked = Signal(int)

    def __init__(self, icon, text, index, parent=None):
        super().__init__(parent)
        self.icon = icon
        self.text = text
        self.index = index
        self.sel = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(300)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_sel)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(64)

    def set_selected(self, on):
        self._anim.stop()
        self._anim.setStartValue(self.sel)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _set_sel(self, v):
        self.sel = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = lerp_color(TEXT_S, ACCENT, self.sel)
        p.setPen(col)
        f = QFont("Microsoft YaHei UI", 9)
        p.setFont(f)
        p.drawText(QRectF(0, 5, self.width(), 24),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.icon)
        f2 = QFont("Microsoft YaHei UI", 9)
        f2.setWeight(QFont.Weight.Medium)
        p.setFont(f2)
        p.drawText(QRectF(0, 31, self.width(), 24),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, self.text)
        if self.sel > 0.01:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT.red(), ACCENT.green(), ACCENT.blue(), int(255 * self.sel)))
            bw = 20 + 20 * self.sel
            p.drawRoundedRect(QRectF(self.width() / 2 - bw / 2, self.height() - 4, bw, 3), 1.5, 1.5)

    def mouseReleaseEvent(self, e):
        self.clicked.emit(self.index)


# ------------------------------------------------------------------ Switch（弹簧阻尼滑块）
class Switch(QWidget):
    toggled = Signal(bool)

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.state_on = bool(checked)      # 目标状态（立即生效，不依赖动画）
        self.on = 1.0 if checked else 0.0  # 动画进度 0~1
        self._col = self.on
        self._pos_anim = QVariantAnimation(self)
        self._pos_anim.setDuration(300)
        self._pos_anim.setEasingCurve(QEasingCurve.Type.OutBack)   # 弹簧阻尼
        self._pos_anim.valueChanged.connect(self._set_on)
        self._col_anim = QVariantAnimation(self)
        self._col_anim.setDuration(240)
        self._col_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._col_anim.valueChanged.connect(self._set_col)
        self.setFixedSize(52, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def is_checked(self):
        return self.state_on

    def set_checked(self, c, animate=True):
        c = bool(c)
        if c == self.state_on and self.on in (0.0, 1.0):
            return
        self.state_on = c
        self._pos_anim.stop()
        self._col_anim.stop()
        self._pos_anim.setStartValue(self.on)
        self._pos_anim.setEndValue(1.0 if c else 0.0)
        self._col_anim.setStartValue(self._col)
        self._col_anim.setEndValue(1.0 if c else 0.0)
        if animate:
            self._pos_anim.start()
            self._col_anim.start()
        else:
            self.on = 1.0 if c else 0.0
            self._col = self.on
            self.update()

    def _set_on(self, v):
        self.on = v
        self.update()

    def _set_col(self, v):
        self._col = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.35)
        track = lerp_color(QColor("#D8DEE9"), ACCENT, self._col)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(1, 4, 50, 22), 11, 11)
        x = 3 + (50 - 24) * self.on
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(x, 2, 24, 24))

    def mouseReleaseEvent(self, e):
        new_state = not self.state_on
        self.set_checked(new_state)
        self.toggled.emit(new_state)


# ------------------------------------------------------------------ 折叠面板（高度过渡动画）
class CollapseSection(QWidget):
    def __init__(self, title, content_widget, parent=None):
        super().__init__(parent)
        self.title = title
        self._expanded = False
        self.on_toggle = None   # 展开/折叠后回调（用于自动滚动到可见区域）
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._head_btn = QPushButton(title + "  ▾")
        self._head_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._head_btn.setFixedHeight(44)
        self._head_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; text-align: left;"
            " padding-left: 16px; color: #1F2430; font-size: 14px; font-weight: 600; }")
        self._head_btn.clicked.connect(self.toggle)

        self._body = QWidget()
        self._body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        b = QVBoxLayout(self._body)
        b.setContentsMargins(16, 4, 16, 14)
        b.addWidget(content_widget)
        self._body.setMaximumHeight(0)

        self._anim = QPropertyAnimation(self._body, b"maximumHeight", self)
        self._anim.setDuration(320)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        lay.addWidget(self._head_btn)
        lay.addWidget(self._body)

    def toggle(self):
        self._anim.stop()
        self._expanded = not self._expanded
        target = max(self._body.layout().sizeHint().height(), 80) if self._expanded else 0
        self._anim.setStartValue(self._body.maximumHeight())
        self._anim.setEndValue(target)
        self._anim.start()
        self._head_btn.setText(self.title + ("  ▴" if self._expanded else "  ▾"))
        if self.on_toggle:
            try:
                self.on_toggle(self._expanded)
            except Exception:
                pass


# ------------------------------------------------------------------ 输入框（聚焦边框高亮动画）
class AnimatedInput(QWidget):
    def __init__(self, placeholder="", parent=None):
        super().__init__(parent)
        self._focus = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_focus)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setStyleSheet(
            "QLineEdit { background: transparent; border: none; color: #1F2430; font-size: 13px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.addWidget(self.edit)
        self.setFixedHeight(48)
        self.edit.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if obj is self.edit and ev.type() == QEvent.Type.FocusIn:
            self._animate(1.0)
        elif obj is self.edit and ev.type() == QEvent.Type.FocusOut:
            self._animate(0.0)
        return super().eventFilter(obj, ev)

    def _animate(self, target):
        self._anim.stop()
        self._anim.setStartValue(self._focus)
        self._anim.setEndValue(target)
        self._anim.start()

    def _set_focus(self, v):
        self._focus = v
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = lerp_color(LINE, ACCENT, self._focus)
        p.setPen(QPen(col, 2 if self._focus > 0.05 else 1.4))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 12, 12)

    def text(self):
        return self.edit.text()

    def set_text(self, t):
        self.edit.setText(t)


# ------------------------------------------------------------------ 确认弹窗（无边框圆角）
class ConfirmDialog(QDialog):
    def __init__(self, title, message, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setFixedWidth(430)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("dlgCard")
        card.setStyleSheet("#dlgCard { background: #FFFFFF; border-radius: 16px; }")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        t = QLabel(title)
        t.setStyleSheet("color: #1F2430; font-size: 16px; font-weight: 700;")
        lay.addWidget(t)
        m = QLabel(message)
        m.setWordWrap(True)
        m.setStyleSheet("color: #5A6474; font-size: 12.5px;")
        lay.addWidget(m)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_cancel = RippleButton("取 消")
        self.btn_ok = RippleButton("确 定", accent=True)
        self.btn_cancel.setFixedWidth(104)
        self.btn_ok.setFixedWidth(104)
        btns.addWidget(self.btn_cancel)
        btns.addWidget(self.btn_ok)
        lay.addLayout(btns)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self.accept)

    @staticmethod
    def ask(title, message, parent=None):
        dlg = ConfirmDialog(title, message, parent)
        return dlg.exec() == QDialog.DialogCode.Accepted


# ------------------------------------------------------------------ 公告弹窗（无边框圆角）
class AnnounceDialog(QDialog):
    def __init__(self, title, message, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setFixedWidth(480)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("dlgCard")
        card.setStyleSheet("#dlgCard { background: #FFFFFF; border-radius: 16px; }")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(12)
        t = QLabel(title)
        t.setStyleSheet("color: #1F2430; font-size: 17px; font-weight: 700;")
        lay.addWidget(t)
        m = QLabel(message)
        m.setWordWrap(True)
        m.setStyleSheet("color: #5A6474; font-size: 12.5px;")
        lay.addWidget(m)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_ok = RippleButton("知道了", accent=True)
        self.btn_ok.setFixedWidth(140)
        btns.addWidget(self.btn_ok)
        lay.addLayout(btns)
        self.btn_ok.clicked.connect(self.accept)


def show_announcement(win):
    """新版本首次打开时弹出公告；看过当前版本就不再弹。"""
    cfg_path = os.path.join(BASE, "config.json")
    seen = None
    try:
        if os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            seen = data.get(ANN_SEEN_KEY)
    except Exception:
        pass
    if seen == VERSION:
        return
    dlg = AnnounceDialog("🎉 更新公告 v" + VERSION, current_changelog_text(), win)
    dlg.exec()
    try:
        data = {}
        if os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        data[ANN_SEEN_KEY] = VERSION
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ------------------------------------------------------------------ 波纹按钮（缩放 + 水波纹）
class RippleButton(QPushButton):
    def __init__(self, text, accent=False, parent=None):
        super().__init__(text, parent)
        self.accent = accent
        self.press = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_press)
        self._ripple = {"t": 1.0, "x": 0, "y": 0}
        self._rt = QTimer(self)
        self._rt.setInterval(16)
        self._rt.timeout.connect(self._tick)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(40)

    def _set_press(self, v):
        self.press = v
        self.update()

    def mousePressEvent(self, e):
        pos = e.position()
        self._ripple = {"t": 0.0, "x": pos.x(), "y": pos.y()}
        self._rt.start()
        self._anim.stop()
        self._anim.setStartValue(self.press)
        self._anim.setEndValue(1.0)
        self._anim.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self.press)
        self._anim.setEndValue(0.0)
        self._anim.start()
        super().mouseReleaseEvent(e)

    def _tick(self):
        self._ripple["t"] += 0.045
        if self._ripple["t"] >= 1.0:
            self._rt.stop()
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = 1.0 - 0.035 * self.press      # 按压缩放
        cx, cy = self.width() / 2, self.height() / 2
        p.translate(cx, cy)
        p.scale(s, s)
        p.translate(-cx, -cy)
        if self.accent:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(lerp_color(ACCENT, ACCENT_D, self.press))
            p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 10, 10)
            p.setPen(QColor("#FFFFFF"))
        else:
            p.setBrush(lerp_color(QColor("#FFFFFF"), QColor("#EDF1F8"), self.press))
            p.setPen(QPen(lerp_color(LINE, ACCENT, self.press), 1.5))
            p.drawRoundedRect(QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5), 10, 10)
            p.setPen(lerp_color(TEXT, ACCENT, self.press))
        f = QFont("Microsoft YaHei UI", 10)
        f.setWeight(QFont.Weight.DemiBold if self.accent else QFont.Weight.Medium)
        p.setFont(f)
        p.drawText(QRectF(0, 0, self.width(), self.height()),
                   Qt.AlignmentFlag.AlignCenter, self.text())
        if self._ripple["t"] < 1.0:
            t = self._ripple["t"]
            r = t * max(self.width(), self.height()) * 0.9
            a = (1 - t) * 0.26
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(a * 255)) if self.accent
                       else QColor(79, 124, 255, int(a * 255)))
            p.drawEllipse(QPointF(self._ripple["x"], self._ripple["y"]), r, r)


# ------------------------------------------------------------------ 状态指示灯（平滑变色 + 呼吸）
class StatusDot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.col = 0.0
        self._running = False
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(400)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_col)
        self._pulse = QTimer(self)
        self._pulse.setInterval(60)
        self._pulse.timeout.connect(self._tick)
        self.setFixedSize(18, 18)

    def set_running(self, on):
        self._running = on
        self._anim.stop()
        self._anim.setStartValue(self.col)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()
        if on:
            self._pulse.start()
        else:
            self._pulse.stop()

    def _set_col(self, v):
        self.col = v
        self.update()

    def _tick(self):
        self._phase += 0.14
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = lerp_color(GRAY, GREEN, self.col)
        if self._running:
            glow = 0.5 + 0.5 * abs(math.sin(self._phase))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(base.red(), base.green(), base.blue(), int(70 * glow)))
            p.drawEllipse(QRectF(1, 1, 16, 16))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base)
        p.drawEllipse(QRectF(3.5, 3.5, 11, 11))


# ------------------------------------------------------------------ 动态变色文字
class AnimatedLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._c = TEXT_S
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(320)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_c)

    def set_color_animated(self, color):
        self._anim.stop()
        self._anim.setStartValue(self._c)
        self._anim.setEndValue(color)
        self._anim.start()

    def _set_c(self, v):
        self._c = v
        self.setStyleSheet("color: {};".format(v.name()))


# ------------------------------------------------------------------ Tab 1：功能页
class FeaturesPage(QWidget):
    cmd_request = Signal(str)       # 底层命令 k / d / b / s
    start_stop = Signal(bool)       # 打开浏览器开关

    SCROLL_QSS = """
        QScrollArea { background: transparent; border: none; }
        QScrollArea > QWidget > QWidget { background: transparent; }
        QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
        QScrollBar::handle:vertical { background: #C9D2E0; border-radius: 4px; min-height: 30px; }
        QScrollBar::handle:vertical:hover { background: #A9B6CC; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(self.SCROLL_QSS)
        outer.addWidget(self.scroll)

        inner = QWidget()
        inner.setObjectName("scrollInner")
        inner.setStyleSheet("#scrollInner { background: transparent; }")
        self.scroll.setWidget(inner)

        root = QVBoxLayout(inner)
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(14)

        # —— 教程折叠区 ——
        tut = QLabel(
            "<b>使用步骤</b><br>"
            "1. 在「API Key」页填写并保存 DeepSeek API Key（测试连接通过即可）<br>"
            "2. <b>在「功能」页点「打开浏览器」按钮</b>——浏览器由程序自动弹出（不是自己开浏览器），弹出可能稍慢，请等待几秒<br>"
            "3. 按需打开功能开关：<b>视频弹题自动作答</b> / <b>超神自动做讨论</b> / <b>超神自动看文档</b> / <b>视频倍速</b><br>"
            "4. 开关可先设置，点「打开浏览器」后自动生效；日志在「运行控制台」页实时显示<br>"
            "5. 讨论与看文档功能需要在<b>课件页面</b>开启；倍速功能<b>还在测试中</b>，学习时长可能隔天结算")
        tut.setWordWrap(True)
        tut.setStyleSheet("color: #5A6474; font-size: 12.5px;")
        self.tut_card = QFrame()
        self.tut_card.setObjectName("tutCard")
        self.tut_card.setStyleSheet("#tutCard { background: #FFFFFF; border-radius: 14px; }")
        self.collapse = CollapseSection("📖  使用教程说明", tut)
        c_lay = QVBoxLayout(self.tut_card)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.addWidget(self.collapse)
        # 展开后自动滚动，保证教程内容可见
        self.collapse.on_toggle = lambda on: QTimer.singleShot(
            60, lambda: self.scroll.ensureWidgetVisible(self.collapse, 0, 12))
        root.addWidget(self.tut_card)

        # —— 功能开关 ——
        root.addWidget(self._section_label("功能开关（全部默认关闭）"))

        self.sw_quiz = Switch(False)
        self.sw_discuss = Switch(False)
        self.sw_doc = Switch(False)
        self.sw_speed = Switch(False)

        # 打开浏览器：按钮（点击启动 / 再点关闭）
        brow = QFrame()
        brow.setObjectName("browCard")
        brow.setStyleSheet("#browCard { background: #FFFFFF; border-radius: 14px; }")
        blay = QHBoxLayout(brow)
        blay.setContentsMargins(16, 12, 16, 12)
        blay.setSpacing(12)
        bic = QLabel("🌐")
        bic.setStyleSheet("font-size: 20px;")
        blay.addWidget(bic)
        bbox = QVBoxLayout()
        bbox.setSpacing(2)
        bt = QLabel("打开浏览器")
        bt.setStyleSheet("color: #1F2430; font-size: 13.5px; font-weight: 600;")
        bbox.addWidget(bt)
        bsub = QLabel("启动底层程序并弹出专用浏览器（登录状态已保存）；再点一次关闭。"
                      "⚠ 浏览器打开可能有点慢，请耐心等待几秒")
        bsub.setWordWrap(True)
        bsub.setStyleSheet("color: #8A94A6; font-size: 11.5px;")
        bbox.addWidget(bsub)
        blay.addLayout(bbox, 1)
        self.btn_browser = RippleButton("🌐  打开浏览器", accent=True)
        self.btn_browser.setFixedSize(150, 46)
        blay.addWidget(self.btn_browser, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(brow)

        root.addWidget(self._row("✅", "视频弹题自动作答", "视频中途弹题自动识别、作答、提交、继续播放（含答错学习）", self.sw_quiz))
        root.addWidget(self._row("💬", "超神自动做讨论", "课件讨论区自动回复：逐章扫描、防重复。⚠ 需要在课件页面开启该功能", self.sw_discuss))
        root.addWidget(self._row("📄", "超神自动看文档", "逐章扫描课件文档，点进去再退出即算完成。⚠ 需要在课件页面开启该功能", self.sw_doc))
        self.sw_speed.setEnabled(False)
        root.addWidget(self._row("⚡", "视频倍速 + 伪造学习时长",
                                 "x10 倍速静音播放，学习时长按倍速放大上报。需先开启「视频弹题自动作答」才能使用", self.sw_speed,
                                 badge="还在测试中"))
        root.addWidget(self._row_button("🔍", "立即扫描讨论区", "手动触发一次课件区讨论扫描", self._on_scan))

        self.hint = AnimatedLabel("提示：开关可先设置，点「打开浏览器」启动后自动生效")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        root.addStretch(1)

        self.btn_browser.clicked.connect(self._on_browser_click)
        self.sw_quiz.toggled.connect(self._on_quiz_toggle)
        self.sw_discuss.toggled.connect(lambda on: self._emit_feature("d", self.sw_discuss, on))
        self.sw_doc.toggled.connect(lambda on: self._emit_feature("n", self.sw_doc, on))
        self.sw_speed.toggled.connect(self._on_speed)

        self._running_ref = lambda: False

    def set_running_ref(self, fn):
        self._running_ref = fn

    def _section_label(self, text):
        lab = QLabel(text)
        lab.setStyleSheet("color: #8A94A6; font-size: 12px; font-weight: 600;")
        return lab

    def _row(self, icon, title, subtitle, switch, badge=None):
        card = QFrame()
        card.setObjectName("rowCard")
        card.setStyleSheet("#rowCard { background: #FFFFFF; border-radius: 14px; }")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(12)
        ic = QLabel(icon)
        ic.setStyleSheet("font-size: 20px;")
        lay.addWidget(ic)
        tbox = QVBoxLayout()
        tbox.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("color: #1F2430; font-size: 13.5px; font-weight: 600;")
        tbox.addWidget(t)
        sub = QLabel(subtitle)
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #8A94A6; font-size: 11.5px;")
        tbox.addWidget(sub)
        if badge:
            b = QLabel(" " + badge + " ")
            b.setStyleSheet("background: #FFF4E0; color: #E8960C; border-radius: 8px;"
                            " font-size: 10.5px; font-weight: 600; padding: 2px 4px;")
            tbox.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addLayout(tbox, 1)
        lay.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
        return card

    def _row_button(self, icon, title, subtitle, on_click):
        card = QFrame()
        card.setObjectName("rowCard")
        card.setStyleSheet("#rowCard { background: #FFFFFF; border-radius: 14px; }")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(12)
        ic = QLabel(icon)
        ic.setStyleSheet("font-size: 20px;")
        lay.addWidget(ic)
        tbox = QVBoxLayout()
        tbox.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("color: #1F2430; font-size: 13.5px; font-weight: 600;")
        tbox.addWidget(t)
        sub = QLabel(subtitle)
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #8A94A6; font-size: 11.5px;")
        tbox.addWidget(sub)
        lay.addLayout(tbox, 1)
        btn = RippleButton("立即扫描")
        btn.setFixedWidth(110)
        btn.clicked.connect(on_click)
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
        return card

    def _warn(self, msg):
        self.hint.setText(msg)
        self.hint.set_color_animated(RED)
        QTimer.singleShot(1600, lambda: self.hint.set_color_animated(TEXT_S))

    def _on_browser_click(self):
        if self._running_ref():
            self.start_stop.emit(False)
        else:
            self.start_stop.emit(True)

    def set_browser_state(self, running):
        self.btn_browser.setText("⏹  关闭浏览器" if running else "🌐  打开浏览器")
        self.btn_browser.accent = not running
        self.btn_browser.update()

    def _emit_feature(self, cmd, switch, on):
        # 允许先设置开关：命令排队，启动后依次生效
        self.cmd_request.emit(cmd)

    def _on_quiz_toggle(self, on):
        if not on and self.sw_speed.is_checked():
            # 弹题关闭时，倍速一并不开
            self.sw_speed.set_checked(False)
            self.cmd_request.emit("b")
        self.sw_speed.setEnabled(on)
        self.cmd_request.emit("k")

    def _on_speed(self, on):
        if on:
            if not self.sw_quiz.is_checked():
                self.sw_speed.set_checked(False)
                self._warn("请先开启「视频弹题自动作答」，倍速才能使用")
                return
            ok = ConfirmDialog.ask(
                "确认开启视频倍速？",
                "开启后视频将以 10 倍速播放，并向上报接口放大学习时长。\n"
                "该行为可能违反课程平台规则，由此产生的一切后果由使用者自行承担，"
                "制作方不承担任何责任。\n\n确定要开启吗？",
                self.window(),
            )
            if not ok:
                self.sw_speed.set_checked(False)
                return
        self.cmd_request.emit("b")

    def _on_scan(self):
        self.cmd_request.emit("s")

    def reset_switches(self):
        self.sw_quiz.set_checked(False)
        self.sw_discuss.set_checked(False)
        self.sw_doc.set_checked(False)
        self.sw_speed.set_checked(False)
        self.sw_speed.setEnabled(False)
        self.set_browser_state(False)


# ------------------------------------------------------------------ Tab 2：API Key 页
class ApiPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 26, 24, 16)
        root.setSpacing(14)

        title = QLabel("API Key 配置")
        title.setStyleSheet("font-size: 19px; font-weight: 700; color: #1F2430;")
        root.addWidget(title)

        tip = QLabel("填写你的 DeepSeek API Key，保存后立即生效；配置保存在本目录 config.json，下次打开自动填入。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #8A94A6; font-size: 12.5px;")
        root.addWidget(tip)

        self.input = AnimatedInput("sk-...")
        root.addWidget(self.input)

        sub = QLabel("接口：{}｜模型：{}".format(
            (mooc_web.CFG.get("base_url") or "https://api.deepseek.com").rstrip("/") + "/chat/completions",
            mooc_web.CFG.get("model") or "deepseek-chat"))
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #B0B8C6; font-size: 11px;")
        root.addWidget(sub)

        btns = QHBoxLayout()
        btns.setSpacing(12)
        self.btn_save = RippleButton("保 存", accent=True)
        self.btn_test = RippleButton("测试连接")
        self.btn_save.setFixedWidth(140)
        self.btn_test.setFixedWidth(140)
        btns.addWidget(self.btn_save)
        btns.addWidget(self.btn_test)
        btns.addStretch(1)
        root.addLayout(btns)

        self.status = AnimatedLabel("")
        self.status.setStyleSheet("font-size: 12.5px;")
        root.addWidget(self.status)
        root.addStretch(1)

        self.input.set_text(mooc_web.CFG.get("api_key", ""))
        self.btn_save.clicked.connect(self._save)
        self.btn_test.clicked.connect(self._test)

    def _save(self):
        key = self.input.text().strip()
        cfg_path = os.path.join(BASE, "config.json")
        try:
            data = {}
            if os.path.exists(cfg_path):
                with open(cfg_path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
            data["api_key"] = key
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            mooc_web.CFG["api_key"] = key
            self.status.setText("已保存 ✓（下次打开自动填入）")
            self.status.set_color_animated(GREEN)
        except Exception as e:
            self.status.setText("保存失败：{}".format(e))
            self.status.set_color_animated(RED)

    def _test(self):
        self.status.setText("正在测试连接…")
        self.status.set_color_animated(ACCENT)
        key = self.input.text().strip()

        def work():
            try:
                cfg = mooc_web.CFG
                url = (cfg.get("base_url") or "https://api.deepseek.com").rstrip("/") + "/chat/completions"
                payload = {"model": cfg.get("model") or "deepseek-chat",
                           "messages": [{"role": "user", "content": "你好"}],
                           "max_tokens": 1, "temperature": 0}
                req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                             headers={"Content-Type": "application/json",
                                                      "Authorization": "Bearer " + key})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if "choices" in data:
                    return True, "连接成功 ✓（Key 有效）"
                return False, "连接失败：响应异常"
            except Exception as e:
                return False, "连接失败：{}".format(str(e)[:120])

        def done(ret):
            ok, msg = ret
            self.status.setText(msg)
            self.status.set_color_animated(GREEN if ok else RED)

        t = threading.Thread(target=lambda: done(work()), daemon=True)
        t.start()


# ------------------------------------------------------------------ Tab 3：运行控制台
class ConsolePage(QWidget):
    stop_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 16)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.dot = StatusDot()
        head.addWidget(self.dot)
        self.state = AnimatedLabel("未启动")
        self.state.setStyleSheet("font-size: 14px; font-weight: 600;")
        head.addWidget(self.state)
        head.addStretch(1)
        tip = QLabel("在「功能」页点「打开浏览器」启动")
        tip.setStyleSheet("color: #B0B8C6; font-size: 11.5px;")
        head.addWidget(tip)
        self.btn_stop = RippleButton("■  停止")
        self.btn_stop.setFixedWidth(110)
        head.addWidget(self.btn_stop)
        root.addLayout(head)

        self.term = QPlainTextEdit()
        self.term.setReadOnly(True)
        self.term.setMaximumBlockCount(2000)
        self.term.setStyleSheet(
            "QPlainTextEdit { background: #0E1218; color: #3DE07A; border-radius: 14px;"
            " font-family: Consolas, 'Courier New', monospace; font-size: 12.5px; padding: 10px; }")
        root.addWidget(self.term, 1)

        self._scroll_anim = QPropertyAnimation(self.term.verticalScrollBar(), b"value", self)
        self._scroll_anim.setDuration(300)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.btn_stop.clicked.connect(self.stop_clicked.emit)

    def set_status(self, running):
        self.dot.set_running(running)
        self.state.setText("运行中" if running else "未启动")
        self.state.set_color_animated(GREEN if running else TEXT_S)

    def append_lines(self, lines):
        sb = self.term.verticalScrollBar()
        for line in lines:
            self.term.appendPlainText(line)
        # 平滑滚动到底部
        self._scroll_anim.stop()
        self._scroll_anim.setStartValue(sb.value())
        self._scroll_anim.setEndValue(sb.maximum())
        self._scroll_anim.start()


# ------------------------------------------------------------------ 主窗口
class MainWindow(QWidget):
    def __init__(self):
        super().__init__(None)
        self.setWindowTitle("MOOC 助手")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(920, 660)

        self.running = False
        self._thread = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)   # 阴影留白

        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setStyleSheet("#card { background: #F4F6FB; border-radius: 18px; }")
        outer.addWidget(self.card)

        root = QVBoxLayout(self.card)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._title_bar())

        self.stack = AnimatedStack()
        root.addWidget(self.stack, 1)

        root.addWidget(self._nav_bar())

        self.features = FeaturesPage()
        self.api = ApiPage()
        self.console = ConsolePage()
        self.stack.add_page(self.features)
        self.stack.add_page(self.api)
        self.stack.add_page(self.console)
        self.stack.show_first()

        self.features.set_running_ref(lambda: self.running)
        self.features.cmd_request.connect(lambda c: self.send_cmd(c))
        self.features.start_stop.connect(lambda on: self.start_program() if on else self.stop_program())
        self.console.stop_clicked.connect(self.stop_program)

        self._navs = []
        for i, btn in enumerate(self._navs_all()):
            btn.clicked.connect(self._on_nav)
            self._navs.append(btn)
        self._navs[0].set_selected(True)

        # 日志流式输出（打字机节奏：每 80ms 追加几行）
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(80)
        self._log_timer.timeout.connect(self._drain_log)
        self._log_timer.start()

        # 线程状态监视（0.8s 一次，降低空转开销）
        self._watch = QTimer(self)
        self._watch.setInterval(800)
        self._watch.timeout.connect(self._watch_thread)
        self._watch.start()

        self._quitting = False
        self._quit_t0 = 0.0

    # ---- 窗口柔和阴影（手绘，无高斯模糊，性能好）----
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(16, 16, -16, -16)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(8, 0, -1):
            p.setBrush(QColor(0, 0, 0, 6))
            p.drawRoundedRect(r.adjusted(-i, -i + 2, i, i + 2), 18 + i, 18 + i)

    # ---- 标题栏 ----
    def _title_bar(self):
        bar = _TitleBar(self)
        return bar

    def _bar_btn(self, text, slot):
        b = QPushButton(text)
        b.setFixedSize(30, 30)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 15px;"
            " color: #5A6474; font-size: 15px; }"
            "QPushButton:hover { background: #E8ECF4; }")
        b.clicked.connect(slot)
        return b

    def _nav_bar(self):
        bar = QFrame()
        bar.setObjectName("navBar")
        bar.setStyleSheet("#navBar { background: #FFFFFF; border-top-left-radius: 18px;"
                          " border-top-right-radius: 18px; }")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(0)
        self._nav_widgets = []
        for icon, text, idx in (("⚙", "功能", 0), ("🔑", "API Key", 1), ("🖥", "运行控制台", 2)):
            nb = NavButton(icon, text, idx)
            self._nav_widgets.append(nb)
            lay.addWidget(nb, 1)
        return bar

    def _navs_all(self):
        return self._nav_widgets

    def _on_nav(self, index):
        for i, nb in enumerate(self._navs):
            nb.set_selected(i == index)
        self.stack.show_page(index)

    # ---- 底层程序控制 ----
    def send_cmd(self, c):
        CMD_Q.put("cmd:" + c)

    def start_program(self):
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(target=self._run_core, daemon=True)
        self._thread.start()
        self.console.set_status(True)
        self.features.set_browser_state(True)

    def _run_core(self):
        try:
            mooc_web.main()
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            self.running = False

    def stop_program(self):
        if self.running:
            self.send_cmd("q")
        else:
            self._stopped()

    def _stopped(self):
        self.console.set_status(False)
        self.features.reset_switches()

    def _watch_thread(self):
        if self._thread is not None and not self._thread.is_alive():
            self.running = False
            self._stopped()

    def _drain_log(self):
        lines = []
        while True:
            try:
                lines.append(LOG_Q.get_nowait())
            except queue.Empty:
                break
            if len(lines) >= 4:
                break
        if lines:
            self.console.append_lines(lines)

    def _quit(self):
        """立刻隐藏窗口（视觉上即时关闭），后台等在跑的程序收尾后再退出。"""
        if self._quitting:
            return
        self._quitting = True
        self.hide()
        self.send_cmd("q")
        self._quit_t0 = time.time()
        self._quit_timer = QTimer(self)
        self._quit_timer.setInterval(120)
        self._quit_timer.timeout.connect(self._try_quit)
        self._quit_timer.start()

    def _try_quit(self):
        alive = self._thread is not None and self._thread.is_alive()
        if (not alive) or (time.time() - self._quit_t0 > 2.5):
            QApplication.quit()

    def closeEvent(self, e):
        e.ignore()
        self._quit()


class _TitleBar(QWidget):
    """标题栏：空白区域按住可拖动窗口；按钮正常点击。"""

    def __init__(self, win):
        super().__init__()
        self._win = win
        self._drag = None
        self.setFixedHeight(46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 0, 12, 0)
        lay.setSpacing(8)
        logo = QLabel("MOOC 助手 v" + VERSION)
        logo.setStyleSheet("color: #1F2430; font-size: 14px; font-weight: 700;")
        lay.addWidget(logo)
        lay.addStretch(1)
        self.btn_min = win._bar_btn("─", win.showMinimized)
        self.btn_close = win._bar_btn("×", win._quit)
        lay.addWidget(self.btn_min)
        lay.addWidget(self.btn_close)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.childAt(e.position().toPoint()) is None:
            self._drag = e.globalPosition().toPoint() - self._win.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            self._win.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("MOOC 助手")
    f = QFont("Microsoft YaHei UI", 10)
    app.setFont(f)
    # 应用图标（窗口标题栏 / 任务栏）
    for _n in ("icon.ico", "icon.png"):
        _p = os.path.join(BASE, _n)
        if os.path.exists(_p):
            app.setWindowIcon(QIcon(_p))
            break
    win = MainWindow()
    win.show()
    # 新版本首次打开时弹公告
    QTimer.singleShot(400, lambda: show_announcement(win))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
