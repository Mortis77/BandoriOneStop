"""MuMu / ADB 设备层。只做连接、截图、触控，不含游戏逻辑。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

DEFAULT_ADB = r"D:\MuMuPlayer\nx_main\adb.exe"
DEFAULT_MANAGER = r"D:\MuMuPlayer\nx_main\MuMuManager.exe"


def _child_env(cmd):
    """打包成 windowed exe 后，清理 PyInstaller 注入的路径并保证工具目录在 PATH 最前。

    否则 adb.exe 可能加载到错误的 DLL，或在没有控制台的环境下卡住。
    """
    if not getattr(sys, "frozen", False):
        return None
    env = os.environ.copy()
    mei = getattr(sys, "_MEIPASS", "")
    paths = [p for p in env.get("PATH", "").split(os.pathsep) if p and (not mei or not p.startswith(mei))]
    tool_dir = str(Path(cmd[0]).resolve().parent)
    env["PATH"] = os.pathsep.join([tool_dir] + paths)
    return env


def run_cmd(cmd, timeout=20, binary=False):
    try:
        p = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,  # windowed 程序没有控制台，不显式给 stdin 会挂起
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=_child_env(cmd),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"命令超时: {' '.join(map(str, cmd))}") from exc
    if binary:
        return p.stdout
    return p.stdout.decode("utf-8", "replace")


def list_mumu_devices(manager=DEFAULT_MANAGER):
    """调用 MuMuManager 读取所有实例，标出正在运行且有 adb 端口的实例。"""
    path = Path(manager)
    if not path.exists():
        return []
    raw = run_cmd([str(path), "info", "-v", "all"], timeout=15)
    start = raw.find("{")
    if start < 0:
        return []
    try:
        data = json.loads(raw[start:])
    except Exception:
        return []
    devices = []
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        devices.append(
            {
                "index": str(value.get("index", key)),
                "name": value.get("name", f"MuMu-{key}"),
                "running": bool(value.get("is_processed_started") or value.get("is_process_started") or value.get("player_state") == "start_finished"),
                "android_started": bool(value.get("is_android_started")),
                "adb_port": value.get("adb_port"),
                "android_version": value.get("android_version"),
            }
        )
    return devices


class ADBDevice:
    def __init__(self, adb_path=DEFAULT_ADB, serial=None):
        self.adb_path = adb_path
        self.serial = serial
        self._lock = threading.Lock()

    def _base(self):
        cmd = [self.adb_path]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd

    def _cmd(self, args, binary=False, timeout=20):
        with self._lock:
            return run_cmd(self._base() + args, timeout=timeout, binary=binary)

    def connect(self, serial):
        out = run_cmd([self.adb_path, "connect", serial], timeout=15).strip()
        self.serial = serial
        return out

    def state(self):
        if not self.serial:
            return None
        out = self._cmd(["get-state"], timeout=10).strip()
        return out if "device" in out else None

    def screenshot(self):
        data = self._cmd(["exec-out", "screencap", "-p"], binary=True, timeout=30)
        if not data.startswith(b"\x89PNG"):
            raise RuntimeError("截图失败：adb 返回的不是 PNG，请检查设备连接")
        return data

    def tap(self, x, y):
        # 部分游戏 UI 不响应 input tap，touchscreen tap 更接近真实触摸。
        return self._cmd(["shell", "input", "touchscreen", "tap", str(int(x)), str(int(y))], timeout=10)

    def swipe(self, x1, y1, x2, y2, duration=300):
        return self._cmd(
            ["shell", "input", "swipe", str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(duration))],
            timeout=10,
        )

    def keyevent(self, keycode):
        return self._cmd(["shell", "input", "keyevent", str(keycode)], timeout=10)
