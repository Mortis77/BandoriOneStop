"""BandoriOneStop 安装程序（一键安装，无需管理员权限）。

安装内容：
  %LOCALAPPDATA%\\Programs\\BandoriOneStop\\BandoriOneStop.exe
  %LOCALAPPDATA%\\Programs\\BandoriOneStop\\icon.ico
  %LOCALAPPDATA%\\Programs\\BandoriOneStop\\uninstall.bat
  桌面 / 开始菜单快捷方式
  控制面板「应用和功能」卸载项（HKCU）
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import uuid
from ctypes import POINTER, byref, c_int, c_ubyte, c_ulong, c_ushort, c_void_p, wintypes
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "BandoriOneStop"
APP_TITLE = "BandoriOneStop 一条龙"
VERSION = "1.0.0"
FONT = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
FONT_TINY = ("Microsoft YaHei UI", 8)
FONT_TITLE = ("Microsoft YaHei UI", 20, "bold")

# 与主程序一致的视觉规范
BG = "#F6F3FA"
CARD = "#FFFFFF"
BORDER = "#E4DBF0"
TEXT = "#221C2C"
TEXT2 = "#6B6379"
TEXT3 = "#9C94AA"
PRIMARY = "#A646E0"

FROZEN = getattr(sys, "frozen", False)
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if FROZEN:
    PAYLOAD_EXE = BASE / "payload" / "BandoriOneStop.exe"
    PAYLOAD_ICON = BASE / "assets" / "icon.ico"
    PAYLOAD_PNG = BASE / "assets" / "icon.png"
    PAYLOAD_AVATAR = BASE / "assets" / "avatar.png"
    PAYLOAD_BANNER = BASE / "assets" / "banner_setup.png"
    PAYLOAD_ROUND = BASE / "assets" / "avatar_round.png"
else:
    ROOT = Path(__file__).resolve().parent
    PAYLOAD_EXE = ROOT / "dist" / "BandoriOneStop.exe"
    PAYLOAD_ICON = ROOT / "assets" / "icon.ico"
    PAYLOAD_PNG = ROOT / "assets" / "icon.png"
    PAYLOAD_AVATAR = ROOT / "assets" / "avatar.png"
    PAYLOAD_BANNER = ROOT / "assets" / "banner_setup.png"
    PAYLOAD_ROUND = ROOT / "assets" / "avatar_round.png"

DEFAULT_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / APP_NAME
UNINSTALL_KEY = rf"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"

# ---------------- .lnk 创建（ctypes IShellLink，不依赖 pywin32） ----------------
HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_ulong),
        ("Data2", c_ushort),
        ("Data3", c_ushort),
        ("Data4", c_ubyte * 8),
    ]


def _guid(text):
    u = uuid.UUID(text)
    return GUID(u.time_low, u.time_mid, u.time_hi_version, (c_ubyte * 8)(*u.bytes[8:]))


CLSID_ShellLink = _guid("00021401-0000-0000-C000-000000000046")
IID_IShellLinkW = _guid("000214F9-0000-0000-C000-000000000046")
IID_IPersistFile = _guid("0000010b-0000-0000-C000-000000000046")

_ole32 = ctypes.WinDLL("ole32")
_ole32.CoCreateInstance.restype = HRESULT
_ole32.CoCreateInstance.argtypes = [POINTER(GUID), c_void_p, wintypes.DWORD, POINTER(GUID), POINTER(c_void_p)]
_ole32.CoInitialize.restype = HRESULT
_ole32.CoInitialize.argtypes = [c_void_p]


def _vcall(ptr, index, restype, *argtypes):
    table = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(table[index])


def create_shortcut(lnk_path: Path, target: Path, workdir: Path, icon: Path, desc: str = ""):
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    _ole32.CoInitialize(None)
    psl = c_void_p()
    hr = _ole32.CoCreateInstance(byref(CLSID_ShellLink), None, 1, byref(IID_IShellLinkW), byref(psl))
    if hr != 0:
        raise OSError(f"CoCreateInstance 失败 hr=0x{hr & 0xFFFFFFFF:08x}")
    try:
        if desc:
            _vcall(psl, 7, HRESULT, wintypes.LPCWSTR)(psl, desc)
        _vcall(psl, 20, HRESULT, wintypes.LPCWSTR, wintypes.DWORD)(psl, str(target), 0)
        _vcall(psl, 9, HRESULT, wintypes.LPCWSTR)(psl, str(workdir))
        _vcall(psl, 17, HRESULT, wintypes.LPCWSTR, c_int)(psl, str(icon), 0)
        pf = c_void_p()
        hr = _vcall(psl, 0, HRESULT, POINTER(GUID), POINTER(c_void_p))(psl, byref(IID_IPersistFile), byref(pf))
        if hr != 0:
            raise OSError(f"QueryInterface 失败 hr=0x{hr & 0xFFFFFFFF:08x}")
        hr = _vcall(pf, 6, HRESULT, wintypes.LPCWSTR, wintypes.BOOL)(pf, str(lnk_path), True)
        _vcall(pf, 2, c_ulong)(pf)
        if hr != 0:
            raise OSError(f"保存快捷方式失败 hr=0x{hr & 0xFFFFFFFF:08x}")
    finally:
        _vcall(psl, 2, c_ulong)(psl)


# ---------------- 安装逻辑 ----------------
def copy_with_progress(src: Path, dst: Path, cb):
    total = max(1, src.stat().st_size)
    done = 0
    with open(src, "rb") as f, open(dst, "wb") as o:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            o.write(chunk)
            done += len(chunk)
            cb(done / total)


def write_uninstall_bat(target: Path, install_dir: Path):
    desktop_lnk = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / f"{APP_NAME}.lnk"
    start_lnk = (
        Path(os.environ.get("APPDATA", ""))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / f"{APP_NAME}.lnk"
    )
    content = f"""@echo off
chcp 65001 >nul
title {APP_TITLE} 卸载
echo 正在关闭程序...
taskkill /IM {APP_NAME}.exe /F >nul 2>nul
echo 正在删除快捷方式...
del "{desktop_lnk}" >nul 2>nul
del "{start_lnk}" >nul 2>nul
echo 正在清理注册表...
reg delete "{UNINSTALL_KEY}" /f >nul 2>nul
echo 正在删除程序文件...
cd /d "%TEMP%"
rd /s /q "{install_dir}"
echo.
echo 卸载完成，数据（配置与模板）保留在 %APPDATA%\\{APP_NAME}
timeout /t 3 >nul
"""
    bat = target / "uninstall.bat"
    bat.write_text(content, encoding="gbk", errors="replace")
    return bat


def write_registry(install_dir: Path, exe: Path, icon: Path, size_kb: int):
    import winreg

    key_path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE) as k:
        values = [
            ("DisplayName", f"{APP_TITLE}"),
            ("DisplayVersion", VERSION),
            ("Publisher", "BandoriOneStop"),
            ("InstallLocation", str(install_dir)),
            ("DisplayIcon", str(icon)),
            ("UninstallString", f'"{install_dir / "uninstall.bat"}"'),
            ("NoModify", 1),
            ("NoRepair", 1),
            ("EstimatedSize", size_kb),
        ]
        for name, value in values:
            if isinstance(value, int):
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
            else:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def kill_running():
    subprocess.run(
        ["taskkill", "/IM", f"{APP_NAME}.exe", "/F"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def perform_install(target: Path, desktop=True, startmenu=True, progress=None):
    """执行安装。progress(msg, percent) 可选回调。返回安装后的 exe 路径。"""
    def step(msg, value):
        if progress:
            progress(msg, value)

    step("正在关闭已运行的程序…", 3)
    kill_running()

    step("正在创建安装目录…", 8)
    target.mkdir(parents=True, exist_ok=True)
    exe_dst = target / f"{APP_NAME}.exe"
    icon_dst = target / "icon.ico"

    step("正在复制主程序（约 71MB）…", 12)
    copy_with_progress(
        PAYLOAD_EXE, exe_dst,
        lambda r: step(f"正在复制主程序… {int(r * 100)}%", 12 + int(r * 55)),
    )

    step("正在写入图标…", 70)
    shutil.copyfile(PAYLOAD_ICON, icon_dst)

    if desktop:
        step("正在创建桌面快捷方式…", 78)
        desktop_lnk = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / f"{APP_NAME}.lnk"
        create_shortcut(desktop_lnk, exe_dst, target, icon_dst, APP_TITLE)

    if startmenu:
        step("正在创建开始菜单项…", 84)
        start_lnk = (
            Path(os.environ.get("APPDATA", ""))
            / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"
        )
        create_shortcut(start_lnk, exe_dst, target, icon_dst, APP_TITLE)

    step("正在注册卸载项…", 90)
    write_registry(target, exe_dst, icon_dst, int(exe_dst.stat().st_size / 1024))
    write_uninstall_bat(target, target)

    step("安装完成", 100)
    return exe_dst


# ---------------- 界面 ----------------
# ---------------- 界面绘制工具（纯 tkinter，不额外引入依赖） ----------------
def _rr_points(x0, y0, x1, y1, r):
    return [
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
        x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
        x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
    ]


class PillButton(tk.Canvas):
    """圆角按钮：Canvas 自绘，保证安装包不引入 PIL / numpy。"""

    def __init__(self, master, text, command=None, kind="primary", width=140, height=40, font=None):
        try:
            bg = master.cget("bg")
        except Exception:
            bg = CARD
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0, takefocus=0)
        self._text = text
        self._command = command
        self._kind = kind
        self._font = font or FONT
        self._enabled = True
        self._hover = False
        self.bind("<Configure>", lambda e: self._render())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonRelease-1>", self._click)
        self._render()

    def _render(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 2 or h <= 2:
            w, h = int(self["width"]), int(self["height"])
        r = min(13, h // 2)
        if not self._enabled:
            fill, fg, line = "#F2EDF7", "#B7AFC4", ""
        elif self._kind == "primary":
            fill = "#B355EC" if self._hover else "#A646E0"
            fg, line = "#FFFFFF", ""
        else:
            fill = "#FAF5FE" if self._hover else "#FFFFFF"
            fg = "#8B2FC9" if self._hover else "#463E52"
            line = "#C7AEE3" if self._hover else "#DBD2E8"
        self.delete("all")
        if line:
            # 用两层实心圆角模拟 1px 描边，避免 outline 在平滑多边形上出现锯齿
            self.create_polygon(_rr_points(1, 1, w - 1, h - 1, r), smooth=True, fill=line, outline="")
            self.create_polygon(_rr_points(2, 2, w - 2, h - 2, max(r - 1, 1)), smooth=True,
                                fill=fill, outline="")
        else:
            self.create_polygon(_rr_points(1, 1, w - 1, h - 1, r), smooth=True, fill=fill, outline="")
        self.create_text(w / 2, h / 2 + 1, text=self._text, fill=fg, font=self._font)

    def _enter(self, _e=None):
        if not self._enabled:
            return
        self._hover = True
        self.configure(cursor="hand2")
        self._render()

    def _leave(self, _e=None):
        self._hover = False
        self._render()

    def _click(self, _e=None):
        if self._enabled and self._command:
            self._command()

    def set_enabled(self, on):
        self._enabled = bool(on)
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self._render()

    def set_text(self, text):
        self._text = text
        self._render()


class CheckRow(tk.Frame):
    """自绘复选框，避免 clam 主题下叉号样式的原生 indicator。"""

    def __init__(self, master, text, var, bg=CARD):
        super().__init__(master, bg=bg, cursor="hand2")
        self.var = var
        self.box = tk.Canvas(self, width=18, height=18, bg=bg, highlightthickness=0, bd=0)
        self.box.pack(side="left", padx=(0, 8))
        self.lbl = tk.Label(self, text=text, bg=bg, fg=TEXT2, font=FONT_SMALL, cursor="hand2")
        self.lbl.pack(side="left")
        for w in (self, self.box, self.lbl):
            w.bind("<Button-1>", self.toggle)
        self.paint()

    def paint(self):
        on = bool(self.var.get())
        self.box.delete("all")
        if on:
            self.box.create_polygon(_rr_points(1, 1, 17, 17, 4.5), smooth=True, fill=PRIMARY, outline="")
            self.box.create_line(5, 9.2, 7.8, 12.5, 13, 6.2, fill="#FFFFFF", width=2,
                                 capstyle="round", joinstyle="round")
        else:
            self.box.create_polygon(_rr_points(1, 1, 17, 17, 4.5), smooth=True, fill="#DCD3E9", outline="")
            self.box.create_polygon(_rr_points(2.3, 2.3, 15.7, 15.7, 3.6), smooth=True, fill="#FFFFFF", outline="")

    def toggle(self, _e=None):
        self.var.set(not self.var.get())
        self.paint()


class Installer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} 安装程序")
        self.geometry("760x580")
        self.resizable(False, False)
        self.configure(bg=BG)
        try:
            if PAYLOAD_ICON.exists():
                self.iconbitmap(str(PAYLOAD_ICON))
        except Exception:
            pass

        self.dir_var = tk.StringVar(value=str(DEFAULT_DIR))
        self.desktop_var = tk.BooleanVar(value=True)
        self.startmenu_var = tk.BooleanVar(value=True)
        self.launch_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="准备就绪，点击「开始安装」")

        self._style()
        self.build()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Inst.TCheckbutton", background=CARD, foreground=TEXT2, font=FONT_SMALL)
        style.map("Inst.TCheckbutton", background=[("active", CARD)], foreground=[("active", PRIMARY)])
        style.configure("Inst.Horizontal.TProgressbar", troughcolor="#EEE4F9", background=PRIMARY,
                        bordercolor="#EEE4F9", lightcolor=PRIMARY, darkcolor=PRIMARY, thickness=9)

    def build(self):
        head = tk.Canvas(self, height=132, bg=PRIMARY, highlightthickness=0, bd=0)
        head.pack(fill="x")
        self._head_img = None
        self._avatar_img = None
        if PAYLOAD_BANNER.exists():
            self._head_img = tk.PhotoImage(file=str(PAYLOAD_BANNER))
            head.create_image(0, 0, anchor="nw", image=self._head_img)
        if PAYLOAD_ROUND.exists():
            raw = tk.PhotoImage(file=str(PAYLOAD_ROUND))
            self._avatar_img = raw.subsample(2, 2)
            self._avatar_raw = raw
            head.create_image(30, 33, anchor="nw", image=self._avatar_img)
        head.create_text(114, 56, text="BandoriOneStop", anchor="w", fill="#FFFFFF", font=FONT_TITLE)
        head.create_text(116, 84, text="BangDream 一条龙  ·  安装程序", anchor="w",
                         fill="#FDE9FF", font=FONT_SMALL)
        head.create_text(116, 104, text=f"版本 {VERSION}", anchor="w", fill="#EFD9FF", font=FONT_TINY)

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=22, pady=16)

        card = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=22, pady=18)

        tk.Label(inner, text="安装到当前用户目录，无需管理员权限，不修改系统设置。",
                 bg=CARD, fg=TEXT, font=FONT, justify="left").pack(anchor="w")

        tk.Label(inner, text="安装位置", bg=CARD, fg=TEXT3, font=FONT_TINY).pack(anchor="w", pady=(18, 4))
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x")
        tk.Entry(row, textvariable=self.dir_var, font=FONT_SMALL, bd=0, relief="flat",
                 bg="#FBF8FE", fg=TEXT, insertbackground=TEXT,
                 highlightthickness=1, highlightbackground=BORDER, highlightcolor=PRIMARY
                 ).pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        PillButton(row, "浏览…", self.choose_dir, kind="ghost", width=78, height=34,
                   font=FONT_SMALL).pack(side="left")

        tk.Label(inner, text="目录已存在时会覆盖旧版本，配置与已采集模板保留在用户数据目录。",
                 bg=CARD, fg=TEXT3, font=FONT_TINY).pack(anchor="w", pady=(7, 0))

        tk.Label(inner, text="选项", bg=CARD, fg=TEXT3, font=FONT_TINY).pack(anchor="w", pady=(18, 4))
        opts = tk.Frame(inner, bg=CARD)
        opts.pack(fill="x")
        for text, var in (("创建桌面快捷方式", self.desktop_var),
                          ("创建开始菜单项", self.startmenu_var),
                          ("安装完成后立即启动", self.launch_var)):
            CheckRow(opts, text, var, bg=CARD).pack(anchor="w", pady=3)

        self.progress = ttk.Progressbar(inner, mode="determinate", maximum=100,
                                        style="Inst.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(22, 8))
        tk.Label(inner, textvariable=self.status_var, bg=CARD, fg=TEXT2, font=FONT_TINY).pack(anchor="w")

        foot = tk.Frame(self, bg=BG)
        foot.pack(fill="x", padx=24, pady=(2, 16))
        self.install_btn = PillButton(foot, "开始安装", self.start_install, kind="primary",
                                      width=150, height=44,
                                      font=("Microsoft YaHei UI", 10, "bold"))
        self.install_btn.pack(side="right")
        PillButton(foot, "退出", self.on_close, kind="ghost", width=88,
                   height=44).pack(side="right", padx=(0, 10))
        tk.Label(foot, text="安装完成后可从桌面或开始菜单启动", bg=BG,
                 fg=TEXT3, font=FONT_TINY).pack(side="left", pady=(10, 0))

    def choose_dir(self):
        chosen = filedialog.askdirectory(initialdir=str(DEFAULT_DIR.parent), title="选择安装位置")
        if chosen:
            self.dir_var.set(str(Path(chosen) / APP_NAME))

    def set_status(self, text, value=None):
        self.status_var.set(text)
        if value is not None:
            self.progress["value"] = value
        self.update_idletasks()

    def start_install(self):
        target = Path(self.dir_var.get().strip())
        if not str(target):
            messagebox.showwarning("安装位置", "请选择安装位置", parent=self)
            return
        if not PAYLOAD_EXE.exists():
            messagebox.showerror("安装包损坏", f"未找到主程序：{PAYLOAD_EXE}", parent=self)
            return
        self.install_btn.set_enabled(False)
        self.install_btn.set_text("正在安装…")
        threading.Thread(target=self.do_install, args=(target,), daemon=True).start()

    def do_install(self, target: Path):
        try:
            exe_dst = perform_install(
                target,
                desktop=self.desktop_var.get(),
                startmenu=self.startmenu_var.get(),
                progress=lambda msg, val: self.after(0, self.set_status, msg, val),
            )
            self.after(0, self.finish, exe_dst, self.launch_var.get())
        except Exception as exc:
            self.after(0, self.fail, repr(exc))

    def finish(self, exe: Path, launch: bool):
        messagebox.showinfo(
            "安装完成",
            f"{APP_TITLE} 已安装完成。\n\n程序位置：{exe.parent}\n"
            "可以从桌面或开始菜单启动。",
            parent=self,
        )
        if launch:
            try:
                subprocess.Popen(
                    [str(exe)], cwd=str(exe.parent),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
        self.destroy()

    def fail(self, message: str):
        self.install_btn.set_enabled(True)
        self.install_btn.set_text("重新安装")
        self.set_status("安装失败", 0)
        messagebox.showerror("安装失败", message, parent=self)

    def on_close(self):
        self.destroy()


def main():
    # 静默安装（用于自动化测试 / 批量部署）
    if "--silent" in sys.argv:
        target = DEFAULT_DIR
        if "--dir" in sys.argv:
            target = Path(sys.argv[sys.argv.index("--dir") + 1])
        skip_shortcut = "--no-shortcut" in sys.argv
        exe = perform_install(
            target,
            desktop=not skip_shortcut,
            startmenu=not skip_shortcut,
            progress=lambda msg, val: print(f"[{val:3d}%] {msg}", flush=True),
        )
        print("INSTALLED:", exe, flush=True)
        return

    app = Installer()
    app.mainloop()


if __name__ == "__main__":
    main()
