"""BandoriOneStop 原生桌面 UI（tkinter）。

不启动 HTTP 服务、不打开浏览器；直接调用 device / runner / vision 核心模块。
界面为自绘浅色主题：渐变顶栏 + 圆角渐变按钮 + 卡片布局 + 深色日志终端。
"""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, simpledialog, ttk

from PIL import Image, ImageDraw, ImageTk

from engine.device import ADBDevice, DEFAULT_ADB, DEFAULT_MANAGER, list_mumu_devices
from engine.presets import PRESETS, TEMPLATE_HINTS
from engine.maa_engine import MaaEngine as Runner  # 底层换成 MaaFramework，接口不变
from engine.vision import crop_template, template_names

# ---------- 打包后的资源路径 ----------
FROZEN = getattr(sys, "frozen", False)
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if FROZEN:
    USER_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "BandoriOneStop"
    USER_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH = USER_DIR / "config.json"
    TEMPLATES_DIR = USER_DIR / "templates"
    if not TEMPLATES_DIR.exists():
        import shutil
        shutil.copytree(ROOT / "templates", TEMPLATES_DIR)
else:
    USER_DIR = ROOT
    CONFIG_PATH = ROOT / "config.json"
    TEMPLATES_DIR = ROOT / "templates"

DEFAULT_CONFIG = {
    "adb_path": DEFAULT_ADB,
    "manager_path": DEFAULT_MANAGER,
    "serial": "127.0.0.1:16480",
    "threshold": 0.85,
    "step_interval_ms": 250,
    "templates_dir": str(TEMPLATES_DIR),
    "theme": "light",
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    cfg["templates_dir"] = str(TEMPLATES_DIR)
    return cfg


def save_config(cfg):
    cfg = dict(cfg)
    cfg["templates_dir"] = str(TEMPLATES_DIR)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


config = load_config()
device = ADBDevice(config["adb_path"], config.get("serial"))
runner = Runner(device, config)


def dbg(msg):
    """写诊断日志，便于排查 exe 环境下的设备连接问题。"""
    try:
        from datetime import datetime
        with open(USER_DIR / "debug.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except Exception:
        pass


# ---------- 视觉规范：浅色 / 深色两套色板 ----------
THEMES = {
    "light": {
        "title": "浅色",
        "bg": "#F6F3FA", "card": "#FFFFFF", "border": "#E4DBF0",
        "text": "#221C2C", "text2": "#6B6379", "text3": "#9C94AA",
        "primary": "#A646E0", "primary_dark": "#8B2FC9", "accent": "#E8508F",
        "soft": "#F7EFFD", "success": "#12A150", "danger": "#DC3E4B",
        "log_bg": "#1A1622", "preview_bg": "#171320", "input_bg": "#FBF8FE",
        "check_off": "#DCD3E9",
        "row_sel": "#F5E9FE", "row_sel_fg": "#8B2FC9",
        "scroll": "#E4DBF0", "scroll_active": "#D2C4E4", "scroll_arrow": "#B7AAC9",
        "input_disabled": "#F4F0F8", "input_border_hover": "#CFB7E8",
        "input_arrow_disabled": "#C6BED2",
        "btn": {
            "primary": dict(grad=("#AA42E4", "#E8508F"), fg="#FFFFFF"),
            "primary_hover": dict(grad=("#BA52F0", "#F26C9E"), fg="#FFFFFF"),
            "soft": dict(fill="#F4E9FD", fg="#8B2FC9"),
            "soft_hover": dict(fill="#EBD9FB", fg="#7A20B8"),
            "ghost": dict(fill="#FFFFFF", fg="#463E52", border="#DBD2E8"),
            "ghost_hover": dict(fill="#FAF6FE", fg="#8B2FC9", border="#C7AEE3"),
            "danger": dict(fill="#FDEBED", fg="#C92F3C"),
            "danger_hover": dict(fill="#FBDCE0", fg="#B72532"),
            "disabled": dict(fill="#F2EDF7", fg="#B7AFC4"),
        },
    },
    "dark": {
        "title": "深色",
        "bg": "#120E18", "card": "#211B2C", "border": "#352B47",
        "text": "#F3EDFA", "text2": "#AFA4C2", "text3": "#7C7190",
        "primary": "#C478F2", "primary_dark": "#DDA6FF", "accent": "#FF70B0",
        "soft": "#2A2238", "success": "#4CD99A", "danger": "#FF7D8C",
        "log_bg": "#0E0B13", "preview_bg": "#0B0910", "input_bg": "#1A1524",
        "check_off": "#3A3149",
        "row_sel": "#392A50", "row_sel_fg": "#F0D6FF",
        "scroll": "#3B3050", "scroll_active": "#51426B", "scroll_arrow": "#6E5E88",
        "input_disabled": "#241E30", "input_border_hover": "#5C4A7C",
        "input_arrow_disabled": "#5A506B",
        "btn": {
            "primary": dict(grad=("#C06CF2", "#FF6FA8"), fg="#FFFFFF"),
            "primary_hover": dict(grad=("#CE7EF8", "#FF86B6"), fg="#FFFFFF"),
            "soft": dict(fill="#33243F", fg="#E0B6FF"),
            "soft_hover": dict(fill="#3E2C4E", fg="#F0CBFF"),
            "ghost": dict(fill="#241D31", fg="#DCD2EC", border="#3A3150"),
            "ghost_hover": dict(fill="#2C2440", fg="#E7B4FF", border="#5B4A7C"),
            "danger": dict(fill="#3A1F26", fg="#FF8E9C"),
            "danger_hover": dict(fill="#48262F", fg="#FFA6B1"),
            "disabled": dict(fill="#2A2436", fg="#6B617E"),
        },
    },
}

# 日志终端两套主题都保持深底，只换背景深浅，tag 配色固定
LOG_TAGS = {
    "time": "#6E6484", "info": "#E7E0F1", "warn": "#F5C264",
    "error": "#FF8090", "tap": "#7FD0F5", "success": "#7BE0A8",
    "placeholder": "#5F5878",
}
LOG_TEXT = "#E7E0F1"
LOG_SEL = "#4B3A66"


def _theme_state(name):
    """把色板展开成模块级变量，绘图代码直接用全局名字取色。"""
    p = THEMES.get(name) or THEMES["light"]
    return {
        "BG": p["bg"], "CARD": p["card"], "BORDER": p["border"],
        "TEXT": p["text"], "TEXT2": p["text2"], "TEXT3": p["text3"],
        "PRIMARY": p["primary"], "PRIMARY_DARK": p["primary_dark"],
        "ACCENT": p["accent"], "SOFT": p["soft"],
        "SUCCESS": p["success"], "DANGER": p["danger"],
        "LOG_BG": p["log_bg"], "PREVIEW_BG": p["preview_bg"], "INPUT_BG": p["input_bg"],
        "CHECK_OFF": p["check_off"],
        "ROW_SEL": p["row_sel"], "ROW_SEL_FG": p["row_sel_fg"],
        "SCROLL": p["scroll"], "SCROLL_ACTIVE": p["scroll_active"],
        "SCROLL_ARROW": p["scroll_arrow"],
        "INPUT_DISABLED": p["input_disabled"],
        "INPUT_BORDER_HOVER": p["input_border_hover"],
        "INPUT_ARROW_DISABLED": p["input_arrow_disabled"],
        "BTN_STYLES": p["btn"],
    }


THEME = config.get("theme", "light")
if THEME not in THEMES:
    THEME = "light"
globals().update(_theme_state(THEME))


def apply_palette(name):
    """切换全局色板（调用方负责重建界面）。"""
    global THEME
    if name not in THEMES:
        name = "light"
    THEME = name
    globals().update(_theme_state(name))

F_TITLE = ("Microsoft YaHei UI", 19, "bold")
F_H2 = ("Microsoft YaHei UI", 11, "bold")
F_BODY = ("Microsoft YaHei UI", 10)
F_SMALL = ("Microsoft YaHei UI", 9)
F_TINY = ("Microsoft YaHei UI", 8)
F_LOG = ("Microsoft YaHei UI", 9)

HEADER_H = 96

# 任务展示顺序与一句话说明
TASK_ORDER = ["daily_stamina", "daily_reward", "free_gacha", "auto_play", "upgrade", "story", "gift_only"]
SHORT_DESC = {
    "daily_stamina": "清 Live Boost",
    "daily_reward": "礼物箱 + 任务奖励",
    "free_gacha": "每日 3 次免费招募",
    "auto_play": "自动演出 · 领结算",
    "upgrade": "乐队 → 培养 → 练习",
    "story": "跳过主线 / 活动剧情",
    "gift_only": "礼物箱 · 快速验证",
}


# ---------- 绘图工具 ----------
def _rgb(c):
    if isinstance(c, tuple):
        return c[:3]
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _rr_points(x0, y0, x1, y1, r):
    return [
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
        x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
        x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    ]


def make_pill(w, h, radius, fill=None, grad=None, alpha=255, border=None, bw=1, ss=3):
    """生成抗锯齿圆角图片（可渐变或半透明）。"""
    w = max(int(w), 2)
    h = max(int(h), 2)
    W, H = w * ss, h * ss
    if grad:
        x = np.linspace(0, 1, W)[None, :]
        y = np.linspace(0, 1, H)[:, None]
        t = np.clip(x * 0.45 + y * 0.55, 0, 1)[..., None]
        c1 = np.array(_rgb(grad[0]), float)
        c2 = np.array(_rgb(grad[1]), float)
        arr = c1 * (1 - t) + c2 * t
        img = Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")
    else:
        img = Image.new("RGBA", (W, H), _rgb(fill) + (255,))

    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, H - 1], radius=radius * ss, fill=255)
    if alpha < 255:
        mask = Image.eval(mask, lambda v: v * alpha // 255)
    img.putalpha(mask)

    if border:
        d = ImageDraw.Draw(img)
        d.rounded_rectangle(
            [0, 0, W - 1, H - 1], radius=radius * ss,
            outline=_rgb(border) + (255,), width=max(1, int(bw * ss)),
        )
    return img.resize((w, h), Image.Resampling.LANCZOS)


def make_banner(w, h, dark=False):
    """顶栏渐变：浅色主题粉 → 紫；深色主题压暗成深紫 → 暗玫红，避免刺眼。"""
    w = max(int(w), 4)
    h = max(int(h), 4)
    x = np.linspace(0, 1, w)[None, :]
    t = np.clip(0.06 + x * 0.94, 0, 1)[..., None]
    if dark:
        c1 = np.array((78, 30, 104), float)
        c2 = np.array((122, 34, 96), float)
    else:
        c1 = np.array((255, 112, 182), float)
        c2 = np.array((128, 74, 240), float)
    arr = c1 * (1 - t) + c2 * t
    arr = np.broadcast_to(arr, (h, w, 3)).copy()

    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    d = np.sqrt(((xx - w * 0.10) / (w * 0.55)) ** 2 + ((yy - h * 0.05) / (h * 1.25)) ** 2)
    glow = (np.clip(1 - d, 0, 1) ** 2 * (0.16 if dark else 0.30))[..., None]
    arr = arr * (1 - glow) + 255 * glow

    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def make_theme_preview(pal, w, h, selected=False):
    """设置页里的主题缩略图：渐变顶栏 + 卡片 + 文本线 + 主色按钮。"""
    ss = 2
    W, H = max(int(w), 8) * ss, max(int(h), 8) * ss
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=13 * ss,
                        fill=_rgb(pal["bg"]) + (255,))

    # 顶部渐变条（只圆上面两角）
    grad = make_banner(W, int(34 * ss), dark=(pal is THEMES.get("dark")))
    mask = Image.new("L", grad.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, int(34 * ss) * 2],
                                           radius=13 * ss, fill=255)
    img.paste(grad, (0, 0), mask)

    # 头像圆 + 标题线
    d.ellipse([14 * ss, 10 * ss, 38 * ss, 34 * ss], fill=(255, 255, 255, 220))
    d.rounded_rectangle([48 * ss, 15 * ss, 132 * ss, 21 * ss], radius=3 * ss,
                        fill=(255, 255, 255, 235))
    d.rounded_rectangle([48 * ss, 25 * ss, 104 * ss, 30 * ss], radius=2 * ss,
                        fill=(255, 255, 255, 150))

    # 卡片
    d.rounded_rectangle([12 * ss, 46 * ss, W - 12 * ss, H - 13 * ss], radius=7 * ss,
                        fill=_rgb(pal["card"]) + (255,),
                        outline=_rgb(pal["border"]) + (255,), width=max(1, ss))
    d.rounded_rectangle([24 * ss, 57 * ss, 86 * ss, 64 * ss], radius=3 * ss,
                        fill=_rgb(pal["text"]) + (255,))
    d.rounded_rectangle([24 * ss, 72 * ss, 150 * ss, 78 * ss], radius=3 * ss,
                        fill=_rgb(pal["text3"]) + (255,))
    d.rounded_rectangle([24 * ss, 72 * ss, 96 * ss, 78 * ss], radius=3 * ss,
                        fill=_rgb(pal["text2"]) + (255,))
    # 主色按钮 + 勾选框
    d.rounded_rectangle([24 * ss, 88 * ss, 92 * ss, 104 * ss], radius=7 * ss,
                        fill=_rgb(pal["primary"]) + (255,))
    d.rounded_rectangle([104 * ss, 89 * ss, 118 * ss, 103 * ss], radius=4 * ss,
                        fill=_rgb(pal["primary"]) + (255,))
    d.rounded_rectangle([124 * ss, 72 * ss, 158 * ss, 78 * ss], radius=3 * ss,
                        fill=_rgb(pal["text3"]) + (200,))

    if selected:
        d.rounded_rectangle([1, 1, W - 2, H - 2], radius=13 * ss,
                            outline=_rgb(pal["primary"]) + (255,), width=2 * ss)
    else:
        d.rounded_rectangle([0, 0, W - 1, H - 1], radius=13 * ss,
                            outline=_rgb(pal["border"]) + (255,), width=ss)
    return img.resize((max(int(w), 8), max(int(h), 8)), Image.Resampling.LANCZOS)


def _parent_bg(widget, fallback=CARD):
    try:
        return widget.cget("bg")
    except Exception:
        return fallback


class PillButton(tk.Canvas):
    """圆角按钮：渐变 / 纯色 / 描边，带 hover 与禁用态。"""

    def __init__(self, master, text="", command=None, kind="primary", height=40, width=140,
                 radius=None, font=None, bg=None):
        bg = bg if bg is not None else _parent_bg(master)
        super().__init__(master, height=height, width=width, bg=bg,
                         highlightthickness=0, bd=0, takefocus=0)
        self._text = text
        self._command = command
        self._kind = kind
        self._radius = radius if radius is not None else min(12, height // 2)
        self._font = font or F_BODY
        self._enabled = True
        self._hover = False
        self._img = None
        self._pressed = False
        self.bind("<Configure>", lambda e: self._render())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._render()

    def _spec(self):
        if not self._enabled:
            return BTN_STYLES["disabled"]
        base = self._kind
        if self._hover and (self._kind + "_hover") in BTN_STYLES:
            base = self._kind + "_hover"
        return BTN_STYLES.get(base, BTN_STYLES["ghost"])

    def _render(self):
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 2 or h <= 2:
            w, h = int(self["width"]), int(self["height"])
        spec = self._spec()
        img = make_pill(w, h, self._radius,
                        fill=spec.get("fill"), grad=spec.get("grad"),
                        border=spec.get("border"))
        self._img = ImageTk.PhotoImage(img)
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._img)
        self.create_text(w / 2, h / 2 + (1 if self._pressed else 0),
                         text=self._text, fill=spec["fg"], font=self._font)

    def _on_enter(self, _e=None):
        if not self._enabled:
            return
        self._hover = True
        self.configure(cursor="hand2")
        self._render()

    def _on_leave(self, _e=None):
        self._hover = False
        self._pressed = False
        self._render()

    def _on_press(self, _e=None):
        if not self._enabled:
            return
        self._pressed = True
        self._render()

    def _on_release(self, _e=None):
        was = self._pressed
        self._pressed = False
        self._render()
        if was and self._enabled and self._command:
            self._command()

    def set_enabled(self, on: bool):
        if self._enabled == on:
            return
        self._enabled = bool(on)
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self._render()

    def set_text(self, text):
        self._text = text
        self._render()


class TaskRow(tk.Frame):
    """任务勾选行：自绘复选框 + 名称 + 右侧简述。"""

    def __init__(self, master, title, desc, var, on_change=None):
        super().__init__(master, bg=CARD, cursor="hand2")
        self.var = var
        self.on_change = on_change
        self.box = tk.Canvas(self, width=20, height=20, bg=CARD, highlightthickness=0, bd=0)
        self.box.pack(side="left", padx=(2, 10))
        self.title = tk.Label(self, text=title, bg=CARD, fg=TEXT, font=F_BODY, cursor="hand2")
        self.title.pack(side="left")
        self.desc = tk.Label(self, text=desc, bg=CARD, fg=TEXT3, font=F_TINY, anchor="e", cursor="hand2")
        self.desc.pack(side="right", padx=(8, 4))

        for w in (self, self.box, self.title, self.desc):
            w.bind("<Button-1>", self._toggle)
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        self._paint()

    def _paint(self):
        on = bool(self.var.get())
        self.box.delete("all")
        if on:
            self.box.create_polygon(_rr_points(1, 1, 19, 19, 5), smooth=True,
                                    fill=PRIMARY, outline="")
            self.box.create_line(6, 10.5, 9, 14, 14.5, 7, fill="#FFFFFF", width=2,
                                 capstyle="round", joinstyle="round")
        else:
            self.box.create_polygon(_rr_points(1, 1, 19, 19, 5), smooth=True,
                                    fill=CHECK_OFF, outline="")
            self.box.create_polygon(_rr_points(2.4, 2.4, 17.6, 17.6, 4.2), smooth=True,
                                    fill=CARD, outline="")
        self.title.configure(fg=TEXT if on else TEXT2)

    def _toggle(self, _e=None):
        self.var.set(not self.var.get())
        self._paint()
        if self.on_change:
            self.on_change()

    def _enter(self, _e=None):
        for w in (self, self.box, self.title, self.desc):
            w.configure(bg=SOFT)
        self._paint()

    def _leave(self, _e=None):
        for w in (self, self.box, self.title, self.desc):
            w.configure(bg=CARD)
        self._paint()

    def refresh(self):
        self._paint()


class CheckRow(tk.Frame):
    """自绘复选框：避免 ttk 原生 indicator 在深色主题下出现白底方块。"""

    def __init__(self, master, text, var, bg=None, font=None):
        bg = bg or CARD
        super().__init__(master, bg=bg, cursor="hand2")
        self.var = var
        self.box = tk.Canvas(self, width=18, height=18, bg=bg, highlightthickness=0, bd=0)
        self.box.pack(side="left", padx=(0, 9))
        self.lbl = tk.Label(self, text=text, bg=bg, fg=TEXT2, font=font or F_SMALL, cursor="hand2")
        self.lbl.pack(side="left")
        for w in (self, self.box, self.lbl):
            w.bind("<Button-1>", self._toggle)
        self.paint()

    def paint(self):
        on = bool(self.var.get())
        self.box.delete("all")
        if on:
            self.box.create_polygon(_rr_points(1, 1, 17, 17, 4.5), smooth=True,
                                    fill=PRIMARY, outline="")
            self.box.create_line(5, 9.2, 7.8, 12.5, 13, 6.2, fill="#FFFFFF", width=2,
                                 capstyle="round", joinstyle="round")
        else:
            self.box.create_polygon(_rr_points(1, 1, 17, 17, 4.5), smooth=True,
                                    fill=CHECK_OFF, outline="")
            self.box.create_polygon(_rr_points(2.3, 2.3, 15.7, 15.7, 3.6), smooth=True,
                                    fill=CARD, outline="")
        self.lbl.configure(fg=TEXT2 if on else TEXT3)

    def _toggle(self, _e=None):
        self.var.set(not self.var.get())
        self.paint()


class ThemeCard(tk.Canvas):
    """主题选择卡：缩略图 + 名称，点击即切换。"""

    def __init__(self, master, name, on_pick=None, width=252, height=132, selected=False):
        bg = _parent_bg(master)
        super().__init__(master, width=width, height=height + 24, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._name = name
        self._on_pick = on_pick
        self._cw, self._ch = width, height
        self._selected = bool(selected)
        self._img = None
        self.bind("<Button-1>", self._pick)
        self._render()

    def _render(self):
        pal = THEMES[self._name]
        self.delete("all")
        self._img = ImageTk.PhotoImage(make_theme_preview(pal, self._cw, self._ch, self._selected))
        self.create_image(0, 0, anchor="nw", image=self._img)
        self.create_text(self._cw / 2, self._ch + 12,
                         text=pal.get("title", self._name),
                         fill=TEXT if self._selected else TEXT2, font=F_SMALL)
        if self._selected:
            self.create_oval(self._cw - 34, 10, self._cw - 14, 30,
                             fill=pal["primary"], outline="")
            self.create_line(self._cw - 29, 20, self._cw - 25.5, 23.5, self._cw - 19, 16.5,
                             fill="#FFFFFF", width=2, capstyle="round", joinstyle="round")

    def set_selected(self, on):
        self._selected = bool(on)
        self._render()

    def _pick(self, _e=None):
        if self._on_pick:
            self._on_pick(self._name)


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("BandoriOneStop  ·  BangDream 一条龙")
        root.geometry("1280x880")
        root.minsize(1120, 780)
        root.configure(bg=BG)

        self.task_vars = {
            tid: tk.BooleanVar(value=tid in ("daily_reward", "free_gacha", "daily_stamina"))
            for tid in PRESETS
        }
        self.dry_var = tk.BooleanVar(value=False)
        self.auto_shot_var = tk.BooleanVar(value=True)
        self.last_log_n = 0
        self.shot_bytes = None
        self.shot_photo = None
        self.shot_scale = 1.0
        self.drag_start = None
        self.drag_item = None
        self.suggested_name = ""
        self.devices = []
        self.connected = False
        self.current_tab = 0
        self._banner_w = 0
        self._banner_img = None
        self._status_img = None
        self._avatar_img = None
        self._status_state = None
        self._log_rows = 0

        # 设置项（跨页共享，主题重建后仍然保留）
        self.threshold = tk.DoubleVar(value=float(config["threshold"]))
        self.interval = tk.IntVar(value=int(config["step_interval_ms"]))
        self.adb_var = tk.StringVar(value=config.get("adb_path", DEFAULT_ADB))
        self.save_btn = None
        self.theme_cards = {}
        self.log_text = None

        self._setup_style()
        self.build_ui()
        self.refresh_devices()
        self.refresh_templates()
        self.refresh_shot()
        self._sync_task_summary()
        self.poll()
        self.schedule_shot()
        threading.Thread(target=self._probe_loop, daemon=True).start()

    # ---------- 样式 ----------
    def _setup_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", background=BG, foreground=TEXT, font=F_BODY, borderwidth=0)
        style.configure("TCombobox",
                        fieldbackground=CARD, background=CARD, foreground=TEXT,
                        bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD,
                        arrowcolor=PRIMARY, arrowsize=13, padding=(9, 6))
        style.map("TCombobox",
                  fieldbackground=[("readonly", CARD), ("disabled", INPUT_DISABLED)],
                  foreground=[("disabled", TEXT3)],
                  bordercolor=[("focus", PRIMARY), ("hover", INPUT_BORDER_HOVER)],
                  arrowcolor=[("disabled", INPUT_ARROW_DISABLED), ("active", PRIMARY)])
        style.configure("TSpinbox",
                        fieldbackground=CARD, background=CARD, foreground=TEXT,
                        bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD,
                        arrowcolor=PRIMARY, arrowsize=11, padding=(6, 4))
        style.map("TSpinbox",
                  bordercolor=[("focus", PRIMARY), ("hover", INPUT_BORDER_HOVER)],
                  fieldbackground=[("readonly", CARD), ("disabled", INPUT_DISABLED)],
                  foreground=[("disabled", TEXT3)],
                  arrowcolor=[("disabled", INPUT_ARROW_DISABLED), ("active", PRIMARY)])

        style.configure("Tpl.Treeview",
                        background=CARD, fieldbackground=CARD, foreground=TEXT,
                        rowheight=29, borderwidth=0, relief="flat", font=F_SMALL,
                        lightcolor=CARD, darkcolor=CARD, bordercolor=CARD)
        # 剥掉 clam 的 field 边框元素，否则深色下会留一圈亮边
        try:
            style.layout("Tpl.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        except Exception:
            pass
        style.configure("Tpl.Treeview.Heading",
                        background=CARD, foreground=TEXT3, borderwidth=0,
                        relief="flat", font=F_TINY, padding=(4, 6),
                        lightcolor=CARD, darkcolor=CARD, bordercolor=CARD)
        style.map("Tpl.Treeview.Heading",
                  background=[("active", CARD)],
                  lightcolor=[("active", CARD)], darkcolor=[("active", CARD)])
        style.map("Tpl.Treeview",
                  background=[("selected", ROW_SEL)],
                  foreground=[("selected", ROW_SEL_FG)])

        style.configure("Card.Vertical.TScrollbar",
                        background=SCROLL, troughcolor=CARD, bordercolor=CARD,
                        arrowcolor=SCROLL_ARROW, relief="flat", arrowsize=10, width=9)
        style.map("Card.Vertical.TScrollbar", background=[("active", SCROLL_ACTIVE)])
        style.configure("Dark.Vertical.TScrollbar",
                        background="#3B3050", troughcolor=LOG_BG, bordercolor=LOG_BG,
                        arrowcolor="#6E5E88", relief="flat", arrowsize=10, width=9)
        style.map("Dark.Vertical.TScrollbar", background=[("active", "#51426B")])

        # 下拉列表
        self.root.option_add("*TCombobox*Listbox.background", CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ROW_SEL)
        self.root.option_add("*TCombobox*Listbox.selectForeground", ROW_SEL_FG)
        self.root.option_add("*TCombobox*Listbox.font", F_SMALL)

    # ---------- 主框架 ----------
    def build_ui(self):
        self.header = tk.Canvas(self.root, height=HEADER_H, bg=PRIMARY,
                                highlightthickness=0, bd=0)
        self.header.pack(fill="x")
        self.header.bind("<Configure>", self._draw_header)
        self._avatar_img = self._make_avatar(56)

        self.tabbar = tk.Frame(self.root, bg=BG)
        self.tabbar.pack(fill="x", padx=20, pady=(6, 0))
        self.tabs = []
        for i, label in enumerate(["控制台", "截图 / 模板采集", "设置"]):
            holder = tk.Frame(self.tabbar, bg=BG, cursor="hand2")
            holder.pack(side="left", padx=(0, 24))
            lbl = tk.Label(holder, text=label, bg=BG, fg=TEXT3, font=F_H2,
                           padx=2, pady=9, cursor="hand2")
            lbl.pack()
            ind = tk.Frame(holder, bg=BG, height=3, width=52)
            ind.pack()
            for w in (holder, lbl):
                w.bind("<Button-1>", lambda e, i=i: self.select_tab(i))
            self.tabs.append((lbl, ind))

        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=18, pady=(14, 16))

        self.page_console = tk.Frame(self.body, bg=BG)
        self.page_capture = tk.Frame(self.body, bg=BG)
        self.page_settings = tk.Frame(self.body, bg=BG)
        self.pages = (self.page_console, self.page_capture, self.page_settings)
        self.build_console(self.page_console)
        self.build_capture(self.page_capture)
        self.build_settings(self.page_settings)
        self.select_tab(self.current_tab)

    def select_tab(self, idx):
        self.current_tab = idx
        for i, (lbl, ind) in enumerate(self.tabs):
            on = i == idx
            lbl.configure(fg=PRIMARY if on else TEXT3,
                          font=("Microsoft YaHei UI", 11, "bold") if on else ("Microsoft YaHei UI", 11))
            ind.configure(bg=PRIMARY if on else BG)
        for pg in self.pages:
            pg.pack_forget()
        self.pages[idx].pack(fill="both", expand=True)

    def _make_avatar(self, size):
        out = None
        try:
            src = ROOT / "assets" / "avatar.png"
            if src.exists():
                im = Image.open(src).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                mask = Image.new("L", (size, size), 0)
                ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
                out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                out.paste(im, (0, 0), mask)
                ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                ImageDraw.Draw(ring).ellipse([1.5, 1.5, size - 2.5, size - 2.5],
                                             outline=(255, 255, 255, 235), width=2)
                out = Image.alpha_composite(out, ring)
        except Exception:
            out = None
        return ImageTk.PhotoImage(out) if out else None

    def _draw_header(self, _e=None):
        w = self.header.winfo_width()
        if w < 20:
            return
        if abs(w - self._banner_w) > 6:
            self._banner_img = ImageTk.PhotoImage(make_banner(w, HEADER_H, dark=THEME == "dark"))
            self._banner_w = w
        self.header.delete("all")
        if self._banner_img:
            self.header.create_image(0, 0, anchor="nw", image=self._banner_img)
        if self._avatar_img:
            self.header.create_image(26, 20, anchor="nw", image=self._avatar_img)
        self.header.create_text(96, 40, text="BandoriOneStop", anchor="w",
                                fill="#FFFFFF", font=F_TITLE)
        self.header.create_text(98, 66, text="BangDream 一条龙  ·  模拟器自动化控制台",
                                anchor="w", fill="#FDE9FF", font=F_SMALL)
        self._draw_status()

    def _draw_status(self):
        if not self._status_state:
            return
        text, dot = self._status_state
        f = tkfont.Font(family="Microsoft YaHei UI", size=9)
        w = min(f.measure(text) + 46, 460)
        x1 = self.header.winfo_width() - 24
        x0 = x1 - w
        y0 = 32
        h = 32
        self._status_img = ImageTk.PhotoImage(
            make_pill(w, h, h // 2, fill=(255, 255, 255), alpha=42))
        self.header.create_image(x0, y0, anchor="nw", image=self._status_img, tags="status")
        self.header.create_oval(x0 + 15, y0 + 12, x0 + 23, y0 + 20,
                                fill=dot, outline="", tags="status")
        self.header.create_text(x0 + 31, y0 + h / 2, text=text, anchor="w",
                                fill="#FFFFFF", font=F_SMALL, tags="status")

    def set_status(self, text, dot="#5BE49B"):
        if self._status_state == (text, dot):
            return
        self._status_state = (text, dot)
        self.header.delete("status")
        self._draw_status()

    # ---------- 通用卡片 ----------
    def _card(self, parent):
        outer = tk.Frame(parent, bg=BORDER)
        inner = tk.Frame(outer, bg=CARD)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        return outer, inner

    def _card_head(self, body, text, sub=None, sub_left=False):
        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x", padx=16, pady=(14, 8))
        bar = tk.Canvas(row, width=3, height=14, bg=CARD, highlightthickness=0, bd=0)
        bar.create_polygon(_rr_points(0, 0, 3, 14, 1.5), smooth=True, fill=PRIMARY, outline="")
        bar.pack(side="left", padx=(0, 8))
        tk.Label(row, text=text, bg=CARD, fg=TEXT, font=F_H2).pack(side="left")
        if sub:
            lbl = tk.Label(row, text=sub, bg=CARD, fg=TEXT3, font=F_TINY)
            if sub_left:
                lbl.pack(side="left", padx=(10, 0))
            else:
                lbl.pack(side="right")
            return row, lbl
        return row, None

    # ---------- 控制台 ----------
    def build_console(self, page):
        page.grid_columnconfigure(0, weight=0, minsize=406)
        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(0, weight=1)

        left = tk.Frame(page, bg=BG, width=406)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        left.grid_propagate(False)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(2, weight=1)

        right = tk.Frame(page, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)

        # 设备卡
        dev_outer, dev = self._card(left)
        dev_outer.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self._card_head(dev, "模拟器连接", "MuMu 实例 3")

        self.dev_combo = ttk.Combobox(dev, width=26, font=F_SMALL)
        self.dev_combo.pack(fill="x", padx=16)
        self.dev_combo.set(config.get("serial", ""))

        row = tk.Frame(dev, bg=CARD)
        row.pack(fill="x", padx=16, pady=(10, 14))
        self.connect_btn = PillButton(row, "连接模拟器", self.connect_device,
                                      kind="soft", height=32, width=112, font=F_SMALL)
        self.connect_btn.pack(side="left")
        self.dev_hint = tk.Label(row, text="", bg=CARD, fg=TEXT3, font=F_TINY, anchor="e")
        self.dev_hint.pack(side="right", fill="x", expand=True, padx=(10, 0))

        # 任务卡
        task_outer, task = self._card(left)
        task_outer.grid(row=1, column=0, sticky="ew")
        head, self.task_count = self._card_head(task, "执行任务", "已选 0 项")
        self.selall_btn = PillButton(head, "全选", self.toggle_all,
                                     kind="ghost", height=24, width=52, font=F_TINY, radius=8)
        self.selall_btn.pack(side="right")

        self.task_rows = {}
        list_wrap = tk.Frame(task, bg=CARD)
        list_wrap.pack(fill="both", expand=True, padx=10, pady=(2, 8))
        for tid in TASK_ORDER:
            if tid not in PRESETS:
                continue
            preset = PRESETS[tid]
            r = TaskRow(list_wrap, preset["name"], SHORT_DESC.get(tid, ""),
                        self.task_vars[tid], on_change=self._sync_task_summary)
            r.pack(fill="x", pady=2)
            self.task_rows[tid] = r

        drywrap = tk.Frame(task, bg=CARD)
        drywrap.pack(fill="x", padx=16, pady=(0, 14))
        CheckRow(drywrap, "干跑模式（只检查步骤，不点击游戏）",
                 self.dry_var, bg=CARD).pack(side="left")

        # 小贴士
        tip_outer, tip = self._card(left)
        tip_outer.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        self._card_head(tip, "小贴士")
        tips = [
            "首次使用：先在模拟器里登录游戏，停在主页",
            "任务开始前会自动回到主页，中途请勿操作",
            "打歌 / 养成 / 清火次数在右侧参数区调整",
            "识别不准时，到「截图 / 模板采集」重新框选",
            "日志与配置写入用户目录，可随时备份或清理",
        ]
        for t in tips:
            tk.Label(tip, text="·  " + t, bg=CARD, fg=TEXT2, font=F_TINY,
                     justify="left", anchor="w", wraplength=350).pack(
                fill="x", padx=18, pady=(0, 7))

        # 右列：日志
        log_outer, log = self._card(right)
        log_outer.grid(row=0, column=0, sticky="nsew")
        head, self.log_count = self._card_head(log, "运行日志", "0 条", sub_left=True)
        self.clear_btn = PillButton(head, "清空", self.clear_log,
                                    kind="ghost", height=24, width=52, font=F_TINY, radius=8)
        self.clear_btn.pack(side="right")

        term = tk.Frame(log, bg=LOG_BG)
        term.pack(fill="both", expand=True, padx=14, pady=(2, 14))
        self.log_text = tk.Text(term, bg=LOG_BG, fg=LOG_TEXT, insertbackground=LOG_TEXT,
                                relief="flat", bd=0, font=F_LOG, wrap="word",
                                height=1, width=1,
                                padx=2, pady=2, spacing1=2, spacing3=4,
                                selectbackground=LOG_SEL, highlightthickness=0)
        self.log_text.pack(side="left", fill="both", expand=True, padx=(14, 6), pady=12)
        sb = ttk.Scrollbar(term, orient="vertical", command=self.log_text.yview,
                           style="Dark.Vertical.TScrollbar")
        sb.pack(side="right", fill="y", padx=(0, 6), pady=10)
        self.log_text.configure(yscrollcommand=sb.set)
        for tag, color in LOG_TAGS.items():
            self.log_text.tag_config(tag, foreground=color)
        self.log_text.tag_config("time", font=("Microsoft YaHei UI", 8))
        self.log_text.tag_config("placeholder",
                                 font=("Microsoft YaHei UI", 9, "italic"))
        self.log_text.tag_config("error", font=("Microsoft YaHei UI", 9, "bold"))

        # 参数条
        param_outer, param = self._card(right)
        param_outer.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        prow = tk.Frame(param, bg=CARD)
        prow.pack(fill="x", padx=16, pady=(9, 4))
        tk.Label(prow, text="运行参数", bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        PillButton(prow, "更多设置", lambda: self.select_tab(2), kind="ghost",
                   height=24, width=76, font=F_TINY, radius=8).pack(side="right")

        prow2 = tk.Frame(param, bg=CARD)
        prow2.pack(fill="x", padx=16, pady=(0, 11))
        self.spin_play = self._param_spin(prow2, "打歌次数", 1, 1, 20)
        self.spin_upgrade = self._param_spin(prow2, "养成次数", 1, 1, 20)
        self.cmb_story = self._param_combo(prow2, "剧情类型", ["主线剧情", "活动剧情"], "主线剧情")
        self.spin_storymax = self._param_spin(prow2, "剧情回合", 3, 1, 30)
        self.spin_stamina = self._param_spin(prow2, "清火次数", 1, 1, 20)

        # 动作条
        act = tk.Frame(right, bg=BG)
        act.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.start_btn = PillButton(act, "开始运行", self.start_tasks, kind="primary",
                                    height=46, width=186,
                                    font=("Microsoft YaHei UI", 11, "bold"))
        self.start_btn.pack(side="left")
        self.stop_btn = PillButton(act, "停止", self.stop_tasks, kind="ghost",
                                   height=46, width=96, font=F_BODY)
        self.stop_btn.pack(side="left", padx=(10, 0))
        self.stop_btn.set_enabled(False)
        self.action_hint = tk.Label(act, text="就绪", bg=BG, fg=TEXT3, font=F_SMALL)
        self.action_hint.pack(side="right")

    def _param_spin(self, parent, label, default, lo, hi):
        tk.Label(parent, text=label, bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        var = tk.IntVar(value=default)
        ttk.Spinbox(parent, from_=lo, to=hi, width=4, textvariable=var,
                    font=F_SMALL).pack(side="left", padx=(6, 16))
        return var

    def _param_combo(self, parent, label, values, default):
        tk.Label(parent, text=label, bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        var = tk.StringVar(value=default)
        ttk.Combobox(parent, values=values, textvariable=var, state="readonly",
                     width=8, font=F_SMALL).pack(side="left", padx=(6, 16))
        return var

    def toggle_all(self):
        on = not all(v.get() for v in self.task_vars.values())
        for v in self.task_vars.values():
            v.set(on)
        for r in self.task_rows.values():
            r.refresh()
        self.selall_btn.set_text("清空" if on else "全选")
        self._sync_task_summary()

    def _sync_task_summary(self):
        n = sum(1 for v in self.task_vars.values() if v.get())
        if self.task_count is not None:
            self.task_count.configure(text=f"已选 {n} 项")
        self.selall_btn.set_text("清空" if n == len(self.task_vars) else "全选")

    # ---------- 采集页 ----------
    def build_capture(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_columnconfigure(1, weight=0, minsize=332)
        page.grid_rowconfigure(1, weight=1)

        bar_outer, bar = self._card(page)
        bar_outer.grid(row=0, column=0, sticky="ew", padx=(0, 14))
        brow = tk.Frame(bar, bg=CARD)
        brow.pack(fill="x", padx=14, pady=9)
        self.shot_btn = PillButton(brow, "刷新截图", self.refresh_shot,
                                   kind="soft", height=30, width=92, font=F_SMALL)
        self.shot_btn.pack(side="left")
        CheckRow(brow, "自动刷新", self.auto_shot_var, bg=CARD).pack(side="left", padx=14)
        self.coord_lbl = tk.Label(brow, text="拖框采集模板 · 单击点击游戏",
                                  bg=CARD, fg=TEXT3, font=F_TINY, anchor="e")
        self.coord_lbl.pack(side="right", fill="x", expand=True)

        prev_outer, prev = self._card(page)
        prev_outer.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        self.canvas = tk.Canvas(prev, bg=PREVIEW_BG, highlightthickness=0, bd=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True, padx=10, pady=10)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Motion>", self.on_hover)

        tpl_outer, tpl = self._card(page)
        tpl_outer.grid(row=0, column=1, rowspan=2, sticky="nsew", pady=(0, 0))
        head, self.tpl_count = self._card_head(tpl, "模板库", "0 / 0 已采集")
        wrap = tk.Frame(tpl, bg=CARD)
        wrap.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        inner_wrap = tk.Frame(wrap, bg=CARD)
        inner_wrap.pack(fill="both", expand=True)
        self.tpl_tree = ttk.Treeview(inner_wrap, columns=("s", "n"), show="headings",
                                     style="Tpl.Treeview", selectmode="browse", height=18)
        self.tpl_tree.heading("s", text="")
        self.tpl_tree.heading("n", text="名称")
        self.tpl_tree.column("s", width=26, anchor="center", stretch=False)
        self.tpl_tree.column("n", width=240, anchor="w")
        self.tpl_tree.pack(side="left", fill="both", expand=True)
        tsb = ttk.Scrollbar(inner_wrap, orient="vertical", command=self.tpl_tree.yview,
                            style="Card.Vertical.TScrollbar")
        tsb.pack(side="right", fill="y")
        self.tpl_tree.configure(yscrollcommand=tsb.set)
        self.tpl_tree.tag_configure("done", foreground=SUCCESS)
        self.tpl_tree.tag_configure("todo", foreground=TEXT3)
        self.tpl_tree.bind("<<TreeviewSelect>>", self.on_template_select)
        self.tpl_tree.bind("<Button-3>", self.on_template_right)

        del_btn = PillButton(tpl, "删除选中模板", self.delete_selected_template,
                             kind="ghost", height=30, width=110, font=F_TINY, radius=9)
        del_btn.pack(padx=14, pady=(0, 12), anchor="w")

        tip_outer, tip = self._card(page)
        tip_outer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        hint = ("采集流程：刷新截图 → 在画面上拖框 → 输入模板名保存；点击列表里灰色的 ✗ 名称可先定位到待采项，"
                "右键或「删除选中模板」可移除。模板保存在用户目录，覆盖安装不会丢失。")
        tk.Label(tip, text=hint, bg=CARD, fg=TEXT2, font=F_TINY, justify="left",
                 anchor="w", wraplength=1080, pady=11, padx=16).pack(fill="x")

    # ---------- 设置页 ----------
    def build_settings(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_columnconfigure(1, weight=0, minsize=392)
        page.grid_rowconfigure(3, weight=1)

        # 外观主题
        outer, card = self._card(page)
        outer.grid(row=0, column=0, columnspan=2, sticky="ew")
        self._card_head(card, "外观主题", "点击切换，立即生效并记住选择")
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=16, pady=(0, 16))
        self.theme_cards = {}
        for key in ("light", "dark"):
            tc = ThemeCard(row, key, on_pick=self.set_theme,
                           width=252, height=132, selected=(THEME == key))
            tc.pack(side="left", padx=(0, 14))
            self.theme_cards[key] = tc
        col = tk.Frame(row, bg=CARD)
        col.pack(side="left", fill="both", expand=True, padx=(8, 0))
        tk.Label(col, text="深色模式会同步调整窗口、卡片、表格与按钮配色；", bg=CARD, fg=TEXT2,
                 font=F_TINY, justify="left", anchor="w").pack(anchor="w", pady=(4, 0))
        tk.Label(col, text="日志终端两种主题下都保持深底，长时间盯屏更省眼。", bg=CARD, fg=TEXT3,
                 font=F_TINY, justify="left", anchor="w").pack(anchor="w", pady=(2, 0))

        # 识别与节奏
        outer, card = self._card(page)
        outer.grid(row=1, column=0, sticky="nsew", pady=(12, 0), padx=(0, 14))
        self._card_head(card, "识别与节奏", "改完点保存")
        prow = tk.Frame(card, bg=CARD)
        prow.pack(fill="x", padx=16, pady=(0, 4))
        tk.Label(prow, text="识别阈值", bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        ttk.Spinbox(prow, from_=0.5, to=1.0, increment=0.01, width=5,
                    textvariable=self.threshold, command=self.apply_config,
                    font=F_SMALL).pack(side="left", padx=(8, 22))
        tk.Label(prow, text="步骤间隔", bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        ttk.Spinbox(prow, from_=0, to=3000, increment=50, width=6,
                    textvariable=self.interval, command=self.apply_config,
                    font=F_SMALL).pack(side="left", padx=(8, 6))
        tk.Label(prow, text="ms", bg=CARD, fg=TEXT3, font=F_TINY).pack(side="left")

        prow2 = tk.Frame(card, bg=CARD)
        prow2.pack(fill="x", padx=16, pady=(2, 14))
        tk.Label(prow2, text="阈值越低越容易命中模板，但可能误判；间隔太短容易点空。",
                 bg=CARD, fg=TEXT3, font=F_TINY, anchor="w").pack(side="left")
        self.save_btn = PillButton(prow2, "保存设置", self.apply_config, kind="ghost",
                                   height=26, width=78, font=F_TINY, radius=8)
        self.save_btn.pack(side="right")

        # 运行环境
        outer, card = self._card(page)
        outer.grid(row=1, column=1, sticky="nsew", pady=(12, 0))
        self._card_head(card, "运行环境", "MuMu 自带 adb")
        prow = tk.Frame(card, bg=CARD)
        prow.pack(fill="x", padx=16, pady=(0, 6))
        tk.Label(prow, text="ADB 路径", bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        tk.Entry(prow, textvariable=self.adb_var, font=F_SMALL, bd=0, relief="flat",
                 bg=INPUT_BG, fg=TEXT, insertbackground=TEXT,
                 highlightthickness=1, highlightbackground=BORDER, highlightcolor=PRIMARY
                 ).pack(side="left", fill="x", expand=True, padx=(10, 0), ipady=5)
        prow2 = tk.Frame(card, bg=CARD)
        prow2.pack(fill="x", padx=16, pady=(0, 14))
        PillButton(prow2, "浏览…", self.choose_adb, kind="ghost", height=26, width=66,
                   font=F_TINY, radius=8).pack(side="left")
        PillButton(prow2, "保存并重连", self.save_adb, kind="soft", height=26, width=94,
                   font=F_TINY, radius=8).pack(side="left", padx=(8, 0))
        tk.Label(prow2, text=("默认：" + str(DEFAULT_ADB)), bg=CARD, fg=TEXT3,
                 font=F_TINY, anchor="e").pack(side="right")

        # 数据与关于
        outer, card = self._card(page)
        outer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self._card_head(card, "数据与关于", "v1.0.0")
        prow = tk.Frame(card, bg=CARD)
        prow.pack(fill="x", padx=16, pady=(0, 6))
        tk.Label(prow, text="配置与日志", bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        tk.Label(prow, text=str(USER_DIR), bg=CARD, fg=TEXT3, font=F_TINY, anchor="w"
                 ).pack(side="left", padx=(10, 0), fill="x", expand=True)
        PillButton(prow, "打开目录", self.open_user_dir, kind="ghost", height=26, width=76,
                   font=F_TINY, radius=8).pack(side="right")

        prow2 = tk.Frame(card, bg=CARD)
        prow2.pack(fill="x", padx=16, pady=(0, 14))
        tk.Label(prow2, text="模板", bg=CARD, fg=TEXT2, font=F_SMALL).pack(side="left")
        tk.Label(prow2, text=str(TEMPLATES_DIR), bg=CARD, fg=TEXT3, font=F_TINY, anchor="w"
                 ).pack(side="left", padx=(10, 0), fill="x", expand=True)
        PillButton(prow2, "打开模板目录", self.open_tpl_dir, kind="ghost", height=26, width=104,
                   font=F_TINY, radius=8).pack(side="right")

    def choose_adb(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="选择 adb.exe", parent=self.root,
            filetypes=[("adb", "adb.exe"), ("可执行文件", "*.exe"), ("全部文件", "*.*")])
        if path:
            self.adb_var.set(path)

    def save_adb(self):
        path = self.adb_var.get().strip()
        if not path or not Path(path).exists():
            messagebox.showwarning("ADB 路径", "路径不存在，请重新选择", parent=self.root)
            return
        config["adb_path"] = path
        device.adb_path = path
        save_config(config)
        try:
            device.connect(config.get("serial"))
        except Exception:
            pass
        runner.log("info", f"ADB 路径已更新：{path}")

    def open_user_dir(self):
        try:
            os.startfile(str(USER_DIR))
        except Exception as exc:
            messagebox.showerror("打开目录", str(exc), parent=self.root)

    def open_tpl_dir(self):
        try:
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(TEMPLATES_DIR))
        except Exception as exc:
            messagebox.showerror("打开目录", str(exc), parent=self.root)

    # ---------- 主题切换 ----------
    def set_theme(self, name):
        name = name if name in THEMES else "light"
        if name == THEME:
            return
        apply_palette(name)
        config["theme"] = name
        save_config(config)
        self.rebuild()

    def rebuild(self):
        """主题切换后整体重建界面（状态变量保留）。"""
        idx = self.current_tab
        for w in self.root.winfo_children():
            w.destroy()
        self.root.configure(bg=BG)
        self.tabs = []
        self.task_rows = {}
        self.theme_cards = {}
        self.save_btn = None
        self.log_text = None
        self._banner_w = 0
        self._banner_img = None
        self._status_img = None
        self._avatar_img = None
        self.last_log_n = 0
        self._log_rows = 0
        self._setup_style()
        self.build_ui()
        self.select_tab(idx)
        self.refresh_devices()
        self.refresh_templates()
        self._sync_task_summary()
        self.root.update_idletasks()

    # ---------- 设备 ----------
    def refresh_devices(self):
        try:
            self.devices = list_mumu_devices(config.get("manager_path"))
            values = []
            for d in self.devices:
                if not d.get("adb_port"):
                    continue
                tag = "运行中" if d.get("running") else "未启动"
                values.append(f"127.0.0.1:{d['adb_port']}  实例{d['index']} {d['name']} · {tag}")
            self.dev_combo["values"] = values
            if values and not self.dev_combo.get():
                self.dev_combo.current(0)
            running = [v for v in values if "运行中" in v]
            self.dev_hint.configure(text=f"检测到 {len(running)} 个运行中实例" if values else "未找到实例",
                                    fg=TEXT3)
        except Exception as exc:
            self.dev_hint.configure(text=f"读取实例失败：{exc}", fg=DANGER)

    def connect_device(self):
        text = self.dev_combo.get().strip()
        serial = text.split()[0] if text else ""
        if not serial:
            messagebox.showwarning("连接", "请选择一个模拟器实例", parent=self.root)
            return
        try:
            out = device.connect(serial)
            config["serial"] = serial
            device.serial = serial
            save_config(config)
            self.connected = True
            self.set_status(f"已连接 · {serial}", dot="#5BE49B")
            self.dev_hint.configure(text="连接成功", fg=SUCCESS)
            runner.log("info", f"连接设备 {serial}: {out.strip()}")
        except Exception as exc:
            self.dev_hint.configure(text="连接失败，请检查模拟器", fg=DANGER)
            self.set_status("连接失败 · 请检查广告调试端口", dot="#FF7A8A")
            runner.log("error", f"连接失败: {exc}")

    # ---------- 模板 ----------
    def refresh_templates(self):
        names = set(template_names(TEMPLATES_DIR)) | set(TEMPLATE_HINTS)
        exists = [n for n in names if (TEMPLATES_DIR / f"{n}.png").exists()]
        self.tpl_tree.delete(*self.tpl_tree.get_children())
        for name in sorted(names):
            ok = (TEMPLATES_DIR / f"{name}.png").exists()
            self.tpl_tree.insert("", "end", iid=name,
                                 values=("✓" if ok else "✗", name),
                                 tags=("done" if ok else "todo",))
        if self.tpl_count is not None:
            self.tpl_count.configure(text=f"{len(exists)} / {len(names)} 已采集")

    def on_template_select(self, _e=None):
        sel = self.tpl_tree.selection()
        if not sel:
            return
        name = sel[0]
        if name not in template_names(TEMPLATES_DIR):
            self.suggested_name = name
            hint = TEMPLATE_HINTS.get(name, "")
            messagebox.showinfo("采集模板", f"请在截图上框选「{name}」\n提示：{hint}", parent=self.root)

    def on_template_right(self, event):
        row = self.tpl_tree.identify_row(event.y)
        if not row:
            return
        self.tpl_tree.selection_set(row)
        self.delete_selected_template()

    def delete_selected_template(self):
        sel = self.tpl_tree.selection()
        if not sel:
            messagebox.showinfo("删除模板", "请先在列表中选择一个模板", parent=self.root)
            return
        name = sel[0]
        target = TEMPLATES_DIR / f"{name}.png"
        if not target.exists():
            return
        if not messagebox.askyesno("删除模板", f"确定删除模板「{name}」？", parent=self.root):
            return
        target.unlink()
        self.refresh_templates()
        runner.log("info", f"删除模板 {name}")

    # ---------- 截图与框选 ----------
    def refresh_shot(self):
        try:
            self.shot_bytes = device.screenshot()
            img = Image.open(io.BytesIO(self.shot_bytes)).convert("RGB")
            nw, nh = img.size
            cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
            if cw < 100 or ch < 100:
                cw, ch = 760, 428
            scale = min(cw / nw, ch / nh)
            sw, sh = int(nw * scale), int(nh * scale)
            img = img.resize((sw, sh), Image.Resampling.LANCZOS)
            self.shot_photo = ImageTk.PhotoImage(img)
            self.canvas.delete("all")
            self.canvas.create_image((cw - sw) // 2, (ch - sh) // 2, anchor="nw", image=self.shot_photo)
            self.shot_scale = nw / sw
            self.shot_origin = ((cw - sw) // 2, (ch - sh) // 2)
        except Exception as exc:
            self.coord_lbl.configure(text=f"截图失败：{exc}", fg=DANGER)

    def _native(self, cx, cy):
        ox, oy = getattr(self, "shot_origin", (0, 0))
        return int((cx - ox) * self.shot_scale), int((cy - oy) * self.shot_scale)

    def on_hover(self, event):
        if not self.shot_bytes:
            return
        x, y = self._native(event.x, event.y)
        self.coord_lbl.configure(text=f"坐标 {x}, {y}   ·   拖框采集 / 单击点击", fg=TEXT3)

    def on_press(self, event):
        if not self.shot_bytes:
            return
        self.drag_start = (event.x, event.y)
        if self.drag_item:
            self.canvas.delete(self.drag_item)
        self.drag_item = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="#FF74C0", width=2
        )

    def on_drag(self, event):
        if not self.drag_start:
            return
        self.canvas.coords(self.drag_item, self.drag_start[0], self.drag_start[1], event.x, event.y)

    def on_release(self, event):
        if not self.drag_start:
            return
        x0, y0 = self.drag_start
        self.drag_start = None
        self.canvas.delete(self.drag_item)
        self.drag_item = None
        box_canvas = (min(x0, event.x), min(y0, event.y), max(x0, event.x), max(y0, event.y))
        nx0, ny0 = self._native(box_canvas[0], box_canvas[1])
        nx1, ny1 = self._native(box_canvas[2], box_canvas[3])
        box = {"x": nx0, "y": ny0, "w": nx1 - nx0, "h": ny1 - ny0}
        if box["w"] >= 8 and box["h"] >= 8:
            name = simpledialog.askstring(
                "采集模板",
                f"框选区域: x={box['x']} y={box['y']} 宽={box['w']} 高={box['h']}\n输入模板名：",
                initialvalue=self.suggested_name,
                parent=self.root,
            )
            self.suggested_name = ""
            if name and name.strip():
                name = name.strip()
                try:
                    crop_template(self.shot_bytes, box, TEMPLATES_DIR / f"{name}.png")
                    runner.log("info", f"采集模板 {name}")
                    self.refresh_templates()
                except Exception as exc:
                    messagebox.showerror("采集失败", str(exc), parent=self.root)
        else:
            x, y = self._native(event.x, event.y)
            try:
                device.tap(x, y)
                runner.log("tap", f"手动点击 ({x},{y})")
            except Exception as exc:
                runner.log("error", f"点击失败: {exc}")

    def schedule_shot(self):
        if self.auto_shot_var.get() and not self.drag_start and self.current_tab == 1:
            self.refresh_shot()
        self.root.after(2000, self.schedule_shot)

    # ---------- 任务 ----------
    def start_tasks(self):
        tasks = [tid for tid, var in self.task_vars.items() if var.get()]
        if not tasks:
            messagebox.showwarning("启动", "至少勾选一个任务", parent=self.root)
            return
        options = {
            "play_count": int(self.spin_play.get()),
            "upgrade_count": int(self.spin_upgrade.get()),
            "story_type": self.cmb_story.get(),
            "story_max": int(self.spin_storymax.get()),
            "stamina_max": int(self.spin_stamina.get()),
        }
        ok, msg = runner.start(tasks, options, self.dry_var.get())
        if not ok:
            messagebox.showwarning("启动", msg, parent=self.root)

    def stop_tasks(self):
        runner.stop()

    def clear_log(self):
        self.log_text.delete("1.0", "end")
        self._log_rows = 0
        self.log_count.configure(text="0 条")

    def apply_config(self):
        try:
            config["threshold"] = float(self.threshold.get())
            config["step_interval_ms"] = int(self.interval.get())
            runner.threshold = config["threshold"]
            runner.interval = config["step_interval_ms"] / 1000.0
            save_config(config)
            if self.save_btn is not None:
                self.save_btn.set_text("已保存")
                self.root.after(1200, lambda: self.save_btn is not None
                                and self.save_btn.set_text("保存设置"))
        except Exception as exc:
            messagebox.showerror("设置", str(exc), parent=self.root)

    # ---------- 状态轮询 ----------
    def poll(self):
        st = runner.status()
        running = bool(st["running"])
        self.start_btn.set_enabled(not running)
        self.stop_btn.set_enabled(running)

        if running:
            label = f"运行中 · {st['current_task']} · {st['current_step']}"
            if st["dry_run"]:
                label += "（干跑）"
            self.set_status(label, dot="#FFD166")
            self.action_hint.configure(text="正在自动执行，请勿操作模拟器", fg=PRIMARY_DARK)
        elif st["error"]:
            self.set_status(f"运行出错 · {str(st['error'])[:26]}", dot="#FF7A8A")
            self.action_hint.configure(text="运行出错，详情见日志", fg=DANGER)
        elif self.connected:
            self.set_status(f"已连接 · {device.serial}", dot="#5BE49B")
            self.action_hint.configure(text="就绪，可以开始", fg=TEXT3)
        else:
            self.set_status("未连接 · 请先启动模拟器", dot="#FF7A8A")
            self.action_hint.configure(text="等待模拟器连接…", fg=TEXT3)

        logs = st["logs"]
        if logs and self.log_text.tag_ranges("placeholder"):
            self.log_text.delete("1.0", "end")
        if not logs and self._log_rows == 0 and not self.log_text.tag_ranges("placeholder"):
            self.log_text.insert("end", "等待任务启动 · 勾选任务后点击「开始运行」", "placeholder")
        if len(logs) < self.last_log_n:
            self.log_text.delete("1.0", "end")
            self.last_log_n = 0
        for item in logs[self.last_log_n:]:
            level = item.get("level", "info")
            if level not in ("info", "warn", "error", "tap", "success"):
                level = "info"
            self.log_text.insert("end", f"{item['time']}  ", "time")
            self.log_text.insert("end", f"{item['text']}\n", level)
        self.last_log_n = len(logs)
        if logs:
            self.log_count.configure(text=f"{len(logs)} 条")
        self.log_text.see("end")
        self.root.after(500, self.poll)

    # ---------- 后台探测 ----------
    def _probe_loop(self):
        serial = config.get("serial")
        logged_ok = False
        tries = 0
        dbg(f"probe start serial={serial!r} adb={device.adb_path!r} frozen={FROZEN}")
        while True:
            try:
                ok = device.state() is not None
            except Exception as exc:
                dbg(f"state 异常: {exc!r}")
                ok = False
            if ok:
                self.connected = True
                if not logged_ok:
                    runner.log("info", f"设备已连接 {serial}")
                    logged_ok = True
            else:
                self.connected = False
                logged_ok = False
                if serial and tries % 5 == 0:
                    try:
                        out = device.connect(serial)
                        dbg(f"重连: {out!r}")
                    except Exception as exc:
                        dbg(f"重连异常: {exc!r}")
                tries += 1
            time.sleep(2.5)


def selftest():
    """无界面自检：连接 → 截图 → 模板 → 跑一个短任务，结果写 selftest.log。"""
    from datetime import datetime

    out = USER_DIR / "selftest.log"

    def log(msg):
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")

    log("=== selftest start ===")
    try:
        log(f"serial={config.get('serial')!r} adb={config.get('adb_path')!r}")
        log(f"connect: {device.connect(config['serial'])!r}")
        log(f"state: {device.state()!r}")
        shot = device.screenshot()
        log(f"screenshot bytes: {len(shot)}")
        log(f"templates: {len(template_names(TEMPLATES_DIR))}")
        ok, msg = runner.start(["gift_only"], {}, False)
        log(f"run start: {ok} {msg}")
        while runner.status()["running"]:
            time.sleep(1)
        st = runner.status()
        log(f"run error: {st['error']!r}")
        for item in st["logs"][-8:]:
            log(f"  log: {item['text']}")
    except Exception as exc:
        log(f"EXC: {exc!r}")
    log("=== selftest done ===")


def ui_selftest():
    """界面自检：构建窗口 → 抓图 → 切换页签 → 再抓图，用于离线检查排版。"""
    from datetime import datetime

    out = USER_DIR / "ui_selftest.log"

    def log(msg):
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")

    from PIL import ImageGrab

    for arg in sys.argv:
        if arg.startswith("--serial="):
            config["serial"] = arg.split("=", 1)[1]
            device.serial = config["serial"]
            try:
                device.connect(config["serial"])
            except Exception:
                pass

    root = tk.Tk()
    app = App(root)
    root.attributes("-topmost", True)
    app.set_status("已连接 · 127.0.0.1:16480", dot="#5BE49B")

    def grab(name):
        root.update_idletasks()
        root.update()
        time.sleep(0.4)
        x, y = root.winfo_rootx(), root.winfo_rooty()
        w, h = root.winfo_width(), root.winfo_height()
        ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(USER_DIR / name)
        log(f"grab {name} {w}x{h}")

    grab("ui_console.png")
    app.select_tab(1)
    root.update()
    time.sleep(1.6)
    grab("ui_capture.png")
    app.select_tab(2)
    root.update()
    time.sleep(0.8)
    grab("ui_settings.png")

    # 深色主题
    app.set_theme("dark")
    root.update()
    log(f"theme now {THEME}")
    app.select_tab(0)
    root.update()
    time.sleep(0.8)
    grab("ui_console_dark.png")
    app.select_tab(2)
    root.update()
    time.sleep(0.8)
    grab("ui_settings_dark.png")
    app.select_tab(1)
    root.update()
    time.sleep(1.6)
    grab("ui_capture_dark.png")

    # 复原，避免把测试主题写进用户配置
    app.set_theme("light")
    root.update()
    root.destroy()
    log("=== ui selftest done ===")


def main():
    try:
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("BandoriOneStop.Desktop.1")
    except Exception:
        pass

    if "--selftest" in sys.argv:
        selftest()
        return
    if "--ui-selftest" in sys.argv:
        ui_selftest()
        return

    root = tk.Tk()
    try:
        icon_png = ROOT / "assets" / "icon_256.png"
        if icon_png.exists():
            im = Image.open(icon_png).convert("RGBA")
            photo = ImageTk.PhotoImage(im)
            root.iconphoto(True, photo)
            root._icon_ref = photo
    except Exception:
        pass
    app = App(root)  # noqa: F841
    root.mainloop()


if __name__ == "__main__":
    main()
