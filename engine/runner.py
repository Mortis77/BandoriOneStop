"""任务解释器。模板找不到会明确报错，不会盲点。"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

from .presets import PRESETS
from .vision import find_template


class Stopped(Exception):
    pass


class TaskError(Exception):
    pass


class Runner:
    def __init__(self, device, config: dict):
        self.device = device
        self.config = config
        self.templates_dir = Path(config.get("templates_dir", "templates"))
        self.threshold = float(config.get("threshold", 0.85))
        self.interval = float(config.get("step_interval_ms", 250)) / 1000.0
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self.running = False
        self.current_task = ""
        self.current_step = ""
        self.error = ""
        self.dry_run = True
        self.logs = []

    # ---------- 状态 ----------
    def log(self, level, text):
        with self._lock:
            self.logs.append({"time": datetime.now().strftime("%H:%M:%S"), "level": level, "text": str(text)})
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
        self.stop_event.set()
        self.log("warn", "收到停止请求")

    # ---------- 启动 ----------
    def start(self, task_ids, options, dry_run=True):
        if self.running:
            return False, "已有任务在运行"
        self.stop_event.clear()
        self.error = ""
        self.dry_run = bool(dry_run)
        self.running = True
        self._thread = threading.Thread(target=self._run, args=(task_ids, options), daemon=True)
        self._thread.start()
        return True, "已启动"

    def _run(self, task_ids, options):
        try:
            for task_id in task_ids:
                preset = PRESETS.get(task_id)
                if not preset:
                    self.log("error", f"未知任务: {task_id}")
                    continue
                self.current_task = preset["name"]
                self.current_step = "检查模板"
                self.log("info", f"===== {preset['name']} =====")
                missing = [t for t in preset["templates"] if not (self.templates_dir / f"{t}.png").exists()]
                if missing:
                    msg = "缺少模板：" + "、".join(missing)
                    self.log("error", msg)
                    self.error = msg
                    break
                try:
                    self._exec_steps(preset["steps"], options)
                except Stopped:
                    self.log("warn", "任务已停止")
                    break
                except TaskError as exc:
                    self.log("error", str(exc))
                    self.error = str(exc)
                    break
                except Exception as exc:
                    self.log("error", f"异常: {exc!r}")
                    self.error = repr(exc)
                    break
        finally:
            self.running = False
            self.current_task = ""
            self.current_step = ""
            self.log("info", "全部任务结束")

    # ---------- 工具 ----------
    @staticmethod
    def _resolve(value, options):
        if isinstance(value, str) and value.startswith("@"):
            return options.get(value[1:], value)
        return value

    def _check_stop(self):
        if self.stop_event.is_set():
            raise Stopped()

    def _has_template(self, template):
        return (self.templates_dir / f"{template}.png").exists()

    def _find(self, template, timeout=10.0):
        path = self.templates_dir / f"{template}.png"
        if not path.exists():
            raise TaskError(f"模板不存在: {template}")
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            self._check_stop()
            try:
                shot = self.device.screenshot()
            except Exception as exc:
                raise TaskError(f"截图失败: {exc}") from exc
            hit = find_template(shot, path, self.threshold)
            if hit:
                return hit
            time.sleep(0.12)
        return None

    # ---------- 算子 ----------
    def _exec_steps(self, steps, options):
        for step in steps:
            self._check_stop()
            op = step.get("op")
            self.current_step = op
            if op == "tap_template" or op == "optional_tap_template":
                template = str(self._resolve(step.get("template", ""), options))
                required = step.get("required", op == "tap_template")
                if self.dry_run:
                    # 干跑只校验模板是否采集、步骤序列是否完整，不模拟真实画面跳转。
                    if not self._has_template(template):
                        if required:
                            raise TaskError(f"干跑校验失败，缺少模板: {template}")
                        self.log("warn", f"干跑可选项缺失: {template}")
                    else:
                        self.log("tap", f"[dry-run] 将点击模板 {template}（不检查画面）")
                else:
                    timeout = float(self._resolve(step.get("timeout", 10), options))
                    hit = self._find(template, timeout)
                    if hit:
                        dx = float(step.get("offset_x", 0))
                        dy = float(step.get("offset_y", 0))
                        x, y = hit["x"] + dx, hit["y"] + dy
                        self.log("tap", f"{template}  ({x:.0f},{y:.0f})  匹配 {hit['score']:.2f}")
                        self.device.tap(x, y)
                    elif required:
                        raise TaskError(f"等待超时，找不到模板: {template}")
                    else:
                        self.log("warn", f"未找到可选项: {template}")
            elif op == "wait_template":
                template = str(self._resolve(step.get("template", ""), options))
                if self.dry_run:
                    if not self._has_template(template):
                        raise TaskError(f"干跑校验失败，缺少模板: {template}")
                    self.log("info", f"[dry-run] 将等待画面: {template}")
                else:
                    hit = self._find(template, float(self._resolve(step.get("timeout", 10), options)))
                    if not hit:
                        raise TaskError(f"等待超时，找不到模板: {template}")
                    self.log("info", f"确认画面: {template} ({hit['score']:.2f})")
            elif op == "tap":
                x = self._resolve(step.get("x", 0), options)
                y = self._resolve(step.get("y", 0), options)
                self.log("tap", f"坐标 ({x},{y})" + ("  [dry-run]" if self.dry_run else ""))
                if not self.dry_run:
                    self.device.tap(x, y)
            elif op == "swipe":
                p = [self._resolve(step.get(k, 0), options) for k in ("x1", "y1", "x2", "y2")]
                duration = self._resolve(step.get("duration", 300), options)
                self.log("tap", f"滑动 {p}" + ("  [dry-run]" if self.dry_run else ""))
                if not self.dry_run:
                    self.device.swipe(*p, duration)
            elif op == "goto_home":
                anchor = str(self._resolve(step.get("template", "主页"), options))
                max_i = int(self._resolve(step.get("max", 60), options))
                path = self.templates_dir / f"{anchor}.png"
                if self.dry_run:
                    self.log("info", f"[dry-run] 将返回主页直到出现: {anchor}（最多 {max_i} 次）")
                else:
                    # 抽卡结果页、结算弹窗、赛后对话都吃返回键无效。
                    # 先点已知关闭类按钮；打歌中检测到暂停键则等待演出结束，绝不盲按返回。
                    # 不要用粉色按钮类模板（跳过/确定）做通用返回锚点：
                    # 主页「演出」也是粉色按钮，误匹配会把人带进演出页。
                    # 赛后弹窗由任务流程内的专用链处理，这里只做安全收敛。
                    close_order = [
                        "结果确定", "招募结果关闭", "确定弹窗OK",
                        "确定弹窗2", "确定弹窗", "关闭", "返回",
                    ]
                    pause_path = self.templates_dir / "暂停按钮.png"
                    # 结算页动画未结束时截图容易误判，先等页面稳定。
                    time.sleep(1.5)
                    # 主页有多个稳定锚点：底部「招募」+ 右下大「演出」按钮。
                    # 任一命中即认定已到主页，避免在主页里继续点左上角反而打开资料页。
                    home_anchors = [path]
                    play_path = self.templates_dir / "演出.png"
                    if play_path.exists():
                        home_anchors.append(play_path)
                    blocked = set()
                    last_t = None
                    same_n = 0
                    back_n = 0
                    close_clicks = 0
                    reached = False
                    for i in range(max_i):
                        self._check_stop()
                        shot = self.device.screenshot()
                        if any(find_template(shot, hp, self.threshold) for hp in home_anchors):
                            reached = True
                            self.log("info", f"已回到主页（第 {i} 次检查）")
                            break
                        if pause_path.exists() and find_template(shot, pause_path, self.threshold):
                            self.log("info", "检测到演出进行中，等待自动演出结束（不按返回键）")
                            time.sleep(3.0)
                            continue
                        picked = None
                        for t in close_order:
                            if t in blocked:
                                continue
                            p = self.templates_dir / f"{t}.png"
                            if not p.exists():
                                continue
                            hit = find_template(shot, p, self.threshold)
                            if hit:
                                picked = (t, hit)
                                break
                        if picked:
                            t, hit = picked
                            close_clicks += 1
                            if t == last_t:
                                same_n += 1
                            else:
                                last_t, same_n = t, 1
                            # 两个关闭模板交替命中也要算总账，否则会无限循环。
                            if close_clicks > 8 or same_n > 3:
                                blocked.add(t)
                                if close_clicks > 8:
                                    blocked.update(close_order)
                                self.log("warn", f"返回主页：{t} 点击无效，换下一种方式")
                                self.device.tap(50, 45)
                                back_n += 1
                            else:
                                self.log("info", f"返回主页：点击 {t} ({hit['x']:.0f},{hit['y']:.0f})")
                                self.device.tap(hit["x"], hit["y"])
                        else:
                            last_t, same_n = None, 0
                            back_n += 1
                            self.log("info", f"返回主页：点左上角返回（第 {back_n} 次）")
                            self.device.tap(50, 45)
                        # 连点多次仍无进展说明这条路走不通，及时失败，别把游戏点进死循环。
                        if back_n >= 12:
                            raise TaskError("返回主页失败：连点左上角 12 次无进展，请手动检查当前页面")
                        time.sleep(1.2)
                    if not reached:
                        raise TaskError(f"尝试 {max_i} 次仍未回到主页")
            elif op == "keyevent":
                code = self._resolve(step.get("code", 4), options)
                self.log("tap", f"返回键 {code}" + ("  [dry-run]" if self.dry_run else ""))
                if not self.dry_run:
                    self.device.keyevent(int(code))
            elif op == "sleep":
                ms = float(self._resolve(step.get("ms", 300), options))
                end = time.monotonic() + ms / 1000.0
                while time.monotonic() < end:
                    self._check_stop()
                    time.sleep(min(0.1, max(0, end - time.monotonic())))
            elif op == "repeat":
                times = int(self._resolve(step.get("times", 1), options))
                for i in range(times):
                    self._check_stop()
                    self.log("info", f"循环 {i + 1}/{times}")
                    self._exec_steps(step.get("steps", []), options)
            elif op == "until_template":
                template = str(self._resolve(step.get("template", ""), options))
                max_i = int(self._resolve(step.get("max", 30), options))
                if self.dry_run:
                    if not self._has_template(template):
                        raise TaskError(f"干跑校验失败，缺少模板: {template}")
                    self.log("info", f"[dry-run] 将循环直到画面: {template}（最多 {max_i} 次），体内步骤试跑一次")
                    self._exec_steps(step.get("steps", []), options)
                else:
                    found = False
                    for i in range(max_i):
                        self._check_stop()
                        if self._find(template, 0.3):
                            self.log("info", f"到达目标画面: {template}")
                            found = True
                            break
                        self._exec_steps(step.get("steps", []), options)
                    if not found:
                        raise TaskError(f"循环 {max_i} 次仍未出现: {template}")
            elif op == "while_template":
                template = str(self._resolve(step.get("template", ""), options))
                max_i = int(self._resolve(step.get("max", 30), options))
                if self.dry_run:
                    if not self._has_template(template):
                        raise TaskError(f"干跑校验失败，缺少模板: {template}")
                    self.log("info", f"[dry-run] 将循环当画面为: {template}（最多 {max_i} 次），体内步骤试跑一次")
                    self._exec_steps(step.get("steps", []), options)
                else:
                    for i in range(max_i):
                        self._check_stop()
                        if not self._find(template, 0.3):
                            self.log("info", f"画面已离开: {template}")
                            break
                        self._exec_steps(step.get("steps", []), options)
            else:
                raise TaskError(f"未知算子: {op}")
            if op != "sleep":
                time.sleep(self.interval)
