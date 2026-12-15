"""MaaFramework 自定义动作。

框架负责"识别模板 + 点击"这类标准动作，这里只补 JSON 说不清的三种：
  - goto_home    从任意页面收敛回主页（关闭类模板升级、暂停检测、连点上限）
  - close_popups 反复点弹窗直到清干净
  - wait_live    等一场演出跑完（最长几分钟）

全部参数通过 custom_action_param 传入，模板目录和阈值跟 GUI 走。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import cv2
import numpy as np
from maa.custom_action import CustomAction


# ---------------- 工具 ----------------
def load_bgr(path: Path):
    """读图成 BGR。用二进制解码，绕开 Windows 中文路径。"""
    if not path.exists():
        return None
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except Exception:
        return None


def match_score(screen: np.ndarray, template: np.ndarray):
    """返回 (score, (cx, cy))；尺寸不合法返回 (0, None)。

    注意：Maa 的截图通道已经是 BGR（和 cv2.imdecode 一致），不做通道交换。
    之前两个方向都算一遍，等于每次匹配双倍内存，长任务里会把进程撑爆。
    """
    if screen is None or template is None:
        return 0.0, None
    h, w = template.shape[:2]
    if h > screen.shape[0] or w > screen.shape[1]:
        return 0.0, None
    try:
        res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        del res
        return float(mx), (loc[0] + w / 2, loc[1] + h / 2)
    except cv2.error:
        return 0.0, None


def grab(ctx) -> np.ndarray:
    """取当前画面，统一成 BGR。

    Maa 的截图通道在部分版本返回 RGB，这里两种顺序都算一遍取高分，
    避免因为通道顺序导致"明明在屏幕上却匹配不到"。
    """
    img = ctx.tasker.controller.post_screencap().wait().get()
    if img is None:
        raise RuntimeError("截图失败")
    return img


def find_best(screen: np.ndarray, template: np.ndarray):
    """单次匹配。通道顺序已经在 grab() 里统一过。"""
    return match_score(screen, template)


def is_in_live(screen: np.ndarray, pause_tpl=None, skip_tpl=None) -> bool:
    """判断是不是在打歌画面。

    打歌时背景是纯黑，中间只有轨道，亮度极低；主页/弹窗都远高于这个值。
    但生日剧情对话同样是黑底白字，光看亮度会误判成演出中，导致 goto_home
    一直死等。所以暗画面必须用右上角「暂停按钮」二次确认。

    演出结束后的剧情页（深色舞台背景 + 立绘）也会骗过亮度判断，而且顶部
    工具栏上的「跳过」和演出里的暂停按钮位置接近。这类页面只要命中「跳过」
    就能确定不是打歌中，直接否决。
    """
    if screen is None or screen.size == 0:
        return False
    if skip_tpl is not None:
        skip_score, _ = match_score(screen, skip_tpl)
        if skip_score >= 0.85:
            return False
    h, w = screen.shape[:2]
    mid = screen[int(h * 0.15):int(h * 0.85), int(w * 0.30):int(w * 0.70)]
    if float(mid.mean()) >= 70.0:
        return False
    if pause_tpl is None:
        return True
    score, _ = match_score(screen, pause_tpl)
    return score >= 0.75


def click(ctx, x, y):
    ctx.tasker.controller.post_click(int(x), int(y)).wait()


def screen_sig(screen: np.ndarray) -> str:
    """画面的粗粒度指纹，用来判断一次点击有没有真的推进页面。"""
    if screen is None or screen.size == 0:
        return ""
    small = cv2.resize(screen, (80, 45), interpolation=cv2.INTER_AREA)
    return hash(small.tobytes())


def tap_direct(ctx, x, y):
    click(ctx, x, y)


# 由 MaaEngine 注入，把自定义动作里的日志接回 GUI 的日志区
GLOBAL_LOG = None


class _Base(CustomAction):
    """统一解析参数、加载模板、上报日志。"""

    def setup(self, argv):
        try:
            param = json.loads(argv.custom_action_param or "{}")
        except Exception:
            param = {}
        self.dir = Path(param.get("templates_dir", "templates"))
        self.threshold = float(param.get("threshold", 0.85))
        self.interval = float(param.get("interval", 0.35))
        self.log = param.get("log")
        return param

    def template(self, name):
        return load_bgr(self.dir / f"{name}.png")

    def say(self, level, text):
        if GLOBAL_LOG is not None:
            try:
                GLOBAL_LOG(level, text)
            except Exception:
                pass

    def find(self, screen, name, threshold=None):
        tpl = self.template(name)
        if tpl is None:
            return 0.0, None
        score, pos = find_best(screen, tpl)
        th = self.threshold if threshold is None else float(threshold)
        return (score, pos) if score >= th else (0.0, None)


# ---------------- 返回主页 ----------------
class GotoHome(_Base):
    """把任意页面收敛回主页。

    结算链现在会经过：得分页 → 经验页 → 活动报告 → 解锁弹窗 → 奖励弹窗 →
    剧情页，所以关闭类模板必须按这个顺序一路点下去。每次点击后比较画面指纹，
    连续两次没变化就把该模板拉黑，避免「下一步」在同一页反复点成死循环。
    """

    CLOSE_ORDER = [
        "抽卡跳过", "抽卡SKIP右上角",
        "返回", "剧情菜单", "跳过确认", "跳过",
        "招募结果确定", "确定弹窗", "确定弹窗OK", "确定弹窗2", "关闭",
        "结算确定", "下一步2", "下一步",
    ]

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        anchors = param.get("anchors", ["主页", "演出"])
        max_i = int(param.get("max", 80))
        anchor_th = float(param.get("anchor_threshold", 0.80))
        close_th = float(param.get("close_threshold", 0.90))

        time.sleep(1.2)  # 结算动画没走完时截图容易误判
        blocked: dict[str, int] = {}
        click_count: dict[str, int] = {}
        hard_blocked: set[str] = set()
        prev_clicked = None
        prev_sig = ""
        blind = 0
        menu_used = 0
        back_n = 0

        for i in range(max_i):
            screen = grab(context)
            sig = screen_sig(screen)

            # 上一次点的按钮如果没让画面变化，记一次无效
            if prev_clicked:
                if sig == prev_sig:
                    blocked[prev_clicked] = blocked.get(prev_clicked, 0) + 1
                    if blocked[prev_clicked] == 2:
                        self.say("warn", f"返回主页：{prev_clicked} 点击无效，改用其他方式")
                elif prev_clicked not in hard_blocked:
                    blocked[prev_clicked] = 0
                prev_clicked = None

            for a in anchors:
                tpl = self.template(a)
                if tpl is None:
                    continue
                score, pos = find_best(screen, tpl)
                # 主页的「演出」在底部导航栏（y≈810）。城市地图上有同样式的
                # CIRCLE 图标（y≈400），只靠模板分数会误判，必须看位置。
                if score >= anchor_th and pos and pos[1] > screen.shape[0] * 0.72:
                    # 奖励结算后游戏会延迟跳到城市地图，刚看到主页就返回会被
                    # 随后的跳转打回地图。等 2.5 秒复核一次，稳定才算数。
                    time.sleep(2.5)
                    screen2 = grab(context)
                    score2, pos2 = find_best(screen2, tpl) if screen2 is not None else (0.0, None)
                    if score2 >= anchor_th and pos2 and pos2[1] > screen2.shape[0] * 0.72:
                        self.say("info", f"已回到主页（第 {i} 次检查，{a}={score2:.2f} @y={pos2[1]:.0f}）")
                        return True
                    self.say("info", f"主页疑似闪现（{a}={score:.2f}），页面又变了，继续收敛")
                    screen = screen2
                    sig = screen_sig(screen)
                    continue

            if is_in_live(screen, self.template("暂停按钮"), self.template("跳过")) or self.find(screen, "暂停按钮")[0]:
                self.say("info", "演出进行中，等待结束（不按返回键）")
                prev_clicked = None
                time.sleep(4.0)
                blind = 0
                continue

            # 这两个 Unity 弹窗点按钮没用，只能按返回键；点「关闭」还会反复弹。
            back_popup = next(
                (n for n in ("付费星石不足弹窗", "体力回复弹窗", "故事播放弹窗") if self.find(screen, n)[0]),
                None,
            )
            if back_popup:
                self.say("info", f"返回主页：{back_popup}，按返回键")
                context.tasker.controller.post_press_key(4).wait()
                time.sleep(0.8)
                blind = 0
                prev_clicked = None
                continue

            picked = None
            for name in self.CLOSE_ORDER:
                if name in hard_blocked or blocked.get(name, 0) >= 2:
                    continue
                score, pos = self.find(screen, name)
                if score >= close_th:
                    picked = (name, pos, score)
                    break

            if picked:
                name, (x, y), score = picked
                blind = 0
                self.say("info", f"返回主页：点 {name} ({x:.0f},{y:.0f}) {score:.2f}")
                click(context, x, y)
                click_count[name] = click_count.get(name, 0) + 1
                if click_count[name] >= 3:
                    hard_blocked.add(name)
                    self.say("warn", f"返回主页：{name} 连点 {click_count[name]} 次无进展，停用")
                prev_clicked = name
                prev_sig = sig
            else:
                blind += 1
                prev_clicked = None
                if blind < 6:
                    # 活动报告 / 漫画有 3~10 秒加载动画，别急着点返回
                    time.sleep(1.0)
                    continue
                blind = 0
                if menu_used < 3:
                    menu_used += 1
                    back_n = 0
                    self.say("info", "返回主页：走菜单 → 主页")
                    tap_direct(context, 1520, 52)   # 右上角菜单
                    time.sleep(0.9)
                    tap_direct(context, 390, 305)   # 菜单里的「主页」
                    time.sleep(1.4)
                    continue
                back_n += 1
                self.say("info", f"返回主页：点左上角（第 {back_n} 次）")
                tap_direct(context, 50, 45)
                if back_n >= 8:
                    self.say("error", "返回主页失败：连点左上角 8 次无进展")
                    return False
                time.sleep(1.1)

        self.say("error", f"尝试 {max_i} 次仍未回到主页")
        return False


# ---------------- 按返回键 ----------------
class PressBack(_Base):
    """某些 Unity 弹窗点按钮无效，只能按系统返回键。"""

    DEFAULT = ["付费星石不足弹窗"]

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        names = param.get("templates", self.DEFAULT)
        max_n = int(param.get("max", 4))
        for _ in range(max_n):
            screen = grab(context)
            hit = next((n for n in names if self.find(screen, n)[0]), None)
            if not hit:
                break
            self.say("info", f"按返回键关闭 {hit}")
            context.tasker.controller.post_press_key(4).wait()
            time.sleep(0.8)
        return True


# ---------------- 清弹窗 ----------------
class ClosePopups(_Base):
    """反复点关闭类按钮；等待加载的时间不占用点击次数。"""

    DEFAULT = ["确定弹窗", "确定弹窗OK", "确定弹窗2", "关闭"]

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        names = param.get("templates", self.DEFAULT)
        max_clicks = int(param.get("rounds", 6))
        wait_limit = float(param.get("wait_limit", 30))
        clicked = 0
        deadline = time.time() + wait_limit

        while clicked < max_clicks and time.time() < deadline:
            screen = grab(context)
            hit = None
            for name in names:
                score, pos = self.find(screen, name)
                if score:
                    hit = (name, pos, score)
                    break
            if hit:
                name, (x, y), score = hit
                self.say("tap", f"{name}  ({x:.0f},{y:.0f})  {score:.2f}")
                click(context, x, y)
                clicked += 1
                time.sleep(max(self.interval, 0.35))
            else:
                # 结算 / 活动报告页有数秒加载动画，安静等，不提前 break
                time.sleep(0.9)

        self.say("info", f"弹窗清理完成（点了 {clicked} 次）")
        return True


# ---------------- 等演出结束 ----------------
class WaitLiveEnd(_Base):
    """打歌期间只等待，不点击。检测到结算或主页即返回。"""

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        targets = param.get("until", ["演出结算", "下一步"])
        timeout = float(param.get("timeout", 600))
        # 演出期间频繁截 1600x900 的图会让模拟器更慢（3D 演出尤其明显），
        # 先静默等一段加载，再低频轮询。
        time.sleep(float(param.get("warmup", 25)))
        deadline = time.time() + timeout

        while time.time() < deadline:
            screen = grab(context)
            # 生命值耗尽会弹「演出失败」，不处理会一直等到超时
            # 阈值 0.85：正常画面最高只到 0.673，真弹窗是 1.00，留足余量
            score, pos = self.find(screen, "演出失败退出", threshold=0.85)
            if score:
                self.say("warn", f"演出失败（生命值耗尽），退出  ({pos[0]:.0f},{pos[1]:.0f})  {score:.2f}")
                context.tasker.controller.post_click(int(pos[0]), int(pos[1])).wait()
                time.sleep(1.5)
                for _ in range(6):
                    s2 = grab(context)
                    # 「退出确认」在主页/抽卡结果/选曲页都会给出 0.81~0.82 的假分，
                    # 真弹窗才是 1.00，阈值必须抬到 0.90 以上，否则会误点页面其他位置
                    ok2, p2 = self.find(s2, "退出确认", threshold=0.92)
                    if ok2:
                        self.say("tap", f"退出确认  ({p2[0]:.0f},{p2[1]:.0f})  {ok2:.2f}")
                        context.tasker.controller.post_click(int(p2[0]), int(p2[1])).wait()
                        time.sleep(2)
                        break
                    time.sleep(1.0)
                self.say("info", "本轮演出作废，返回等待主页")
                return True
            for name in targets:
                score, _ = self.find(screen, name)
                if score:
                    self.say("info", f"演出结束（识别到 {name}）")
                    return True
            time.sleep(float(param.get("interval", 5.0)))

        self.say("error", f"等待演出结束超时（{timeout:.0f}s）")
        return False


# ---------------- 可选点击 ----------------
class OptionalTap(_Base):
    """"有就点，没有就跳过"。

    为什么不用 pipeline 的 next 候选：Maa 遍历 next 列表时对每个候选只识别一次，
    节点自己的 timeout 不生效。页面还在加载时必然漏掉，所以这里自己轮询。
    """

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        names = param.get("templates", [])
        timeout = float(param.get("timeout", 6))
        deadline = time.time() + timeout

        while time.time() < deadline:
            screen = grab(context)
            for name in names:
                score, pos = self.find(screen, name)
                if score:
                    self.say("tap", f"{name}  ({pos[0]:.0f},{pos[1]:.0f})  {score:.2f}")
                    click(context, *pos)
                    time.sleep(max(self.interval, 0.3))
                    return True
            time.sleep(0.35)

        self.say("warn", "未找到可选项: " + "、".join(names))
        return True  # 可选项缺失不算失败


# ---------------- 点模板直到下一页出现 ----------------
class TapUntil(_Base):
    """反复点同一个按钮，直到目标页面出现。

    Maa 的模板点击偶尔会被 Unity 页面吞掉（尤其是刚切页的 1~2 秒），
    导航类步骤用这个动作兜底，避免整条链卡死在「点了一下但没反应」。
    """

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        template = param.get("template", "")
        until = param.get("until", [])
        until_absent = param.get("until_absent", [])
        timeout = float(param.get("timeout", 20))
        deadline = time.time() + timeout
        clicked = 0

        while time.time() < deadline:
            screen = grab(context)
            # 有些按钮点完就整页切换（如「演出开始」进打歌），没有稳定的
            # 新页面锚点可等。这类步骤改判「原按钮消失」，顺带兜住 Unity 吞点击。
            if until_absent and all(not self.find(screen, n)[0] for n in until_absent):
                self.say("info", f"页面已离开: {until_absent}")
                return True
            for name in until:
                score, _ = self.find(screen, name)
                if score:
                    self.say("info", f"页面已就绪: {name} ({score:.2f})")
                    return True
            tpl = self.template(template)
            if tpl is not None:
                score, pos = find_best(screen, tpl)
                if score >= self.threshold:
                    click(context, *pos)
                    clicked += 1
                    self.say("tap", f"{template} ({pos[0]:.0f},{pos[1]:.0f}) {score:.2f} → 等待 {until}")
            time.sleep(0.9)

        self.say("error", f"点击 {template} {clicked} 次后仍未出现 {until}")
        return False


# ---------------- 只确认不点击 ----------------
class OptionalFind(_Base):
    """可选确认：找到就返回成功，不点击。

    pipeline 里 hold 类型只该确认画面，不该触发点击。
    之前 hold + optional 走了 optional_tap，会把「自动演出已开」
    再点一次，等于把自动演出关掉。
    """

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        names = param.get("templates", [])
        timeout = float(param.get("timeout", 6))
        deadline = time.time() + timeout

        while time.time() < deadline:
            screen = grab(context)
            for name in names:
                score, pos = self.find(screen, name)
                if score:
                    self.say("info", f"画面已确认: {name} ({pos[0]:.0f},{pos[1]:.0f}) {score:.2f}")
                    return True
            time.sleep(0.35)

        self.say("info", "未出现可选画面，跳过: " + "、".join(names))
        return True  # 可选项缺失不算失败


# ---------------- 等画面出现 ----------------
class WaitFor(_Base):
    """等某个模板出现；超时算失败。用于"点完上一步，等下一页加载好"。"""

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        names = param.get("templates", [])
        timeout = float(param.get("timeout", 12))
        deadline = time.time() + timeout

        while time.time() < deadline:
            screen = grab(context)
            for name in names:
                score, pos = self.find(screen, name)
                if score:
                    self.say("info", f"画面就绪: {name} ({score:.2f})")
                    return True
            time.sleep(0.3)

        self.say("error", "等待超时: " + "、".join(names))
        return False


# ---------------- 滚屏找目标 ----------------
class ScrollFind(_Base):
    """列表里找不到目标就往上滑，直到出现或滑够次数。"""

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        name = param.get("template", "")
        rounds = int(param.get("max", 10))
        swipe = param.get("swipe", [110, 720, 110, 250, 450])
        x1, y1, x2, y2, dur = (int(v) for v in swipe)
        ctrl = context.tasker.controller

        for i in range(rounds):
            screen = grab(context)
            score, pos = self.find(screen, name)
            if score:
                self.say("info", f"找到 {name}（第 {i} 次滚动，{score:.2f}）")
                return True
            self.say("tap", f"滚动查找 {name}（{i + 1}/{rounds}）")
            ctrl.post_swipe(x1, y1, x2, y2, dur).wait()
            time.sleep(0.45)

        self.say("error", f"滚动 {rounds} 次仍未找到 {name}")
        return False


# ---------------- 抽卡一轮 ----------------
class GachaRound(_Base):
    """跳过动画 → 清结果页弹窗 → 点「再次招募」和「招募确认」。

    动画分好几段，SKIP 按钮会消失再出现，所以没命中时要等几轮再放弃。
    """

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        skips = param.get("skip_templates", [])
        pops = param.get("popup_templates", [])
        nexts = param.get("next_templates", [])
        rounds = int(param.get("rounds", 16))
        skip_timeout = float(param.get("skip_timeout", 30))
        popup_timeout = float(param.get("popup_timeout", 20))
        next_timeout = float(param.get("next_timeout", 6))

        # 今日免费次数已用完时，直接结束这一轮，不傻等动画和弹窗超时
        screen = grab(context)
        for name in param.get("stop_templates", []):
            if self.find(screen, name)[0]:
                self.say("info", f"{name} 命中，今日免费次数已用完")
                return True

        time.sleep(1.2)
        skipped = 0
        misses = 0
        deadline = time.time() + skip_timeout
        while skipped < rounds and time.time() < deadline:
            screen = grab(context)
            hit = None
            for name in skips:
                score, pos = self.find(screen, name)
                if score:
                    hit = (name, pos)
                    break
            if hit:
                click(context, *hit[1])
                skipped += 1
                misses = 0
                self.say("tap", f"{hit[0]} 跳过动画")
                time.sleep(0.45)
            else:
                misses += 1
                if misses >= 5:
                    break
                time.sleep(0.8)

        # 结果页可能先弹「获得道具」，清掉再点「再次招募」
        misses = 0
        deadline = time.time() + popup_timeout
        while time.time() < deadline:
            screen = grab(context)
            hit = None
            for name in pops:
                score, pos = self.find(screen, name)
                if score:
                    hit = (name, pos)
                    break
            if hit:
                click(context, *hit[1])
                self.say("tap", f"{hit[0]} 清理结果页弹窗")
                misses = 0
                time.sleep(0.5)
            else:
                misses += 1
                if misses >= 3:
                    break
                time.sleep(0.8)

        for name in nexts:
            deadline = time.time() + next_timeout
            while time.time() < deadline:
                screen = grab(context)
                score, pos = self.find(screen, name)
                if score:
                    click(context, *pos)
                    self.say("tap", f"{name}  ({pos[0]:.0f},{pos[1]:.0f})  {score:.2f}")
                    time.sleep(0.8)
                    break
                time.sleep(0.3)

        self.say("info", f"本轮抽卡完成（跳过 {skipped} 次）")
        return True


# ---------------- 循环点击一组模板 ----------------
class RepeatTap(_Base):
    """按顺序点一串模板，重复 N 次；某一项可选缺失时跳过。

    参数：
      steps   [{"template": "练习对象", "optional": false}, {"template": "确定弹窗", "optional": true}]
      times   次数
      tail    [{"x":50,"y":45}] 之类的收尾直点
    """

    def run(self, context, argv) -> bool:
        param = self.setup(argv)
        steps = param.get("steps", [])
        times = int(param.get("times", 1))
        tail = param.get("tail", [])

        for i in range(times):
            self.say("info", f"循环 {i + 1}/{times}")
            for step in steps:
                deadline = time.time() + float(step.get("timeout", 10))
                name = step.get("template")
                optional = bool(step.get("optional", False))
                got = False
                while time.time() < deadline:
                    screen = grab(context)
                    score, pos = self.find(screen, name)
                    if score:
                        self.say("tap", f"{name}  ({pos[0]:.0f},{pos[1]:.0f})  {score:.2f}")
                        click(context, *pos)
                        got = True
                        break
                    time.sleep(0.25)
                if not got and not optional:
                    self.say("error", f"等待超时，找不到模板: {name}")
                    return False
                if not got:
                    self.say("warn", f"未找到可选项: {name}")
                time.sleep(max(self.interval, 0.2))

            for pt in tail:
                time.sleep(float(pt.get("delay", 0.4)))
                if "template" in pt:
                    deadline = time.time() + float(pt.get("timeout", 2))
                    while time.time() < deadline:
                        screen = grab(context)
                        score, pos = self.find(screen, pt["template"])
                        if score:
                            click(context, *pos)
                            break
                        time.sleep(0.25)
                else:
                    click(context, pt.get("x", 50), pt.get("y", 45))
        return True
