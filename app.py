# -*- coding: utf-8 -*-
"""实时屏幕翻译：框选区域 → 截屏 → RapidOCR 识别 → 免费在线翻译 → 底部字幕条显示。

用法：
    python app.py                正常启动
    python app.py --selftest     不开窗口，自测 依赖 / OCR / 翻译
    python app.py --demo 6       只展示字幕条样式，6 秒后自动退出

热键（可在 config.json 的 hotkeys 里修改）：
    Ctrl+Alt+R  框选翻译区域
    Ctrl+Alt+P  暂停 / 继续
    Ctrl+Alt+H  隐藏 / 显示字幕条（隐藏时同时暂停）
    Ctrl+Alt+↑ / ↓  放大 / 缩小译文字号
    Ctrl+Alt+Q  退出
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
import traceback

import tkinter as tk

if getattr(sys, "frozen", False):
    # 打包成 exe 后：配置/缓存/日志放在 exe 同目录，而不是临时解包目录
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
CACHE_PATH = os.path.join(APP_DIR, "cache.json")
LOG_PATH = os.path.join(APP_DIR, "error.log")

FONT = "Microsoft YaHei UI"

DEFAULT_CONFIG = {
    "region": None,                    # [left, top, width, height]，仅在本次运行内有效，不写入 config.json
    "recognition_mode": "manual",      # manual=点「识别一次」/热键才识别（省 CPU）；auto=画面变化自动识别
    "display_mode": "bar",             # bar=底部字幕条；overlay=覆盖在识别区域上
    "source_lang": "auto",             # auto / en / ja / ko ...
    "target_lang": "zh-CN",
    "providers": ["bing", "tencent", "mymemory", "google"],
    "translate_timeout": 3.5,
    "libre_urls": [],                  # 可选：LibreTranslate 实例地址列表
    "libre_api_key": "",
    "openai": {"base_url": "", "api_key": "", "model": ""},  # 可选：OpenAI 兼容接口
    "capture_interval": 0.30,          # 截屏轮询间隔（秒）
    "diff_threshold": 3.0,             # 画面变化阈值（0-255 灰度均值差）
    "diff_pixel_ratio": 0.0006,        # 或：显著变化像素占比超过该值也触发（对整屏里局部文字变化更灵敏）
    "ocr_min_score": 0.55,             # OCR 置信度下限
    "ocr_max_side": 2560,              # OCR 前把区域缩到这个边长以内（0=不缩放）；越大越清晰但越慢
    "ocr_det_side": 1280,              # 文字检测时把图缩到长边不超过该值（0=不缩放）；越小越快越省 CPU，越大越利于小字
    "ocr_threads": 4,                  # OCR 推理线程上限（0=自动：min(4, CPU 核数)）；越小越省 CPU，越大越快
    "stabilize": 1,                    # 同一文本连续出现 N 次才翻译（1=立即；打字机效果可设 2）
    "min_translate_interval": 0.5,     # 两次翻译请求的最小间隔（秒）
    "max_chars": 1200,                 # 单次翻译最大字符数（整屏文字多时可见提高，但更慢也更耗免费额度）
    "clear_after_empty": 2,            # 连续 OCR 为空 N 次后清空字幕
    "auto_hide_seconds": 30,           # 字幕显示后 N 秒无新内容自动隐藏（0=不自动隐藏）
    "font_size": 26,                   # 译文字号（像素）
    "source_font_size": 16,            # 原文字号（像素）
    "show_source": True,               # 是否在译文上方显示原文
    "bar_width_ratio": 0.72,           # 字幕条宽度占屏幕比例
    "bar_bottom_margin": 64,           # 默认位置距屏幕底部像素
    "bar_alpha": 0.85,
    "bar_pos": None,                   # [x, y] 拖拽后的位置；null=底部居中
    "bg_color": "#10131a",
    "fg_color": "#f8fafc",
    "source_color": "#94a3b8",
    "status_color": "#7dd3fc",
    "warn_color": "#fbbf24",
    "hotkeys": {
        "select": "ctrl+alt+r",
        "trigger": "ctrl+alt+t",
        "toggle_pause": "ctrl+alt+p",
        "toggle_show": "ctrl+alt+h",
        "font_up": "ctrl+alt+up",
        "font_down": "ctrl+alt+down",
        "settings": "ctrl+alt+s",
        "quit": "ctrl+alt+q",
    },
}

# 设置界面配色
UI_BG = "#0f1218"
UI_PANEL = "#0b0e13"
UI_CARD = "#171c26"
UI_CARD2 = "#1d2432"
UI_INPUT = "#0f1420"
UI_BORDER = "#2a3344"
UI_FG = "#e6edf7"
UI_MUTED = "#8c98ab"
UI_ACCENT = "#38bdf8"
UI_OK = "#4ade80"
UI_ERR = "#f87171"
UI_WARN = "#fbbf24"


def format_hotkey(combo: str) -> str:
    """把 config 里的 ctrl+alt+r 显示成 Ctrl+Alt+R。"""
    if not combo:
        return ""
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win",
             "up": "↑", "down": "↓", "left": "←", "right": "→"}
    parts = []
    for p in str(combo).split("+"):
        p = p.strip()
        if not p:
            continue
        low = p.lower()
        parts.append(names.get(low, p.upper() if len(p) == 1 else p.capitalize()))
    return "+".join(parts)


# --------------------------------------------------------------------------- 基础工具
def log_error(msg: str):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def deep_merge(base, override):
    out = json.loads(json.dumps(base))
    if not isinstance(override, dict):
        return out
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    user = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user = json.load(f)
        except Exception:
            log_error("读取 config.json 失败\n" + traceback.format_exc())
    cfg = deep_merge(DEFAULT_CONFIG, user)
    # region 合法性检查
    r = cfg.get("region")
    if not (isinstance(r, (list, tuple)) and len(r) == 4 and all(isinstance(v, (int, float)) for v in r) and r[2] >= 12 and r[3] >= 12):
        cfg["region"] = None
    return cfg


def save_config(cfg: dict):
    try:
        data = dict(cfg)
        # 识别区域只在本次运行内记住（每次启动重新框选），不落盘
        data["region"] = None
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except Exception:
        log_error("保存 config.json 失败\n" + traceback.format_exc())


def enable_dpi_awareness():
    """让 Tk 坐标 = 物理像素，和 mss 截图坐标对齐（高分屏必须）。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-Monitor V2
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def virtual_screen():
    """返回整个虚拟桌面（所有显示器）的 (x, y, w, h)。"""
    try:
        u = ctypes.windll.user32
        x, y = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        w, h = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        if w > 0 and h > 0:
            return int(x), int(y), int(w), int(h)
    except Exception:
        pass
    return 0, 0, 0, 0


_ALNUM_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def _is_cjk(ch: str) -> bool:
    return ord(ch) >= 0x2E80


def merge_ocr_text(res, min_score: float = 0.55) -> str:
    """把 RapidOCR 的 [[box, text, score], ...] 按版面合并成一段文本。"""
    items = []
    for row in res or []:
        try:
            box, txt, score = row[0], row[1], row[2]
            sc = float(score)
        except Exception:
            continue
        txt = (txt or "").strip()
        if sc < min_score or not txt or not _ALNUM_RE.search(txt):
            continue
        try:
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
        except Exception:
            continue
        items.append({"x": min(xs), "y": min(ys), "y2": max(ys),
                      "h": max(1.0, max(ys) - min(ys)), "t": txt})
    if not items:
        return ""
    items.sort(key=lambda d: (d["y"], d["x"]))
    lines: list[list[dict]] = []
    for it in items:
        placed = False
        if lines:
            line = lines[-1]
            cy = sum((d["y"] + d["y2"]) / 2 for d in line) / len(line)
            ch = sum(d["h"] for d in line) / len(line)
            if abs((it["y"] + it["y2"]) / 2 - cy) <= max(ch, it["h"]) * 0.55:
                line.append(it)
                placed = True
        if not placed:
            lines.append([it])
    out_lines = []
    for line in lines:
        line.sort(key=lambda d: d["x"])
        s = line[0]["t"]
        for prev, cur in zip(line, line[1:]):
            s += ("" if (_is_cjk(prev["t"][-1]) and _is_cjk(cur["t"][0])) else " ") + cur["t"]
        out_lines.append(s)
    return " ".join(out_lines).strip()


def needs_translation(text: str, target: str) -> bool:
    if not re.search(r"[A-Za-z\u3040-\u30ff\uac00-\ud7af\u4e00-\u9fff]", text):
        return False
    if target in ("zh-CN", "zh", "zh-TW"):
        from translate import is_probably_chinese
        if is_probably_chinese(text):
            return False
    return True


# --------------------------------------------------------------------------- 框选遮罩
class RegionSelector:
    """全屏半透明遮罩，按住左键拖出矩形。完成回调 on_done((l, t, w, h) | None)。"""

    def __init__(self, root, on_done):
        self.root = root
        self.on_done = on_done
        self.start = None
        self.rect_id = None
        self.size_id = None
        self.done = False

        vx, vy, vw, vh = virtual_screen()
        if vw <= 0 or vh <= 0:
            vx, vy, vw, vh = 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
        self.vx, self.vy = vx, vy

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.35)
        self.win.configure(bg="black")
        self.win.geometry(f"{vw}x{vh}+{vx}+{vy}")

        self.canvas = tk.Canvas(self.win, bg="black", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_text(
            vw // 2, 70, text="按住鼠标左键拖拽，框选要翻译的区域（Esc 或右键取消）",
            fill="#ffffff", font=(FONT, -20, "bold"),
        )
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Button-3>", self._cancel)
        self.win.bind("<Escape>", self._cancel)
        self.win.update()
        try:
            self.win.focus_force()
            self.win.grab_set()
        except Exception:
            pass

    def _press(self, e):
        self.start = (e.x, e.y)
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        if self.size_id:
            self.canvas.delete(self.size_id)
        self.rect_id = self.canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="#4ade80", width=2)
        self.size_id = self.canvas.create_text(e.x, max(0, e.y - 22), text="", anchor="nw",
                                               fill="#4ade80", font=(FONT, -14, "bold"))

    def _drag(self, e):
        if not self.start:
            return
        x0, y0 = self.start
        self.canvas.coords(self.rect_id, x0, y0, e.x, e.y)
        self.canvas.coords(self.size_id, min(x0, e.x), max(0, min(y0, e.y) - 24))
        self.canvas.itemconfigure(self.size_id, text=f"{abs(e.x - x0)} × {abs(e.y - y0)}")

    def _release(self, e):
        if not self.start:
            return
        x0, y0 = self.start
        x1, y1 = e.x, e.y
        l, t = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w >= 12 and h >= 12:
            self._finish((self.vx + l, self.vy + t, w, h))
        else:
            self._finish(None)

    def _cancel(self, _e=None):
        self._finish(None)

    def _finish(self, result):
        if self.done:
            return
        self.done = True
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        # 稍等遮罩彻底消失再截下一帧
        self.root.after(90, lambda: self.on_done(result))


# --------------------------------------------------------------------------- 字幕条
class SubtitleBar:
    def __init__(self, root, cfg: dict, on_move, on_menu, actions: dict | None = None):
        self.root = root
        self.cfg = cfg
        self.on_move = on_move
        self.on_menu = on_menu
        self.actions = actions or {}
        self.visible = False
        self._drag = None
        self._moved = False
        self._status_job = None
        self._status_warn = False
        self._base_status = ""
        self.status_text = ""
        self.source_text = ""
        self.trans_text = ""

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=cfg["bg_color"])
        self.inner = tk.Frame(self.win, bg=cfg["bg_color"])
        self.inner.pack(fill="both", expand=True, padx=24, pady=10)

        bg = cfg["bg_color"]
        self.status_lbl = tk.Label(self.inner, bg=bg, fg=cfg["status_color"], anchor="center", justify="center")
        self.source_lbl = tk.Label(self.inner, bg=bg, fg=cfg["source_color"], anchor="center", justify="center")
        self.trans_lbl = tk.Label(self.inner, bg=bg, fg=cfg["fg_color"], anchor="center", justify="center")
        self._labels = (self.status_lbl, self.source_lbl, self.trans_lbl)

        for w in (self.win, self.inner, self.status_lbl, self.source_lbl, self.trans_lbl):
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<B1-Motion>", self._motion)
            w.bind("<ButtonRelease-1>", self._release)
            w.bind("<Button-3>", lambda e: self.on_menu(e.x_root, e.y_root))

        # 底部操作按钮（不用记快捷键，点按钮即可）
        self.btn_bar = tk.Frame(self.inner, bg=bg)
        self.btn_bar.pack(side="bottom", pady=(6, 2))
        self._buttons = []
        specs = (
            ("重新框选", "select", "#1e293b", "#e2e8f0"),
            ("识别一次", "trigger", "#2563eb", "#ffffff"),
            ("设置", "settings", "#1e293b", "#e2e8f0"),
            ("退出", "quit", "#1e293b", "#e2e8f0"),
        )
        for text, key, bg_btn, fg_btn in specs:
            cb = self.actions.get(key)
            if not cb:
                continue
            b = tk.Button(self.btn_bar, text=text, command=cb, bg=bg_btn, fg=fg_btn,
                          activebackground="#334155", activeforeground="#ffffff",
                          relief="flat", bd=0, highlightthickness=0, padx=16, pady=4,
                          font=(FONT, -13), cursor="hand2", takefocus=0)
            b.pack(side="left", padx=5)
            self._buttons.append(b)

        self.apply_config()

    # ---- 拖拽
    def _press(self, e):
        self._drag = (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())
        self._moved = False

    def _motion(self, e):
        if not self._drag:
            return
        x = e.x_root - self._drag[0]
        y = e.y_root - self._drag[1]
        self.win.geometry(f"+{x}+{y}")
        self._moved = True

    def _release(self, _e):
        if self._moved:
            self._moved = False
            self.cfg["bar_pos"] = [int(self.win.winfo_x()), int(self.win.winfo_y())]
            self.on_move()

    # ---- 配置
    def apply_config(self):
        cfg = self.cfg
        self.bg = cfg["bg_color"]
        self.fg_color = cfg["fg_color"]
        self.source_color = cfg["source_color"]
        self.status_color = cfg["status_color"]
        self.warn_color = cfg["warn_color"]
        self.trans_size = max(12, min(96, int(cfg["font_size"])))
        self.source_size = max(10, min(64, int(cfg["source_font_size"])))
        self.status_size = 12
        sw = self.root.winfo_screenwidth()
        self.max_w = max(420, min(sw - 40, int(sw * float(cfg["bar_width_ratio"]))))
        self.content_w = self.max_w - 48
        self.win.configure(bg=self.bg)
        self.inner.configure(bg=self.bg)
        self.btn_bar.configure(bg=self.bg)
        for lbl in self._labels:
            lbl.configure(bg=self.bg, wraplength=self.content_w)
        self.win.attributes("-alpha", float(cfg["bar_alpha"]))
        self.refresh()

    # ---- 文本
    def refresh(self):
        for lbl in self._labels:
            lbl.pack_forget()
        if self.status_text:
            self.status_lbl.configure(
                text=self.status_text,
                fg=self.warn_color if self._status_warn else self.status_color,
                font=(FONT, -self.status_size),
            )
            self.status_lbl.pack(fill="x")
        if self.source_text:
            self.source_lbl.configure(text=self.source_text, fg=self.source_color,
                                      font=(FONT, -self.source_size))
            self.source_lbl.pack(fill="x", pady=(4, 0))
        if self.trans_text:
            self.trans_lbl.configure(text=self.trans_text, fg=self.fg_color,
                                     font=(FONT, -self.trans_size, "bold"))
            self.trans_lbl.pack(fill="x", pady=(4, 0))
        if self.visible:
            self._place()

    def set_content(self, source: str, translation: str):
        self.source_text = source or ""
        self.trans_text = translation or ""
        self.refresh()

    def set_translation(self, translation: str):
        self.trans_text = translation or ""
        self.refresh()

    def _status_now(self, text: str, warn: bool = False):
        self.status_text = text or ""
        self._status_warn = warn
        self.refresh()

    def set_base_status(self, text: str):
        self._base_status = text or ""
        if self._status_job is None:
            self._status_now(self._base_status)

    def set_status(self, text: str, transient_seconds: float = 0, warn: bool = False):
        if self._status_job is not None:
            try:
                self.win.after_cancel(self._status_job)
            except Exception:
                pass
            self._status_job = None
        self._status_now(text, warn)
        if transient_seconds > 0:
            self._status_job = self.win.after(int(transient_seconds * 1000), self._status_timeout)

    def _status_timeout(self):
        self._status_job = None
        self._status_now(self._base_status)

    # ---- 显示 / 位置
    def _place(self):
        self.win.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        h = max(1, self.win.winfo_reqheight())
        w = self.max_w
        pos = self.cfg.get("bar_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
            y = min(y, max(0, sh - h))  # 贴底时高度变化不跑出屏幕
        else:
            x = (sw - w) // 2
            y = sh - int(self.cfg["bar_bottom_margin"]) - h
        x = max(0, min(x, max(0, sw - w)))
        y = max(0, min(y, max(0, sh - h)))
        self.win.geometry(f"{w}x{h}+{x}+{y}")

    def show(self):
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.visible = True
        self._place()

    def hide(self):
        self.win.withdraw()
        self.visible = False


# --------------------------------------------------------------------------- 覆盖模式面板
class OverlayPanel:
    """覆盖模式：半透明面板盖在识别区域原文位置上显示译文；窗口设为不参与截屏。"""

    def __init__(self, root, cfg: dict, on_menu):
        self.root = root
        self.cfg = cfg
        self.on_menu = on_menu
        self.visible = False
        self._status_job = None
        self._status_warn = False
        self._base_status = ""
        self.status_text = ""
        self.source_text = ""
        self.trans_text = ""
        self._excluded = False

        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.bg = cfg["bg_color"]
        self.win.configure(bg=self.bg)
        self.inner = tk.Frame(self.win, bg=self.bg)
        self.inner.pack(fill="both", expand=True, padx=18, pady=12)
        self.status_lbl = tk.Label(self.inner, bg=self.bg, fg=cfg["status_color"], anchor="w", justify="left")
        self.source_lbl = tk.Label(self.inner, bg=self.bg, fg=cfg["source_color"], anchor="w", justify="left")
        self.trans_lbl = tk.Label(self.inner, bg=self.bg, fg=cfg["fg_color"], anchor="w", justify="left")
        self._labels = (self.status_lbl, self.source_lbl, self.trans_lbl)

        for w in (self.win, self.inner, self.status_lbl, self.source_lbl, self.trans_lbl):
            w.bind("<Button-3>", lambda e: self.on_menu(e.x_root, e.y_root))

        self.apply_config()

    # ---- 配置
    def apply_config(self):
        cfg = self.cfg
        self.bg = cfg["bg_color"]
        self.fg_color = cfg["fg_color"]
        self.source_color = cfg["source_color"]
        self.status_color = cfg["status_color"]
        self.warn_color = cfg["warn_color"]
        self.trans_size = max(12, min(96, int(cfg["font_size"])))
        self.source_size = max(10, min(64, int(cfg["source_font_size"])))
        self.win.configure(bg=self.bg)
        self.inner.configure(bg=self.bg)
        for lbl in self._labels:
            lbl.configure(bg=self.bg)
        self.win.attributes("-alpha", float(cfg.get("bar_alpha", 0.85)))
        self.refresh()

    def _region(self):
        r = self.cfg.get("region")
        if isinstance(r, (list, tuple)) and len(r) == 4:
            try:
                l, t, w, h = (int(v) for v in r)
                if w >= 12 and h >= 12:
                    return l, t, w, h
            except Exception:
                pass
        return None

    # ---- 文本
    def refresh(self):
        reg = self._region()
        wrap = max(160, (reg[2] - 36) if reg else 560)
        trans_size = self.trans_size
        if reg:
            # 区域较矮时自动缩小字号，尽量把译文完整放进覆盖层
            trans_size = max(12, min(trans_size, max(14, int(reg[3] * 0.34))))
        for lbl in self._labels:
            lbl.pack_forget()
            lbl.configure(wraplength=wrap)
        if self.status_text:
            self.status_lbl.configure(
                text=self.status_text,
                fg=self.warn_color if self._status_warn else self.status_color,
                font=(FONT, -12),
            )
            self.status_lbl.pack(fill="x")
        if self.source_text:
            self.source_lbl.configure(text=self.source_text, fg=self.source_color,
                                      font=(FONT, -self.source_size))
            self.source_lbl.pack(fill="x", pady=(4, 0))
        if self.trans_text:
            self.trans_lbl.configure(text=self.trans_text, fg=self.fg_color,
                                     font=(FONT, -trans_size, "bold"))
            self.trans_lbl.pack(fill="x", pady=(4, 0))
        if self.visible:
            self._place()

    def set_content(self, source: str, translation: str):
        self.source_text = source or ""
        self.trans_text = translation or ""
        self.refresh()

    def set_translation(self, translation: str):
        self.trans_text = translation or ""
        self.refresh()

    def _status_now(self, text: str, warn: bool = False):
        self.status_text = text or ""
        self._status_warn = warn
        self.refresh()

    def set_base_status(self, text: str):
        self._base_status = text or ""
        if self._status_job is None:
            self._status_now(self._base_status)

    def set_status(self, text: str, transient_seconds: float = 0, warn: bool = False):
        if self._status_job is not None:
            try:
                self.win.after_cancel(self._status_job)
            except Exception:
                pass
            self._status_job = None
        self._status_now(text, warn)
        if transient_seconds > 0:
            self._status_job = self.win.after(int(transient_seconds * 1000), self._status_timeout)
        if (warn or transient_seconds > 0) and not self.visible and text:
            self.show()

    def _status_timeout(self):
        self._status_job = None
        self._status_now(self._base_status)
        if not self.trans_text and not self.source_text and not self._status_warn:
            self.hide()

    # ---- 显示 / 位置
    def _place(self):
        self.win.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        reg = self._region()
        req_h = max(1, self.win.winfo_reqheight())
        if reg:
            l, t, rw, rh = reg
            w = max(220, rw)
            h = max(rh, req_h)
            x, y = l, t
        else:
            w = max(360, min(sw - 80, 620))
            h = max(req_h, 110)
            x = (sw - w) // 2
            y = (sh - h) // 2
        x = max(0, min(x, max(0, sw - w)))
        y = max(0, min(y, max(0, sh - h)))
        self.win.geometry(f"{w}x{h}+{x}+{y}")

    def _exclude_from_capture(self):
        """让覆盖窗不出现在 mss 截屏里，避免识别到自己显示的译文。"""
        if self._excluded:
            return
        try:
            self.win.update_idletasks()
            self.win.update()
            uid = self.win.winfo_id()
            parent = ctypes.windll.user32.GetParent(uid)
            for h in (parent, uid):
                if h and ctypes.windll.user32.SetWindowDisplayAffinity(
                        ctypes.c_void_p(h), ctypes.c_uint(0x11)):  # WDA_EXCLUDEFROMCAPTURE
                    self._excluded = True
                    return
        except Exception:
            log_error("覆盖窗设置截屏隐藏失败\n" + traceback.format_exc())

    def show(self):
        self.win.deiconify()
        self.win.attributes("-topmost", True)
        self.visible = True
        self._place()
        self._exclude_from_capture()

    def hide(self):
        self.win.withdraw()
        self.visible = False


# --------------------------------------------------------------------------- 截屏 + OCR 线程
class CaptureWorker(threading.Thread):
    def __init__(self, cfg: dict, translator, q: queue.Queue):
        super().__init__(daemon=True, name="capture-worker")
        self.cfg = cfg
        self.translator = translator
        self.q = q
        r = cfg.get("region")
        self.region = tuple(int(v) for v in r) if r else None
        self.paused = False
        self._stop_evt = threading.Event()
        self._reset = True
        self._trigger_evt = threading.Event()   # 手动模式/热键：请求立即识别一次
        self._ocr = None
        # 运行状态
        self.current_text = ""
        self._pending: str | None = None
        self._stable = 0
        self._empty = 0
        self._last_translate = 0.0
        # 翻译请求序号：新文本/清空时自增，过期的翻译结果直接丢弃
        self._seq = 0
        self._tx_cond = threading.Condition()
        self._tx_job: dict | None = None
        # OCR 行级识别缓存：几何位置 + 内容签名 -> (文本, 置信度)
        self._rec_cache: dict[tuple, tuple[str, float]] = {}
        # 手动模式：上次识别时的画面签名与结果；画面没变时直接复用，不再重跑 OCR（省 CPU）
        self._last_manual_sig = None
        self._last_manual_text: str | None = None

    # ---- 外部控制
    def set_region(self, region):
        self.region = tuple(int(v) for v in region)
        self._reset = True
        self._last_manual_sig = None
        self._last_manual_text = None

    def set_paused(self, paused: bool):
        if not paused and self.paused:
            self._reset = True
        self.paused = paused

    def trigger_once(self):
        """请求立即识别一次（手动模式靠它触发；自动模式按热键时强制重扫一帧）。"""
        self._trigger_evt.set()

    def notify_mode_change(self):
        """识别模式切换后调用：重置变化检测基准，下一轮按新模式运行。"""
        self._reset = True
        self._trigger_evt.set()

    def reset_displayed(self):
        """字幕自动隐藏后调用：等画面变化时再重新触发，不主动重翻当前静态画面。"""
        self._seq += 1
        self.current_text = ""
        self._pending = None
        self._stable = 0
        self._empty = 0

    def stop(self):
        self._stop_evt.set()
        with self._tx_cond:
            self._tx_cond.notify_all()

    # ---- 图像处理
    @staticmethod
    def _signature(frame):
        import cv2
        import numpy as np
        # 先降采样再求灰度均值：整屏 3M 像素也不用做 float32 全量运算，省 CPU
        small = cv2.resize(frame[:, :, :3], (160, 90), interpolation=cv2.INTER_AREA)
        return small.astype(np.float32).mean(axis=2)

    @staticmethod
    def _limit_ocr_threads(threads: int):
        """限制 onnxruntime 推理线程数：默认用满所有物理核，整屏识别时 CPU 飙到 6~12 核；
        限制到 4 核左右峰值明显降低、耗时几乎不变。"""
        try:
            from rapidocr_onnxruntime import utils as oru
            cpu = os.cpu_count() or 4
            n = int(threads) if int(threads) > 0 else min(4, cpu)
            n = max(1, min(n, cpu))
            base = oru.SessionOptions
            if getattr(base, "_st_limited", False):
                return
            class _LimitedSessionOptions(base):
                _st_limited = True
                def __init__(self, *a, **k):
                    super().__init__(*a, **k)
                    self.intra_op_num_threads = n
                    self.inter_op_num_threads = 1
            oru.SessionOptions = _LimitedSessionOptions
            # OpenCV 的 resize/灰度转换默认也用满所有核，一并收到 2 线程，降低瞬时 CPU 峰值
            import cv2
            cv2.setNumThreads(max(1, min(2, cpu)))
        except Exception:
            log_error("限制 OCR 线程失败（忽略）\n" + traceback.format_exc())

    @staticmethod
    def _limit_ocr_det(ocr, side: int):
        """RapidOCR 默认检测时把短边放大到至少 736（小区域也放大数倍），整屏则直接吃全尺寸；
        改成“长边不超过 side”的等比缩小：检测/识别都更快、CPU 减半，精度基本不变。"""
        if side <= 0 or ocr is None:
            return
        try:
            for op in getattr(getattr(ocr, "text_detector", None), "preprocess_op", []):
                if type(op).__name__ == "DetResizeForTest":
                    op.limit_type = "max"
                    op.limit_side_len = int(side)
                    break
        except Exception:
            log_error("设置 OCR 检测分辨率失败（忽略）\n" + traceback.format_exc())

    def _recognize(self, frame) -> str:
        import cv2
        import numpy as np
        img = np.ascontiguousarray(frame[:, :, :3])  # mss 抓到的是 BGRA，检测/识别统一用 BGR 三通道
        max_side = int(self.cfg.get("ocr_max_side", 2560) or 0)
        h, w = frame.shape[:2]
        if max_side and max(h, w) > max_side:
            scale = max_side / float(max(h, w))
            img = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                             interpolation=cv2.INTER_AREA)
        try:
            res = self._ocr_incremental(img)
        except Exception:
            # 内部接口不兼容时退回整图识别，保证功能可用
            log_error("增量 OCR 失败，退回整图识别\n" + traceback.format_exc())
            res, _ = self._ocr(img)
        return merge_ocr_text(res, float(self.cfg.get("ocr_min_score", 0.55)))

    @staticmethod
    def _crop_sig(gray, box):
        """文字行内容的粗签名：文本内容一变签名就变，用来判断这一行要不要重新识别。"""
        import cv2
        import numpy as np
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        x0 = max(0, int(min(xs)))
        y0 = max(0, int(min(ys)))
        x1 = min(gray.shape[1], max(x0 + 1, int(max(xs)) + 1))
        y1 = min(gray.shape[0], max(y0 + 1, int(max(ys)) + 1))
        crop = gray[y0:y1, x0:x1]
        if crop.size == 0:
            return b""
        tiny = cv2.resize(np.ascontiguousarray(crop), (32, 8), interpolation=cv2.INTER_AREA)
        # 量化到 8 级，容忍抗锯齿/压缩带来的细微像素差
        return (tiny // 32).astype(np.uint8).tobytes()

    def _ocr_incremental(self, img):
        """文字检测每帧做（很快），文字识别只跑新增或内容变化了的行（识别是大头，整屏可达数秒）。"""
        import cv2
        import numpy as np
        ocr = self._ocr
        if not (hasattr(ocr, "text_detector") and hasattr(ocr, "text_recognizer")):
            res, _ = ocr(img)
            return res
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        boxes, _ = ocr.text_detector(img)
        if boxes is None or len(boxes) < 1:
            self._rec_cache = {}
            return None
        boxes = ocr.sorted_boxes(boxes)
        keys, idx_new, new_keys = [], [], []
        for box in boxes:
            geom = tuple(int(round(float(v))) for v in np.asarray(box).reshape(-1))
            key = (geom, self._crop_sig(gray, box))
            keys.append(key)
            if key not in self._rec_cache:
                idx_new.append(len(keys) - 1)
                new_keys.append(key)
        if idx_new:
            sub = np.asarray(boxes)[idx_new]
            crops = ocr.get_crop_img_list(img, sub)
            if getattr(ocr, "use_angle_cls", False) and hasattr(ocr, "text_cls"):
                crops, _, _ = ocr.text_cls(crops)
            rec_res, _ = ocr.text_recognizer(crops)
            for key, (txt, score) in zip(new_keys, rec_res):
                self._rec_cache[key] = (str(txt), float(score))
        # 只保留当前画面上仍然存在的行，缓存不会无限增长
        self._rec_cache = {k: self._rec_cache[k] for k in keys if k in self._rec_cache}
        text_score = float(getattr(ocr, "text_score", 0.5))
        res = []
        for box, key in zip(boxes, keys):
            hit = self._rec_cache.get(key)
            if hit and hit[1] >= text_score:
                res.append([np.asarray(box).tolist(), hit[0], str(hit[1])])
        return res

    # ---- 文本状态机
    def _on_text(self, text: str):
        text = (text or "").strip()
        stabilize = max(1, int(self.cfg.get("stabilize", 1)))
        if not text:
            self._pending = None
            self._stable = 0
            if self.current_text:
                self._empty += 1
                if self._empty >= int(self.cfg.get("clear_after_empty", 2)):
                    self.current_text = ""
                    self._empty = 0
                    self._seq += 1
                    self.q.put(("clear", {"seq": self._seq}))
            else:
                self._empty = 0
            return
        self._empty = 0
        if text == self.current_text:
            self._pending = None
            self._stable = 0
            return
        if text == self._pending:
            self._stable += 1
        else:
            self._pending = text
            self._stable = 1
        if self._stable < stabilize:
            return
        new_text = text
        self._pending = None
        self._stable = 0
        self.current_text = new_text
        self._seq += 1
        self._translate_text(new_text, self._seq)

    def _apply_manual(self, text: str):
        """手动模式：本次触发强制按识别结果刷新（同一文本也重出译文，命中缓存会很快）。"""
        text = (text or "").strip()
        self._pending = None
        self._stable = 0
        self._empty = 0
        try:
            # 用户主动点击「识别一次」= 希望立刻重试：清掉各源的失败冷却，别让一次抖动禁用好几分钟
            self.translator.reset_cooldown()
        except Exception:
            pass
        if not text:
            if self.current_text:
                self.current_text = ""
                self._seq += 1
                self.q.put(("clear", {"seq": self._seq}))
            else:
                self.q.put(("status", "未识别到文字"))
            return
        self.current_text = text
        self._seq += 1
        self._translate_text(text, self._seq)

    def _is_stale(self, seq: int) -> bool:
        return self._stop_evt.is_set() or seq != self._seq

    def _translate_text(self, text: str, seq: int):
        """只负责把任务交给翻译线程；OCR/截屏线程不被翻译网络请求阻塞。"""
        max_chars = max(40, int(self.cfg.get("max_chars", 1200)))
        cut = text if len(text) <= max_chars else text[:max_chars].rstrip()
        shown = cut if cut == text else cut + "…"
        target = self.cfg.get("target_lang", "zh-CN")
        src = self.cfg.get("source_lang", "auto")

        if not needs_translation(shown, target):
            self.q.put(("result", {"source": "", "translation": shown, "provider": "原文", "seq": seq}))
            return

        self.q.put(("pending", {"source": shown, "seq": seq}))
        with self._tx_cond:
            self._tx_job = {"text": text, "cut": cut, "shown": shown,
                            "src": src, "target": target, "seq": seq}
            self._tx_cond.notify_all()

    def _tx_loop(self):
        while not self._stop_evt.is_set():
            with self._tx_cond:
                while self._tx_job is None and not self._stop_evt.is_set():
                    self._tx_cond.wait(0.2)
                job, self._tx_job = self._tx_job, None
            if self._stop_evt.is_set():
                break
            if job is None:
                continue
            try:
                self._do_translate(job)
            except Exception:
                log_error("翻译线程异常\n" + traceback.format_exc())

    def _do_translate(self, job: dict):
        seq = job["seq"]
        min_iv = float(self.cfg.get("min_translate_interval", 0.5))
        wait = self._last_translate + min_iv - time.time()
        deadline = time.time() + min(max(wait, 0.0), 2.0)
        while time.time() < deadline:
            if self._is_stale(seq):
                return
            time.sleep(0.02)
        if self._is_stale(seq):
            return
        res = None
        for attempt in range(2):
            try:
                res = self.translator.translate(job["cut"], src=job["src"], tgt=job["target"])
                break
            except Exception:  # TranslationError 或其它意外
                if attempt == 0:
                    # 网络抖动/限流很常见：自动重试一次（期间画面若变了就放弃）
                    log_error(f"翻译失败（1.2 秒后自动重试一次）: {job['text']!r}\n{traceback.format_exc()}")
                    if self._is_stale(seq):
                        return
                    self.q.put(("retrying", {"seq": seq}))
                    t_end = time.time() + 1.2
                    while time.time() < t_end:
                        if self._is_stale(seq):
                            return
                        time.sleep(0.05)
                    try:
                        self.translator.reset_cooldown()
                    except Exception:
                        pass
                    continue
                log_error(f"翻译失败: {job['text']!r}\n{traceback.format_exc()}")
                if not self._is_stale(seq):
                    self.q.put(("error", {
                        "message": "翻译失败：接口繁忙或网络不稳，请再点一次「识别一次」重试（详见 error.log）",
                        "seq": seq}))
                return
        self._last_translate = time.time()
        if self._is_stale(seq):
            return  # 翻译期间画面已变，丢弃旧结果
        if res.text == job["cut"] and res.provider not in ("openai",):
            # 源文与译文相同，不重复显示原文
            self.q.put(("result", {"source": "", "translation": res.text, "provider": "原文", "seq": seq}))
        else:
            self.q.put(("result", {"source": job["shown"], "translation": res.text,
                                   "provider": res.provider, "seq": seq}))

    # ---- 线程主循环
    def run(self):
        try:
            import mss
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
        except Exception:
            log_error("依赖导入失败\n" + traceback.format_exc())
            self.q.put(("fatal", "依赖缺失或损坏，请重新运行 install.bat（详见 error.log）"))
            return
        try:
            self.q.put(("toast", "正在加载 OCR 引擎…"))
            self._limit_ocr_threads(int(self.cfg.get("ocr_threads", 4) or 0))
            self._ocr = RapidOCR()
            self._limit_ocr_det(self._ocr, int(self.cfg.get("ocr_det_side", 1280) or 0))
            self._rec_cache = {}
            self.q.put(("ready", None))
            threading.Thread(target=self._tx_loop, daemon=True, name="translate-worker").start()
        except Exception:
            log_error("OCR 引擎加载失败\n" + traceback.format_exc())
            self.q.put(("fatal", "OCR 引擎加载失败（详见 error.log）"))
            return

        mss_factory = getattr(mss, "MSS", None) or mss.mss
        try:
            sct = mss_factory()
        except Exception:
            log_error("截屏初始化失败\n" + traceback.format_exc())
            self.q.put(("fatal", "截屏初始化失败（详见 error.log）"))
            return

        ref_sig = None
        last_mode = None
        try:
            while not self._stop_evt.is_set():
                mode = self.cfg.get("recognition_mode", "auto")
                if mode not in ("auto", "manual"):
                    mode = "auto"
                if mode != last_mode:
                    last_mode = mode
                    ref_sig = None
                    self._pending = None
                    self._stable = 0
                    self._empty = 0
                    self._trigger_evt.clear()
                if self.paused or not self.region:
                    time.sleep(0.12)
                    continue
                if self._reset:
                    self._reset = False
                    ref_sig = None
                    self._pending = None
                    self._stable = 0
                    self._empty = 0
                    self._last_manual_sig = None
                    self._last_manual_text = None
                    if self.current_text:
                        self.current_text = ""
                        self._seq += 1
                        self.q.put(("clear", {"seq": self._seq}))

                interval = max(0.05, float(self.cfg.get("capture_interval", 0.3)))
                region = self.region
                l, t, w, h = region

                # ---- 手动模式：不自动轮询识别，等热键触发后识别一次
                if mode == "manual":
                    if not self._trigger_evt.wait(0.15):
                        continue
                    self._trigger_evt.clear()
                    if self.paused or self._stop_evt.is_set():
                        continue
                    try:
                        frame = np.asarray(sct.grab({"left": l, "top": t, "width": w, "height": h}))
                    except Exception:
                        log_error("截屏失败 region=%r\n%s" % (region, traceback.format_exc()))
                        time.sleep(0.4)
                        continue
                    # 画面和上次识别时一模一样：直接复用上次结果，省掉 1~3 秒的 OCR 和 CPU
                    sig = self._signature(frame)
                    if (self._last_manual_sig is not None and self._last_manual_text is not None
                            and float(np.abs(sig - self._last_manual_sig).max()) < 1.0):
                        self._apply_manual(self._last_manual_text)
                        continue
                    try:
                        text = self._recognize(frame)
                    except Exception:
                        log_error("OCR 识别异常\n" + traceback.format_exc())
                        self.q.put(("scanned", None))  # 让界面收起"正在识别…"
                        time.sleep(0.2)
                        continue
                    self._last_manual_sig = sig
                    self._last_manual_text = text or ""
                    if self.paused or self._stop_evt.is_set():
                        continue
                    self._apply_manual(text)
                    continue

                # ---- 自动模式：画面变化检测
                try:
                    frame = np.asarray(sct.grab({"left": l, "top": t, "width": w, "height": h}))
                except Exception:
                    log_error("截屏失败 region=%r\n%s" % (region, traceback.format_exc()))
                    time.sleep(0.6)
                    continue

                sig = self._signature(frame)
                triggered = False
                if self._trigger_evt.is_set():
                    self._trigger_evt.clear()
                    need = True  # 点击「识别一次」/热键：要求立即重扫一次
                    triggered = True
                elif ref_sig is None:
                    need = True
                elif self._pending is not None or self._empty > 0:
                    need = True  # 等待确认的文本 / 待确认清空，立刻再识别一次
                else:
                    diff = np.abs(sig - ref_sig)
                    mean_diff = float(diff.mean())
                    changed_ratio = float((diff > 12.0).mean())
                    need = (mean_diff >= float(self.cfg.get("diff_threshold", 3.0))
                            or changed_ratio >= float(self.cfg.get("diff_pixel_ratio", 0.0006)))

                if not need:
                    time.sleep(interval)
                    continue

                ref_sig = sig
                try:
                    text = self._recognize(frame)
                except Exception:
                    log_error("OCR 识别异常\n" + traceback.format_exc())
                    if triggered:
                        self.q.put(("scanned", None))
                    time.sleep(0.3)
                    continue
                if self.paused or self._stop_evt.is_set():
                    continue
                self._on_text(text)
                if triggered:
                    self.q.put(("scanned", None))  # 内容没变时也能收起"正在识别…"
                if self._pending is None and self._empty == 0:
                    time.sleep(interval)
        finally:
            try:
                sct.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- 设置界面
class SettingsDialog:
    """设置窗口：AI Key、识别模式、显示模式、识别区域、快捷键说明。"""

    def __init__(self, app):
        self.app = app
        self.cfg = app.cfg
        self.root = app.root
        self._closed = False
        self._poll_job = None

        self.win = tk.Toplevel(self.root)
        self.win.title("实时屏幕翻译 · 设置")
        self.win.configure(bg=UI_BG)
        self.win.attributes("-topmost", True)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(720, max(560, sw - 120))
        h = min(840, max(560, sh - 140))
        self.win.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
        self.win.minsize(560, 520)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _e: self.close())

        oa = self.cfg.get("openai") or {}
        self.var_base = tk.StringVar(value=str(oa.get("base_url", "")))
        self.var_key = tk.StringVar(value=str(oa.get("api_key", "")))
        self.var_model = tk.StringVar(value=str(oa.get("model", "")))
        self.var_rec = tk.StringVar(value="manual" if self.cfg.get("recognition_mode") == "manual" else "auto")
        self.var_disp = tk.StringVar(value="overlay" if self.cfg.get("display_mode") == "overlay" else "bar")

        # 底部操作栏
        footer = tk.Frame(self.win, bg=UI_PANEL)
        footer.pack(side="bottom", fill="x")
        tk.Frame(footer, bg=UI_BORDER, height=1).pack(fill="x")
        fin = tk.Frame(footer, bg=UI_PANEL)
        fin.pack(fill="x", padx=22, pady=14)
        self.hint_lbl = tk.Label(fin, text="修改后点击“保存并应用”立即生效", bg=UI_PANEL, fg=UI_MUTED,
                                 font=(FONT, -12), anchor="w")
        self.hint_lbl.pack(side="left", fill="x", expand=True)
        self._button(fin, "保存并应用", self.save, kind="primary").pack(side="right")
        self._button(fin, "关闭", self.close, kind="secondary").pack(side="right", padx=(0, 10))

        # 可滚动内容区
        wrap = tk.Frame(self.win, bg=UI_BG)
        wrap.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(wrap, bg=UI_BG, highlightthickness=0, bd=0)
        self.vbar = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.vbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=UI_BG)
        self._body_win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._body_win, width=e.width))
        self.win.bind_all("<MouseWheel>", self._on_wheel)

        self.content = tk.Frame(self.body, bg=UI_BG)
        self.content.pack(fill="both", expand=True, padx=22, pady=(18, 6))
        tk.Label(self.content, text="设置", bg=UI_BG, fg=UI_FG, font=(FONT, -22, "bold"), anchor="w").pack(fill="x")
        tk.Label(self.content, text="配置翻译服务、识别方式、显示方式；日常操作点底部控制条上的按钮即可。", bg=UI_BG,
                 fg=UI_MUTED, font=(FONT, -12), anchor="w").pack(fill="x", pady=(2, 14))

        self._build_ai_section()
        self._build_recognition_section()
        self._build_display_section()
        self._build_region_section()
        self._build_hotkeys_section()

        self.win.after(60, self._focus_self)

    # ---- 小部件工厂
    def _button(self, parent, text, command, kind="secondary"):
        if kind == "primary":
            bg, fg, active, weight = UI_ACCENT, "#06121c", "#7dd3fc", "bold"
        elif kind == "ghost":
            bg, fg, active, weight = UI_CARD, UI_ACCENT, UI_CARD2, "normal"
        else:
            bg, fg, active, weight = "#232c3b", UI_FG, "#2f3a4d", "normal"
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground=active, activeforeground=fg, relief="flat", bd=0,
                         cursor="hand2", font=(FONT, -13, weight), padx=14, pady=6,
                         highlightthickness=0)

    def _card(self, title, subtitle=""):
        card = tk.Frame(self.content, bg=UI_CARD, highlightthickness=1, highlightbackground=UI_BORDER)
        card.pack(fill="x", pady=(0, 14))
        inner = tk.Frame(card, bg=UI_CARD)
        inner.pack(fill="x", padx=18, pady=14)
        tk.Label(inner, text=title, bg=UI_CARD, fg=UI_FG, font=(FONT, -15, "bold"), anchor="w").pack(fill="x")
        if subtitle:
            tk.Label(inner, text=subtitle, bg=UI_CARD, fg=UI_MUTED, font=(FONT, -12), anchor="w",
                     justify="left", wraplength=520).pack(fill="x", pady=(3, 8))
        return inner

    def _entry_row(self, parent, label, var, show=""):
        row = tk.Frame(parent, bg=UI_CARD)
        row.pack(fill="x", pady=5)
        tk.Label(row, text=label, width=10, anchor="w", bg=UI_CARD, fg=UI_MUTED,
                 font=(FONT, -13)).pack(side="left")
        ent = tk.Entry(row, textvariable=var, show=show, bg=UI_INPUT, fg=UI_FG,
                       insertbackground=UI_FG, relief="flat", bd=0, highlightthickness=1,
                       highlightbackground=UI_BORDER, highlightcolor=UI_ACCENT, font=(FONT, -13))
        ent.pack(side="left", fill="x", expand=True, ipady=6)
        return ent

    def _choice_row(self, parent, var, options):
        row = tk.Frame(parent, bg=UI_CARD)
        row.pack(fill="x", pady=(2, 0))
        cards = []
        for i, (value, title, desc) in enumerate(options):
            row.columnconfigure(i, weight=1)
            card = tk.Frame(row, bg=UI_CARD2, cursor="hand2", highlightthickness=1,
                            highlightbackground=UI_BORDER)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            dot = tk.Canvas(card, width=18, height=18, bg=UI_CARD2, highlightthickness=0)
            dot.pack(side="left", padx=(12, 8), pady=(14, 0), anchor="n")
            dot_id = dot.create_oval(3, 3, 15, 15, outline=UI_MUTED, width=2, fill=UI_CARD2)
            txt = tk.Frame(card, bg=UI_CARD2)
            txt.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=9)
            tl = tk.Label(txt, text=title, bg=UI_CARD2, fg=UI_FG, font=(FONT, -14, "bold"), anchor="w")
            tl.pack(anchor="w")
            dl = tk.Label(txt, text=desc, bg=UI_CARD2, fg=UI_MUTED, font=(FONT, -11),
                          anchor="w", justify="left", wraplength=190)
            dl.pack(anchor="w")
            for wdg in (card, dot, txt, tl, dl):
                wdg.bind("<Button-1>", lambda _e, v=value: var.set(v))
            cards.append((value, card, dot, dot_id))

        def sync(*_args):
            cur = var.get()
            for value, card, dot, dot_id in cards:
                sel = cur == value
                card.configure(highlightbackground=UI_ACCENT if sel else UI_BORDER)
                dot.itemconfigure(dot_id, fill=UI_ACCENT if sel else UI_CARD2,
                                  outline=UI_ACCENT if sel else UI_MUTED)

        var.trace_add("write", sync)
        sync()

    # ---- 各分区
    def _build_ai_section(self):
        inner = self._card(
            "翻译服务（AI / Key）",
            "填写 OpenAI 兼容接口后优先使用 AI 翻译；留空则使用内置免费在线源。"
            "智谱示例：接口地址 https://open.bigmodel.cn/api/paas/v4 ，模型 glm-4-flash（免费、速度快）；"
            "若填了别的智谱模型不可用，会自动降级到 glm-4-flash。",
        )
        self._entry_row(inner, "接口地址", self.var_base)
        krow = tk.Frame(inner, bg=UI_CARD)
        krow.pack(fill="x", pady=5)
        tk.Label(krow, text="API Key", width=10, anchor="w", bg=UI_CARD, fg=UI_MUTED,
                 font=(FONT, -13)).pack(side="left")
        self.ent_key = tk.Entry(krow, textvariable=self.var_key, show="•", bg=UI_INPUT, fg=UI_FG,
                                insertbackground=UI_FG, relief="flat", bd=0, highlightthickness=1,
                                highlightbackground=UI_BORDER, highlightcolor=UI_ACCENT, font=(FONT, -13))
        self.ent_key.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.key_toggle_btn = self._button(krow, "显示", self._toggle_key, kind="ghost")
        self.key_toggle_btn.pack(side="left")
        self._entry_row(inner, "模型名称", self.var_model)

        trow = tk.Frame(inner, bg=UI_CARD)
        trow.pack(fill="x", pady=(10, 0))
        self.test_btn = self._button(trow, "测试连接", self.test_connection, kind="secondary")
        self.test_btn.pack(side="left")
        tk.Label(trow, text="用当前填写的配置翻译一句示例，验证通道是否可用", bg=UI_CARD,
                 fg=UI_MUTED, font=(FONT, -11), anchor="w").pack(side="left", padx=(12, 0))
        self.test_lbl = tk.Label(inner, text="", bg=UI_CARD, fg=UI_MUTED, font=(FONT, -12),
                                 anchor="w", justify="left", wraplength=540)

    def _build_recognition_section(self):
        inner = self._card(
            "识别方式",
            "手动（推荐）：平时不截屏不识别，CPU 几乎为 0，"
            "点底部「识别一次」按钮才识别翻译一次。"
            "自动：后台持续截屏比对画面变化并自动识别，更占 CPU。",
        )
        self._choice_row(inner, self.var_rec, [
            ("manual", "点按钮识别（推荐）", "平时零占用，点「识别一次」才翻译当前画面"),
            ("auto", "自动识别", "画面文字一变就自动翻译，持续截屏，较吃 CPU"),
        ])

    def _build_display_section(self):
        inner = self._card(
            "显示模式",
            "字幕：底部控制条直接显示状态、译文和按钮。覆盖：译文半透明盖在框选的原文位置上，"
            "底部控制条仍保留（按钮在上面）；覆盖窗不参与截屏，不会识别到自己显示的译文。",
        )
        self._choice_row(inner, self.var_disp, [
            ("bar", "底部字幕", "屏幕底部固定字幕条，不遮挡画面"),
            ("overlay", "覆盖原文", "直接覆盖在框选区域上，沉浸感更好"),
        ])

    def _build_region_section(self):
        inner = self._card("识别区域", "每次启动需要重新框选；框选后区域只在本次运行内记住，退出即忘。")
        r = self.cfg.get("region")
        rtxt = "尚未框选（点右侧按钮，或在底部控制条点「重新框选」）"
        if isinstance(r, (list, tuple)) and len(r) == 4:
            try:
                rtxt = f"{int(r[2])} × {int(r[3])}    左上角 ({int(r[0])}, {int(r[1])}) · 仅本次运行有效"
            except Exception:
                pass
        row = tk.Frame(inner, bg=UI_CARD)
        row.pack(fill="x", pady=(2, 0))
        tk.Label(row, text=f"当前区域：{rtxt}", bg=UI_CARD, fg=UI_FG, font=(FONT, -13),
                 anchor="w", justify="left", wraplength=420).pack(side="left", fill="x", expand=True)
        self._button(row, "重新框选", self._select_region, kind="secondary").pack(side="right")

    def _build_hotkeys_section(self):
        inner = self._card("快捷键（可选，不用记）",
                           "日常操作直接点底部控制条按钮：重新框选 / 识别一次 / 设置 / 退出。"
                           "下面这些全局热键仍可用，不需要可忽略；可在 config.json 的 hotkeys 里改或清空，重启生效。")
        hk = self.cfg.get("hotkeys", {})
        rows = [
            ("重新框选翻译区域", hk.get("select", "")),
            ("识别一次当前区域", hk.get("trigger", "")),
            ("暂停 / 继续监听（右键菜单也有）", hk.get("toggle_pause", "")),
            ("隐藏 / 显示译文（隐藏时暂停）", hk.get("toggle_show", "")),
            ("放大译文字号", hk.get("font_up", "")),
            ("缩小译文字号", hk.get("font_down", "")),
            ("打开设置界面", hk.get("settings", "")),
            ("退出程序", hk.get("quit", "")),
        ]
        for desc, combo in rows:
            row = tk.Frame(inner, bg=UI_CARD)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=desc, bg=UI_CARD, fg=UI_FG, font=(FONT, -13), anchor="w").pack(side="left")
            tk.Label(row, text=format_hotkey(combo) or "未设置", bg=UI_INPUT, fg=UI_ACCENT,
                     font=("Consolas", -12, "bold"), padx=9, pady=2,
                     highlightthickness=1, highlightbackground=UI_BORDER).pack(side="right")

    # ---- 交互
    def _on_wheel(self, e):
        try:
            self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        except Exception:
            pass

    def _focus_self(self):
        if self._closed:
            return
        try:
            self.win.lift()
            self.win.focus_force()
        except Exception:
            pass

    def _toggle_key(self):
        if self.ent_key.cget("show"):
            self.ent_key.configure(show="")
            self.key_toggle_btn.configure(text="隐藏")
        else:
            self.ent_key.configure(show="•")
            self.key_toggle_btn.configure(text="显示")

    def _set_test(self, text, kind="muted"):
        color = {"ok": UI_OK, "err": UI_ERR, "warn": UI_WARN}.get(kind, UI_MUTED)
        self.test_lbl.configure(text=text, fg=color)
        if text and not self.test_lbl.winfo_ismapped():
            self.test_lbl.pack(fill="x", pady=(8, 0))

    def _hint(self, text, err=False):
        self.hint_lbl.configure(text=text, fg=UI_ERR if err else UI_MUTED)

    def test_connection(self):
        base = self.var_base.get().strip().rstrip("/")
        key = self.var_key.get().strip()
        model = self.var_model.get().strip()
        if not base or not model:
            self._set_test("请先填写接口地址和模型名称", "warn")
            return
        self.test_btn.configure(state="disabled")
        self._set_test("正在测试连接，请稍候…", "muted")
        res = {"done": False, "ok": False, "text": ""}

        def work():
            t0 = time.time()
            try:
                from translate import Translator
                tr = Translator(
                    providers=["openai"], timeout=5.0, cache_path=None,
                    openai_config={"base_url": base, "api_key": key, "model": model},
                )
                out = tr.translate("Press [E] to open the inventory.")
                res.update(ok=True, text=f"连接成功 · {time.time() - t0:.2f}s · 译文：{out.text}")
            except Exception as e:  # noqa: BLE001
                res.update(ok=False, text=f"连接失败：{e}")
            finally:
                res["done"] = True

        threading.Thread(target=work, daemon=True, name="settings-test").start()
        self._poll_test(res)

    def _poll_test(self, res):
        if self._closed:
            return
        if not res["done"]:
            self._poll_job = self.win.after(100, lambda: self._poll_test(res))
            return
        self._poll_job = None
        self.test_btn.configure(state="normal")
        if res["ok"]:
            self._set_test("✓ " + res["text"], "ok")
        else:
            self._set_test("✗ " + res["text"], "err")

    def save(self):
        base = self.var_base.get().strip().rstrip("/")
        key = self.var_key.get().strip()
        model = self.var_model.get().strip()
        if (base or key or model) and not (base and model):
            self._hint("接口地址和模型名称需要一起填写（只想用免费源请三项全部留空）", err=True)
            return
        values = {
            "openai": {"base_url": base, "api_key": key, "model": model},
            "recognition_mode": self.var_rec.get(),
            "display_mode": self.var_disp.get(),
        }
        try:
            ok = self.app.apply_settings(values)
        except Exception:
            log_error("保存设置失败\n" + traceback.format_exc())
            ok = False
        if ok:
            self.close()
        else:
            self._hint("保存失败，详见 error.log", err=True)

    def _select_region(self):
        self.close()
        self.root.after(140, self.app.start_select)

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        if getattr(self.app, "settings", None) is self:
            self.app.settings = None


# --------------------------------------------------------------------------- 应用
class App:
    def __init__(self, demo_seconds: float = 0):
        self.demo_seconds = demo_seconds
        self.cfg = load_config()
        # 识别区域只在本次运行内记住：每次启动都重新框选（不沿用 config.json 里可能残留的旧区域）
        self.cfg["region"] = None
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("实时屏幕翻译")
        self.q: queue.Queue = queue.Queue()

        self.translator = self._make_translator()

        self.worker = CaptureWorker(self.cfg, self.translator, self.q)
        self.sub_bar = SubtitleBar(self.root, self.cfg, self._on_bar_moved, self._popup_menu, actions={
            "select": self.start_select,
            "trigger": self.trigger_once,
            "settings": self.open_settings,
            "quit": self.quit,
        })
        self.overlay = OverlayPanel(self.root, self.cfg, self._popup_menu)

        self.selector: RegionSelector | None = None
        self.settings = None
        self.manual_hidden = False
        self.has_content = False
        self.last_source = ""
        self.last_activity = time.time()
        self._seq_seen = -1
        self._select_was_paused = False
        self._menu = None
        self._quitting = False

        if demo_seconds <= 0:
            self._register_hotkeys()
            self.worker.start()
            self._warmup_translator()
        self.root.after(40, self._poll)
        self.root.after(500, self._tick)

        if demo_seconds > 0:
            self.bar.show()
            self.bar.set_base_status("")
            self.bar.set_status("演示模式 · 仅预览字幕条样式", warn=False)
            self.bar.set_content("Hello, adventurer! The gate is locked from the inside.",
                                 "你好，冒险者！大门从里面锁上了。")
            self.root.after(int(demo_seconds * 1000), self.quit)
        else:
            # 每次启动都从空白开始：先显示底部控制条，稍后自动弹出框选遮罩
            self._show_idle_view()
            self.root.after(900, self.start_select)

    @property
    def bar(self):
        """当前生效的显示视图：字幕条或覆盖面板。演示模式固定用字幕条。"""
        if self.demo_seconds > 0:
            return self.sub_bar
        if self.cfg.get("display_mode") == "overlay":
            return self.overlay
        return self.sub_bar

    def _make_translator(self):
        from translate import Translator
        return Translator(
            providers=self.cfg.get("providers"),
            target=self.cfg.get("target_lang", "zh-CN"),
            timeout=float(self.cfg.get("translate_timeout", 3.5)),
            cache_path=CACHE_PATH,
            libre_urls=self.cfg.get("libre_urls") or None,
            libre_api_key=self.cfg.get("libre_api_key", ""),
            openai_config=self.cfg.get("openai") or None,
        )

    def _show_idle_view(self):
        """空闲视图：底部字幕条作为常驻控制条（状态 + 按钮）；覆盖模式下译文另由覆盖面板显示。"""
        self._refresh_status()
        if self._overlay_active():
            self.sub_bar.show()
            return
        self.bar.show()

    def _cancel_transient_status(self):
        """取消临时状态提示的定时器：新内容（翻译中/译文）到达时立即让位，不再等提示超时。"""
        for view in (self.sub_bar, self.overlay):
            job = getattr(view, "_status_job", None)
            if job is not None:
                try:
                    view.win.after_cancel(job)
                except Exception:
                    pass
                view._status_job = None

    def _notify(self, msg: str, transient_seconds: float = 0, warn: bool = False):
        """状态提示：覆盖模式统一显示在底部控制条上，不拉起整屏覆盖面板。"""
        view = self.sub_bar if self._overlay_active() else self.bar
        view.set_status(msg, transient_seconds=transient_seconds, warn=warn)

    def _warmup_translator(self):
        """启动时后台预热一次翻译：提前建好 HTTPS 连接，首批翻译不用再承担握手延迟。"""
        def run():
            try:
                self.translator.translate("OK")
            except Exception:
                pass
        threading.Thread(target=run, daemon=True, name="translate-warmup").start()

    # ---- 状态文案
    def _hk(self, name: str) -> str:
        hk = self.cfg.get("hotkeys", {})
        return format_hotkey(hk.get(name, ""))

    def _idle_text(self) -> str:
        r = self.cfg.get("region")
        if not r:
            return "就绪 · 点击「重新框选」选择要翻译的区域"
        if self.worker.paused:
            return "已暂停 · 右键菜单选「继续监听」恢复"
        l, t, w, h = [int(v) for v in r]
        if self.cfg.get("recognition_mode") == "manual":
            return f"区域已选好（{w}×{h}）· 点击「识别一次」翻译当前画面"
        return f"监听中 · 区域 {w}×{h} · 点击「识别一次」可立即重扫"

    def _refresh_status(self):
        if self.worker.paused and not self.manual_hidden:
            base = "已暂停 · 右键菜单选「继续监听」恢复" if self.cfg.get("region") else self._idle_text()
        elif self.has_content:
            base = ""
        else:
            base = self._idle_text()
        self.bar.set_base_status(base)
        if self.bar is not self.sub_bar:
            # 覆盖模式下底部字幕条是常驻控制条（状态 + 按钮），文案同步
            self.sub_bar.set_base_status(base)

    # ---- 事件循环
    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        if not self._quitting:
            self.root.after(40, self._poll)

    def _display_source(self) -> str:
        return self.last_source if self.cfg.get("show_source", True) else ""

    def _handle(self, kind: str, payload):
        if kind == "hotkey":  # 来自 keyboard 线程 -> 队列，在 Tk 主线程里执行
            self._on_hotkey(str(payload))
        elif kind == "ready":
            self._refresh_status()
        elif kind == "scanned":
            # 本轮识别结束但没有新内容（画面没变/OCR 异常）：收起"正在识别…"提示
            self._cancel_transient_status()
            self._refresh_status()
        elif kind == "toast":
            # 轻提示：只走底部控制条，不拉起覆盖面板
            self._notify(str(payload), transient_seconds=2.0)
        elif kind == "status":
            # 状态提示（未识别到文字等）短暂显示 2.5 秒后恢复为空闲文案
            self._notify(str(payload), transient_seconds=2.5)
        elif kind == "retrying":
            if int(payload.get("seq", 0) or 0) >= self._seq_seen:
                self._notify("接口繁忙，正在自动重试一次…", transient_seconds=3.0, warn=True)
        elif kind == "fatal":
            self.sub_bar.show()
            self._notify(str(payload), warn=True)
        elif kind == "pending":
            self._seq_seen = max(self._seq_seen, int(payload.get("seq", 0) or 0))
            self.has_content = True
            self.last_activity = time.time()
            self.last_source = payload.get("source", "")
            self._cancel_transient_status()
            self.bar.set_content(self._display_source(), "翻译中…")
            self._refresh_status()
            self._present_bar()
        elif kind == "result":
            if int(payload.get("seq", 0) or 0) < self._seq_seen:
                return  # 过期结果（画面文字已经变了），丢弃
            self.has_content = True
            self.last_activity = time.time()
            self.last_source = payload.get("source", "")
            self._cancel_transient_status()
            self.bar.set_content(self._display_source(), payload.get("translation", ""))
            self._refresh_status()
            self._present_bar()
        elif kind == "error":
            if int(payload.get("seq", 0) or 0) < self._seq_seen:
                return
            self.has_content = False
            self.last_source = ""
            self.bar.set_content("", "")
            self._refresh_status()
            if self._overlay_active():
                self.bar.hide()
            self._notify(payload.get("message", "翻译失败"), transient_seconds=5, warn=True)
        elif kind == "clear":
            self._seq_seen = max(self._seq_seen, int((payload or {}).get("seq", 0) or 0))
            self.has_content = False
            self.last_source = ""
            self.bar.set_content("", "")
            self._refresh_status()
            if self.cfg.get("display_mode") == "overlay" and self.demo_seconds <= 0:
                self.bar.hide()

    def _on_hotkey(self, name: str):
        if name == "select":
            self.start_select()
        elif name == "trigger":
            self.trigger_once()
        elif name == "toggle_pause":
            self.toggle_pause()
        elif name == "toggle_show":
            self.toggle_show()
        elif name == "font_up":
            self.change_font(2)
        elif name == "font_down":
            self.change_font(-2)
        elif name == "settings":
            self.open_settings()
        elif name == "quit":
            self.quit()

    def _present_bar(self):
        if self.manual_hidden:
            return
        if not self.bar.visible:
            self.bar.show()

    def _on_bar_moved(self):
        save_config(self.cfg)

    def _tick(self):
        try:
            if (self.has_content and not self.manual_hidden and not self.worker.paused
                    and float(self.cfg.get("auto_hide_seconds", 30)) > 0
                    and time.time() - self.last_activity > float(self.cfg.get("auto_hide_seconds", 30))):
                self.has_content = False
                self.bar.set_content("", "")
                self._refresh_status()
                if self._overlay_active():
                    self.bar.hide()
                self.worker.reset_displayed()
        except Exception:
            log_error("tick 异常\n" + traceback.format_exc())
        if not self._quitting:
            self.root.after(500, self._tick)

    # ---- 菜单
    def _build_menu(self) -> tk.Menu:
        hk = self.cfg.get("hotkeys", {})
        m = tk.Menu(self.root, tearoff=0, font=(FONT, -13))
        m.add_command(label="选择翻译区域", accelerator=hk.get("select", ""), command=self.start_select)
        m.add_command(label="立即识别一次", accelerator=hk.get("trigger", ""), command=self.trigger_once)
        m.add_command(label="继续监听" if self.worker.paused else "暂停监听",
                      accelerator=hk.get("toggle_pause", ""), command=self.toggle_pause)
        m.add_command(label="显示译文" if self.manual_hidden else "隐藏译文（同时暂停）",
                      accelerator=hk.get("toggle_show", ""), command=self.toggle_show)
        m.add_separator()
        m.add_command(label="放大译文字号", accelerator=hk.get("font_up", ""), command=lambda: self.change_font(2))
        m.add_command(label="缩小译文字号", accelerator=hk.get("font_down", ""), command=lambda: self.change_font(-2))
        self._show_source_var = tk.BooleanVar(value=bool(self.cfg.get("show_source", True)))
        m.add_checkbutton(label="在译文上方显示原文", variable=self._show_source_var, command=self.toggle_source)
        m.add_separator()
        m.add_command(label="设置…（Key / 识别模式 / 显示模式）",
                      accelerator=hk.get("settings", ""), command=self.open_settings)
        m.add_separator()
        m.add_command(label="退出", accelerator=hk.get("quit", ""), command=self.quit)
        return m

    def _popup_menu(self, x_root, y_root):
        if self._menu is not None:
            try:
                self._menu.destroy()
            except Exception:
                pass
        self._menu = self._build_menu()
        try:
            self._menu.tk_popup(int(x_root), int(y_root))
        finally:
            try:
                self._menu.grab_release()
            except Exception:
                pass

    # ---- 操作
    def start_select(self):
        if self.selector is not None or self.demo_seconds > 0:
            return
        self._select_was_paused = self.worker.paused
        self.worker.set_paused(True)
        self.bar.hide()
        if self.sub_bar.visible:
            self.sub_bar.hide()
        try:
            self.selector = RegionSelector(self.root, self._on_region_selected)
        except Exception:
            log_error("打开框选遮罩失败\n" + traceback.format_exc())
            self.selector = None
            self.worker.set_paused(self._select_was_paused)
            self._show_idle_view()

    def _overlay_active(self) -> bool:
        return self.cfg.get("display_mode") == "overlay" and self.demo_seconds <= 0

    def _on_region_selected(self, region):
        self.selector = None
        if region is None:
            self.worker.set_paused(self._select_was_paused)
            self.overlay.apply_config()
            self._show_idle_view()
            return
        l, t, w, h = [int(v) for v in region]
        self.cfg["region"] = [l, t, w, h]  # 只在本次运行内记住，不写盘
        self.manual_hidden = False
        self.has_content = False
        self.last_source = ""
        self.worker.set_region((l, t, w, h))
        self.worker.set_paused(False)
        self.overlay.apply_config()
        self.bar.set_content("", "")
        if self._overlay_active():
            self.bar.hide()  # 覆盖模式空闲时不占屏
        self._show_idle_view()
        if w * h > 1400000:
            msg = f"区域已设定 {w}×{h}（面积较大，识别会慢；只框文字所在小块会快很多）· 正在识别…"
        else:
            msg = f"区域已设定 {w}×{h} · 正在识别…"
        self._notify(msg, transient_seconds=3.0)
        # 框选完成立即识别一次，直接看译文；之后区域保留到退出，点「识别一次」可反复翻译
        self.worker.trigger_once()

    def toggle_pause(self):
        if not self.cfg.get("region"):
            self._notify("请先点击「重新框选」选择翻译区域", transient_seconds=2.5, warn=True)
            return
        new_paused = not self.worker.paused
        self.worker.set_paused(new_paused)
        if new_paused:
            msg = "已暂停 · 右键菜单选「继续监听」恢复"
            self._notify(msg, transient_seconds=3.0 if self._overlay_active() else 0, warn=True)
        else:
            self._refresh_status()
            if self._overlay_active() and self.has_content:
                self.bar.show()
            self._notify("继续监听", transient_seconds=1.5)

    def toggle_show(self):
        if self.manual_hidden:
            self.manual_hidden = False
            self.worker.set_paused(False)
            if self._overlay_active():
                if self.has_content:
                    self.bar.show()
                else:
                    self._notify("继续监听 · 点击「识别一次」翻译当前画面", transient_seconds=2.0)
            else:
                self.bar.show()
            self._refresh_status()
        else:
            self.manual_hidden = True
            self.worker.set_paused(True)
            self.bar.hide()

    def change_font(self, delta: int):
        self.cfg["font_size"] = max(14, min(72, int(self.cfg.get("font_size", 26)) + delta))
        self.sub_bar.apply_config()
        self.overlay.apply_config()
        save_config(self.cfg)
        self._notify(f"译文字号：{self.cfg['font_size']}", transient_seconds=1.5)

    def toggle_source(self):
        self.cfg["show_source"] = bool(self._show_source_var.get())
        save_config(self.cfg)
        if self.has_content:
            self.bar.set_content(self._display_source(), self.bar.trans_text)

    # ---- 立即识别 / 设置
    def trigger_once(self):
        if self.demo_seconds > 0:
            return
        if not self.cfg.get("region"):
            self._notify("请先点击「重新框选」选择翻译区域", transient_seconds=2.5, warn=True)
            return
        if self.worker.paused:
            self._notify("已暂停 · 右键菜单选「继续监听」后再识别", transient_seconds=2.5, warn=True)
            return
        self.worker.trigger_once()
        # 提示保持到出结果为止（pending/result 到达会立刻取消它并换成译文）
        self._notify("正在识别当前区域…", transient_seconds=10.0)

    def open_settings(self):
        if self.settings is not None:
            try:
                self.settings.win.deiconify()
                self.settings.win.lift()
                self.settings.win.focus_force()
                return
            except Exception:
                self.settings = None
        try:
            self.settings = SettingsDialog(self)
        except Exception:
            log_error("打开设置窗口失败\n" + traceback.format_exc())
            self.settings = None

    def apply_settings(self, values: dict) -> bool:
        """应用设置窗口传来的值：重建翻译器、切换识别/显示模式。"""
        oa = values.get("openai") or {}
        prev_display = self.cfg.get("display_mode", "bar")
        prev_rec = self.cfg.get("recognition_mode", "auto")

        self.cfg["openai"] = {
            "base_url": str(oa.get("base_url", "") or "").strip().rstrip("/"),
            "api_key": str(oa.get("api_key", "") or "").strip(),
            "model": str(oa.get("model", "") or "").strip(),
        }
        rec = values.get("recognition_mode")
        self.cfg["recognition_mode"] = "manual" if rec == "manual" else "auto"
        disp = values.get("display_mode")
        self.cfg["display_mode"] = "overlay" if disp == "overlay" else "bar"

        old_tr = self.translator
        try:
            old_tr.save(force=True)
        except Exception:
            pass
        try:
            self.translator = self._make_translator()
            self.worker.translator = self.translator
        except Exception:
            log_error("应用设置时重建翻译器失败\n" + traceback.format_exc())
            self.translator = old_tr
            self.worker.translator = old_tr
            return False

        save_config(self.cfg)

        if prev_rec != self.cfg["recognition_mode"]:
            self.worker.notify_mode_change()

        if prev_display != self.cfg["display_mode"]:
            self._switch_display(prev_display)

        self._refresh_status()
        if self.has_content and not self.manual_hidden:
            self._present_bar()
            if self._overlay_active():
                self.sub_bar.show()
        elif not self.manual_hidden:
            self._show_idle_view()
        self._notify("设置已保存", transient_seconds=2.0)
        if self.demo_seconds <= 0:
            self._warmup_translator()
        return True

    def _switch_display(self, prev_mode: str):
        new_mode = self.cfg.get("display_mode", "bar")
        old_view = self.overlay if prev_mode == "overlay" else self.sub_bar
        new_view = self.overlay if new_mode == "overlay" else self.sub_bar
        trans = old_view.trans_text if self.has_content else ""
        old_view.hide()
        new_view.apply_config()
        new_view.set_content(self._display_source() if self.has_content else "", trans)
        if new_mode == "overlay":
            # 覆盖模式：底部字幕条降级为常驻控制条（状态 + 按钮），译文由覆盖面板显示
            self.sub_bar.apply_config()
            self.sub_bar.set_content("", "")
            self._show_idle_view()
            if self.has_content and not self.manual_hidden:
                self.overlay.show()
        else:
            self.overlay.hide()
            self._show_idle_view()

    # ---- 热键
    def _register_hotkeys(self):
        try:
            import keyboard
        except Exception:
            log_error("keyboard 库不可用，热键失效\n" + traceback.format_exc())
            return
        hk = self.cfg.get("hotkeys", {})
        for name, combo in hk.items():
            if name not in ("select", "trigger", "toggle_pause", "toggle_show", "font_up", "font_down", "settings", "quit") or not combo:
                continue
            try:
                keyboard.add_hotkey(combo, lambda n=name: self.q.put(("hotkey", n)))
            except Exception:
                log_error(f"注册热键失败 {name}={combo}\n" + traceback.format_exc())

    # ---- 退出
    def quit(self):
        if self._quitting:
            return
        self._quitting = True
        try:
            self.worker.stop()
        except Exception:
            pass
        try:
            self.translator.save(force=True)
        except Exception:
            pass
        try:
            import keyboard
            keyboard.unhook_all()
        except Exception:
            pass
        save_config(self.cfg)
        try:
            self.root.destroy()
        except Exception:
            pass
        print("[exit] 已退出")


# --------------------------------------------------------------------------- 自测（无窗口）
def run_selftest() -> int:
    # 打包成 exe 后没有控制台：同时把自测输出写进 exe 同目录的 selftest.log
    orig_stdout = sys.stdout
    log_f = None
    if getattr(sys, "frozen", False):
        try:
            log_f = open(os.path.join(APP_DIR, "selftest.log"), "w", encoding="utf-8")
            sys.stdout = log_f
        except Exception:
            log_f = None
    try:
        return _run_selftest()
    finally:
        if log_f:
            sys.stdout = orig_stdout
            log_f.close()


def _run_selftest() -> int:
    print("== 1. 依赖检查 ==")
    ok = True
    for mod in ("tkinter", "mss", "numpy", "cv2", "requests", "keyboard", "rapidocr_onnxruntime", "PIL"):
        try:
            __import__(mod)
            print(f"  [OK]   {mod}")
        except Exception as e:
            ok = False
            print(f"  [FAIL] {mod}: {e}")

    print("== 2. OCR 识别（合成深色对话框：中文 + 英文 + 按键提示）==")
    try:
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
        from rapidocr_onnxruntime import RapidOCR

        img = Image.new("RGB", (860, 160), (20, 22, 28))
        d = ImageDraw.Draw(img)
        try:
            f_cn = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 26)
        except Exception:
            f_cn = ImageFont.load_default()
        try:
            f_en = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 24)
        except Exception:
            f_en = ImageFont.load_default()
        d.text((18, 16), "任务完成！请前往下一个区域。", font=f_cn, fill=(235, 235, 235))
        d.text((18, 64), "Hello, adventurer! The gate is locked from the inside.", font=f_en, fill=(200, 200, 200))
        d.text((18, 112), "Press [E] to open the inventory", font=f_en, fill=(255, 210, 90))
        arr = np.array(img)[:, :, ::-1].copy()
        ocr = RapidOCR()
        t0 = time.time()
        res, _ = ocr(arr)
        text = merge_ocr_text(res, 0.5)
        print(f"  耗时 {time.time() - t0:.2f}s")
        print(f"  合并文本: {text}")
        for kw in ("任务完成", "gate is locked", "inventory"):
            if kw not in text:
                ok = False
                print(f"  [FAIL] 缺少预期片段: {kw!r}")
    except Exception:
        ok = False
        print("  [FAIL] OCR 自测异常")
        traceback.print_exc()

    print("== 3. 翻译自测 ==")
    try:
        from translate import Translator
        _cfg = load_config()
        tr = Translator(providers=_cfg.get("providers"), timeout=3.5,
                        openai_config=_cfg.get("openai") or None,
                        libre_urls=_cfg.get("libre_urls") or None)
        t0 = time.time()
        res = tr.translate("Press [E] to open the inventory.")
        print(f"  [OK]   {time.time() - t0:.2f}s  provider={res.provider}  -> {res.text}")
        if not res.text.strip():
            ok = False
    except Exception as e:
        ok = False
        print(f"  [FAIL] {type(e).__name__}: {e}")

    print("== 4. 配置读写 ==")
    try:
        cfg = load_config()
        _ = cfg["font_size"], cfg["hotkeys"]["select"]
        print("  [OK]   config.json 可读取" if os.path.exists(CONFIG_PATH) else "  [OK]   使用默认配置（首次运行会生成）")
    except Exception as e:
        ok = False
        print(f"  [FAIL] {e}")

    print("\n自测结果:", "全部通过" if ok else "存在失败项（见上）")
    return 0 if ok else 1


def acquire_single_instance() -> bool:
    """Windows 单实例互斥锁。已有实例在运行时提示并返回 False，避免重复启动叠出多个进程/重复热键。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
        handle = k32.CreateMutexW(None, False, "ScreenTranslator_SingleInstance_Mutex")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            try:
                cfg = load_config()
                hk = cfg.get("hotkeys", {})
                msg = ("实时屏幕翻译已经在运行中。\n\n"
                       f"· 立即识别一次：{format_hotkey(hk.get('trigger', ''))}\n"
                       f"· 重新框选区域：{format_hotkey(hk.get('select', ''))}\n"
                       f"· 打开设置：{format_hotkey(hk.get('settings', ''))}\n"
                       f"· 退出程序：{format_hotkey(hk.get('quit', ''))}\n\n"
                       "如果之前看不到任何窗口，请按上面的热键呼出，"
                       "或先按退出热键结束旧实例后再启动。")
            except Exception:
                msg = "实时屏幕翻译已经在运行中。"
            ctypes.windll.user32.MessageBoxW(None, msg, "实时屏幕翻译", 0x40)  # MB_ICONINFORMATION
            return False
    except Exception:
        log_error("单实例检查失败\n" + traceback.format_exc())
    return True


def main():
    parser = argparse.ArgumentParser(description="实时屏幕翻译")
    parser.add_argument("--selftest", action="store_true", help="不开窗口，自测 依赖/OCR/翻译")
    parser.add_argument("--demo", type=float, default=0, help="只展示字幕条样式 N 秒后退出")
    args = parser.parse_args()

    if args.selftest:
        sys.exit(run_selftest())

    if args.demo <= 0 and not acquire_single_instance():
        sys.exit(0)

    enable_dpi_awareness()
    app = App(demo_seconds=args.demo)
    try:
        app.root.mainloop()
    except KeyboardInterrupt:
        app.quit()


if __name__ == "__main__":
    main()
