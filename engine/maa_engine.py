"""MaaFramework 版任务引擎。

对 GUI 暴露的接口与旧 Runner 完全一致（start / stop / status / log），
所以界面层一行都不用改：识别、点击、流程推进全部交给 MaaFramework。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from . import maa_pipeline
from .presets import PRESETS

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
if FROZEN:
    USER_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "BandoriOneStop"
else:
    USER_DIR = ROOT

DEFAULT_ADB = r"D:\MuMuPlayer\nx_main\adb.exe"
SCREEN_LONG_SIDE = 1600  # 模板按 1600x900 采集，截图必须保持原尺寸

_init_done = False


def _init_maa():
    """全局选项只设一次，重复调用会覆盖用户的日志目录。"""
    global _init_done
    if _init_done:
        return
    from maa.toolkit import Toolkit

    opt_dir = USER_DIR / "maa_option"
    opt_dir.mkdir(parents=True, exist_ok=True)
    Toolkit.init_option(opt_dir, {
        "logging": True,
        "stdout_level": 2,
        "save_draw": False,
        "save_on_error": True,
    })
    _init_done = True


class MaaEngine:
    def __init__(self, device=None, config=None):
        # 兼容旧 Runner(device, config) 的实例化方式
        if config is None and isinstance(device, dict):
            device, config = None, device
        config = config or {}
        self.device = device
        self.config = config
        self.threshold = float(config.get("threshold", 0.85))
        self.interval = float(config.get("step_interval_ms", 250)) / 1000.0
        # 必须绝对路径：自定义动作跑在 Maa 的工作线程里，相对路径会解析到别处
        self.templates_dir = Path(config.get("templates_dir") or (ROOT / "templates")).resolve()
        self.bundle_dir = Path(config.get("maa_bundle") or (USER_DIR / "maa")).resolve()

        self._lock = threading.Lock()
        self._thread = None
        self.running = False
        self.current_task = ""
        self.current_step = ""
        self.error = ""
        self.dry_run = True
        self.logs: list[dict] = []

        self._ctrl = None
        self._ctrl_serial = None
        self._tasker = None
        self._resource = None
        self._stop_flag = False
        _init_maa()

    # ---------- 日志 / 状态（与旧 Runner 一致） ----------
    def log(self, level, text):
        with self._lock:
            self.logs.append({"time": datetime.now().strftime("%H:%M:%S"),
                              "level": level, "text": str(text)})
            if len(self.logs) > 1000:
                self.logs = self.logs[-1000:]

    def status(self):
        with self._lock:
            return {
                "running": self.running,
                "current_task": self.current_task,
                "current_step": self.current_step,
                "error": self.error,
                "dry_run": self.dry_run,
                "logs": self.logs[-300:],
            }

    def stop(self):
        self._stop_flag = True
        if self._tasker is not None:
            try:
                self._tasker.post_stop()
                self.log("warn", "已请求停止 MaaFramework 任务")
            except Exception:
                pass
        self.log("warn", "收到停止请求")

    # ---------- 设备 ----------
    def _adb_path(self):
        return self.config.get("adb_path") or DEFAULT_ADB

    def _ensure_controller(self):
        serial = self.config.get("serial") or "127.0.0.1:16416"
        if self._ctrl is not None and self._ctrl_serial == serial:
            if self._ctrl.connected:
                return self._ctrl
        from maa.controller import AdbController

        ctrl = AdbController(self._adb_path(), serial, config={})
        ctrl.set_screenshot_target_long_side(SCREEN_LONG_SIDE)
        job = ctrl.post_connection()
        job.wait()
        if not ctrl.connected:
            raise RuntimeError(f"连接失败: {serial}")
        self._ctrl, self._ctrl_serial = ctrl, serial
        self.log("info", f"MaaFramework 已连接 {serial}")
        return ctrl

    # ---------- 资源 ----------
    def _sync_images(self):
        """把采集到的模板同步进 bundle/image，Maa 只认这个目录。"""
        src = self.templates_dir
        dst = self.bundle_dir / "image"
        dst.mkdir(parents=True, exist_ok=True)
        if not src.exists():
            return 0
        n = 0
        for p in src.glob("*.png"):
            target = dst / p.name
            try:
                if target.exists() and target.stat().st_size == p.stat().st_size:
                    continue
                shutil.copy2(p, target)
                n += 1
            except Exception:
                continue
        return n

    def _write_pipeline(self, task_id, options):
        entry, nodes = maa_pipeline.build(task_id, options, {
            "threshold": self.threshold,
            "templates_dir": str(self.templates_dir),
            "interval": self.interval,
        })
        pipe_dir = self.bundle_dir / "pipeline"
        pipe_dir.mkdir(parents=True, exist_ok=True)
        # 每次只保留当前任务的链路，避免不同任务的同名节点互相覆盖
        for old in pipe_dir.glob("*.json"):
            try:
                old.unlink()
            except Exception:
                pass
        (pipe_dir / f"{task_id}.json").write_text(
            json.dumps(nodes, ensure_ascii=False, indent=2), encoding="utf-8")
        return entry, nodes

    def _build_resource(self):
        if self._resource is not None:
            try:
                self._resource.clear()
            except Exception:
                pass
        from maa.resource import Resource
        from . import maa_custom as mc

        copied = self._sync_images()
        if copied:
            self.log("info", f"同步模板 {copied} 张")

        res = Resource()
        ok = res.post_bundle(self.bundle_dir).wait().succeeded
        if not ok:
            raise RuntimeError(f"资源加载失败: {self.bundle_dir}")
        mc.GLOBAL_LOG = self.log
        for name, impl in (
            ("goto_home", mc.GotoHome()),
            ("close_popups", mc.ClosePopups()),
            ("press_back", mc.PressBack()),
            ("wait_live_end", mc.WaitLiveEnd()),
            ("repeat_tap", mc.RepeatTap()),
            ("scroll_find", mc.ScrollFind()),
            ("optional_tap", mc.OptionalTap()),
            ("optional_find", mc.OptionalFind()),
            ("tap_until", mc.TapUntil()),
            ("wait_for", mc.WaitFor()),
            ("gacha_round", mc.GachaRound()),
        ):
            res.register_custom_action(name, impl)
        self._resource = res
        return res

    # ---------- 执行 ----------
    def start(self, task_ids, options, dry_run=True):
        if self.running:
            return False, "已有任务在运行"
        if not task_ids:
            return False, "请至少勾选一个任务"
        self._stop_flag = False
        self.error = ""
        self.dry_run = bool(dry_run)
        self.running = True
        self._thread = threading.Thread(target=self._run, args=(list(task_ids), dict(options)), daemon=True)
        self._thread.start()
        return True, "已启动"

    def _check_templates(self, task_id):
        preset = PRESETS.get(task_id) or {}
        missing = [t for t in preset.get("templates", [])
                   if not (self.templates_dir / f"{t}.png").exists()]
        return missing

    def _run(self, task_ids, options):
        try:
            for task_id in task_ids:
                if self._stop_flag:
                    break
                preset = PRESETS.get(task_id)
                if not preset:
                    self.log("error", f"未知任务: {task_id}")
                    continue
                self.current_task = preset["name"]
                self.current_step = "检查模板"
                self.log("info", f"===== {preset['name']} =====")

                missing = self._check_templates(task_id)
                if missing:
                    msg = "缺少模板：" + "、".join(missing)
                    self.log("error", msg)
                    self.error = msg
                    break

                try:
                    if self.dry_run:
                        self._dry(task_id, options)
                    else:
                        self._execute(task_id, options)
                except Exception as exc:
                    msg = f"{type(exc).__name__}: {exc}"
                    self.log("error", msg)
                    self.error = msg
                    break
                if self.error:
                    break
        finally:
            self.running = False
            self.current_task = ""
            self.current_step = ""
            self.log("info", "全部任务结束")
            # 只在真正跑完（非干跑、无错误、用户没按停止）时收掉实例3。
            # 只动 index 3，实例1/2/4 一概不碰。
            if (not self.dry_run and not self.error and not self._stop_flag
                    and self.config.get("auto_close_instance3", True)):
                self._close_mumu_instance3()

    def _close_mumu_instance3(self):
        """任务结束后关闭 MuMu 实例3。管理器路径取自配置，找不到就只记日志。"""
        import subprocess

        manager = Path(str(self.config.get("manager_path") or ""))
        if not manager.is_file():
            self.log("warn", f"未找到 MuMuManager，跳过自动关模拟器: {manager}")
            return
        try:
            proc = subprocess.run(
                [str(manager), "control", "-v", "3", "shutdown"],
                capture_output=True, timeout=30,
            )
            if proc.returncode == 0:
                self.log("info", "任务完成，已自动关闭模拟器实例3")
            else:
                detail = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()[:160]
                self.log("warn", f"关闭实例3失败: {detail}")
        except Exception as exc:
            self.log("warn", f"关闭实例3失败: {type(exc).__name__}: {exc}")

    def _dry(self, task_id, options):
        """干跑：只生成 pipeline 并逐节点校验，不连设备。"""
        entry, nodes = self._write_pipeline(task_id, options)
        self.log("info", f"干跑：pipeline 生成 {len(nodes)} 个节点，入口 {entry}")
        missing = []
        for name, node in nodes.items():
            self.current_step = name
            for tpl in node.get("template", []):
                if not (self.templates_dir / tpl).exists():
                    missing.append(tpl)
        if missing:
            raise RuntimeError("干跑校验失败，缺少模板: " + "、".join(sorted(set(missing))))
        self.log("info", f"干跑通过：{len(nodes)} 个节点模板齐全，未操作游戏")

    def _execute(self, task_id, options):
        from maa.tasker import Tasker
        from maa.tasker import TaskerEventSink
        from maa.context import ContextEventSink

        self.current_step = "连接设备"
        ctrl = self._ensure_controller()

        self.current_step = "加载资源"
        entry, nodes = self._write_pipeline(task_id, options)
        self.log("info", f"pipeline {len(nodes)} 个节点，入口 {entry}")
        res = self._build_resource()

        engine = self

        class TaskSink(TaskerEventSink):
            def on_tasker_task(self, tk, noti, detail):
                if int(noti) == 2:
                    engine.log("info", f"任务完成: {detail.entry}")
                elif int(noti) == 3:
                    engine.log("error", f"任务失败: {detail.entry}")

        class NodeSink(ContextEventSink):
            def on_node_action(self, ctx, noti, detail):
                if int(noti) == 1:
                    engine.current_step = detail.name
                    engine.log("info", f"· {detail.name}")
                elif int(noti) == 3:
                    engine.log("warn", f"动作失败: {detail.name}")

            def on_node_recognition(self, ctx, noti, detail):
                if int(noti) == 3:
                    engine.log("warn", f"识别失败: {detail.name}")

        tk = Tasker()
        if not tk.bind(res, ctrl):
            raise RuntimeError("Tasker 绑定资源/控制器失败")
        tk.add_sink(TaskSink())
        tk.add_context_sink(NodeSink())
        self._tasker = tk

        job = tk.post_task(entry)
        det = job.wait().get()
        ok = bool(det.status.succeeded) if det is not None else False
        if self._stop_flag:
            self.log("warn", "任务已停止")
            return
        if not ok:
            self.error = f"{self.current_task} 执行失败（最后节点: {self.current_step}）"
            self.log("error", self.error)
            try:
                self.log("error", "排查：debug/on_error 下有失败时的截图")
            except Exception:
                pass
