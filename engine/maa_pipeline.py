"""把 6 个任务翻译成 MaaFramework pipeline。

设计原则：
  - 能写成"识别某个模板 → 点击"的步骤，一律是 JSON 节点，由框架执行、可可视化调试
  - 只有带状态判断的（返回主页、滚屏找入口、等演出结束、清弹窗）才走自定义动作
  - 次数参数在生成期展开成多条链路，避免依赖运行时计数
"""
from __future__ import annotations

from pathlib import Path

# 节点里的 timeout / delay 单位都是毫秒
STEP_INTERVAL_MS = 150
SETTLE_MS = 520  # 点击后等画面切换；Maa 的 next 候选只识别一次，太快会漏


class Chain:
    """把一个任务写成顺序步骤，自动串 next。

    可选步骤（optional）会被"跳过"：前一个节点的 next 里同时放它和它之后那个，
    框架按顺序尝试，识别失败就自然落到后面的节点——这就是 Maa 的可选语义。
    """

    def __init__(self, prefix: str, cfg: dict):
        self.prefix = prefix
        self.cfg = cfg
        self.seq: list[dict] = []

    # ---- 步骤定义 ----
    def tap(self, key, template, timeout=12, optional=False, pre=0, post=0, threshold=None):
        self.seq.append(dict(key=key, kind="tap", template=template,
                             timeout=int(timeout * 1000), optional=optional,
                             pre=pre, post=post, threshold=threshold))
        return self

    def hold(self, key, template, timeout=10, optional=False, pre=0, post=0):
        """只确认画面出现，不点击。"""
        self.seq.append(dict(key=key, kind="hold", template=template,
                             timeout=int(timeout * 1000), optional=optional,
                             pre=pre, post=post))
        return self

    def custom(self, key, action, param=None, timeout=60000, next_hint=None):
        self.seq.append(dict(key=key, kind="custom", action=action,
                             param=param or {}, timeout=timeout, optional=False))
        return self

    def tap_until(self, key, template, until, timeout=20, threshold=None, until_absent=None):
        """点某个按钮，直到目标页面出现；比裸 tap 更能扛切页时的吞点击。"""
        param = {"template": template, "until": until, "timeout": timeout}
        if threshold is not None:
            param["threshold"] = threshold
        if until_absent:
            param["until_absent"] = until_absent
        self.seq.append(dict(key=key, kind="custom", action="tap_until",
                             param=param, timeout=int((timeout + 5) * 1000),
                             optional=False))
        return self

    def point(self, key, x, y, post=0):
        self.seq.append(dict(key=key, kind="point", x=x, y=y, optional=False, post=post))
        return self

    def sleep(self, key, ms):
        self.seq.append(dict(key=key, kind="sleep", ms=ms, optional=False))
        return self

    # ---- 生成 ----
    def name(self, key):
        return f"{self.prefix}_{key}"

    def build(self) -> dict:
        cfg = self.cfg
        th = float(cfg.get("threshold", 0.85))
        tdir = str(cfg.get("templates_dir", "templates"))
        nodes: dict[str, dict] = {}

        for i, st in enumerate(self.seq):
            key = self.name(st["key"])
            # next：先放紧随其后的可选步骤，再放第一个必做步骤
            nxt = []
            for j in range(i + 1, len(self.seq)):
                nxt.append(self.name(self.seq[j]["key"]))
                if not self.seq[j].get("optional"):
                    break

            kind = st["kind"]
            # 可选步骤走自定义动作：Maa 的 next 候选只识别一次，等不到页面加载完
            if kind in ("tap", "hold") and st.get("optional"):
                param = {
                    "templates": [st["template"]],
                    "timeout": st["timeout"] / 1000.0,
                    "templates_dir": tdir,
                    "threshold": th,
                }
                # hold 只确认画面，不点击。用 tap 会把「自动演出已开」再点一次关掉自动。
                action_name = "optional_tap" if kind == "tap" else "optional_find"
                nodes[key] = {
                    "recognition": "DirectHit",
                    "roi": [0, 0, 1, 1],
                    "action": "Custom",
                    "custom_action": action_name,
                    "custom_action_param": param,
                    "timeout": st["timeout"] + 8000,
                    "post_delay": SETTLE_MS,
                    "next": nxt,
                }
                continue

            if kind == "tap":
                node_th = float(st.get("threshold") or th)
                node = {
                    "recognition": "TemplateMatch",
                    "template": [f"{st['template']}.png"],
                    "threshold": [node_th],
                    "action": "Click",
                    "target": True,
                    "timeout": st["timeout"],
                    "rate_limit": STEP_INTERVAL_MS,
                    "next": nxt,
                }
            elif kind == "hold":
                node = {
                    "recognition": "TemplateMatch",
                    "template": [f"{st['template']}.png"],
                    "threshold": [th],
                    "action": "DoNothing",
                    "timeout": st["timeout"],
                    "rate_limit": STEP_INTERVAL_MS,
                    "next": nxt,
                }
            elif kind == "custom":
                param = dict(st["param"])
                param.setdefault("templates_dir", tdir)
                param.setdefault("threshold", th)
                node = {
                    "recognition": "DirectHit",
                    "roi": [0, 0, 1, 1],
                    "action": "Custom",
                    "custom_action": st["action"],
                    "custom_action_param": param,
                    "timeout": st["timeout"],
                    "next": nxt,
                }
            elif kind == "point":
                node = {
                    "recognition": "DirectHit",
                    "roi": [int(st["x"]), int(st["y"]), 1, 1],
                    "action": "Click",
                    "target": True,
                    "timeout": 3000,
                    "next": nxt,
                }
            elif kind == "sleep":
                node = {
                    "recognition": "DirectHit",
                    "roi": [0, 0, 1, 1],
                    "action": "DoNothing",
                    "pre_delay": int(st["ms"]),
                    "timeout": 3000,
                    "next": nxt,
                }
            else:
                raise ValueError(f"未知步骤类型: {kind}")

            if st.get("pre"):
                node["pre_delay"] = int(st["pre"])
            settle = int(st.get("post") or 0)
            if kind in ("tap", "point", "custom"):
                settle = max(settle, SETTLE_MS)
            if settle:
                node["post_delay"] = settle
            nodes[key] = node

        return nodes


# ---------------- 各任务 ----------------
def _home(chain: Chain, max_rounds=60):
    chain.custom("home", "goto_home",
                 {"max": max_rounds, "anchors": ["演出"],
                  "anchor_threshold": 0.80, "close_threshold": 0.90},
                 timeout=180000)
    return chain


def _play_round(chain: Chain, idx: int):
    """一轮打歌：进演出 → 关教学弹窗 → 关自动演出 → 开演 → 等结束 → 清结算 → 回主页。"""
    k = f"r{idx}"
    chain.tap_until(f"{k}_entry", "演出", ["自由演出"], timeout=16)
    # 新账号/久未登录会弹「想精进演出技巧的话」教学框，遮住自由演出入口
    chain.custom(f"{k}_tutorial", "close_popups",
                 {"templates": ["关闭", "确定弹窗OK", "确定弹窗2"], "rounds": 4},
                 timeout=30000)
    chain.tap_until(f"{k}_free", "自由演出", ["选曲确定"], timeout=45)
    # 选曲页默认可能停在「3D演出」分类，那类曲目没有自动演出开关，会卡在观看模式。
    # 点左侧「所有」切回普通曲目。
    chain.point(f"{k}_all", 100, 140, post=1200)
    # 选曲页也可能弹教学框（排练功能引导）
    chain.custom(f"{k}_tutorial2", "close_popups",
                 {"templates": ["关闭", "确定弹窗OK", "确定弹窗2"], "rounds": 4},
                 timeout=30000)
    # 选曲页首次加载要 20s 以上（曲库和封面），耐心点重试
    chain.tap_until(f"{k}_pick", "选曲确定", ["演出开始", "自动演出开关"], timeout=40)
    chain.tap(f"{k}_auto", "自动演出开关", timeout=8, optional=True)
    chain.hold(f"{k}_ready", "自动演出已开", timeout=15, optional=True)
    # 开始后就进入 3D 演出，画面变暗且暂停按钮不一定常驻，这里不能等锚点
    # 这里最容易吞点击：点完没进演出会白等 600s。改成反复点直到「演出开始」
    # 按钮从画面上消失，才算真的开演。
    chain.tap_until(f"{k}_start", "演出开始", [], timeout=25,
                    until_absent=["演出开始"])
    chain.custom(f"{k}_wait", "wait_live_end",
                 {"until": ["演出结算", "下一步"], "timeout": 600,
                  "warmup": 25, "interval": 5.0}, timeout=660000)
    # 结算链：演出报酬 → 下一步 → 新曲解锁/演出报告弹窗（确定弹窗2/确定弹窗）→ 再下一步 → 主页
    chain.custom(f"{k}_clear", "close_popups",
                 {"templates": ["确定弹窗2", "确定弹窗OK", "确定弹窗", "下一步", "下一步2", "结算确定"],
                  "rounds": 12, "wait_limit": 45}, timeout=120000)
    chain.custom(f"{k}_after", "close_popups",
                 {"templates": ["剧情菜单", "跳过", "跳过确认"], "rounds": 4, "wait_limit": 25}, timeout=45000)
    chain.custom(f"{k}_home", "goto_home",
                 {"max": 30, "anchors": ["演出"],
                  "anchor_threshold": 0.80, "close_threshold": 0.90},
                 timeout=120000)
    return chain


def build(task_id: str, options: dict, cfg: dict) -> tuple[str, dict]:
    """返回 (入口节点名, 完整 pipeline)。"""
    th = float(cfg.get("threshold", 0.85))
    tdir = str(cfg.get("templates_dir", "templates"))

    if task_id == "gift_only":
        c = Chain("gift", cfg)
        _home(c)
        c.tap("box", "礼物箱", timeout=12)
        c.tap("claim", "一键领取", timeout=8, optional=True)
        c.custom("done", "close_popups", {"templates": ["确定弹窗", "确定弹窗OK"], "rounds": 3})
        return c.name("home"), c.build()

    if task_id == "daily_reward":
        c = Chain("reward", cfg)
        _home(c)
        c.tap("box", "礼物箱", timeout=12)
        c.tap("claim", "一键领取", timeout=8, optional=True)
        c.custom("pop1", "close_popups", {"templates": ["确定弹窗", "确定弹窗OK"], "rounds": 6})
        c.point("back", 50, 45, post=700)
        # 活动期间主页可能是「商店街」场景，没有任务入口；找不到就跳过，不算失败
        c.tap("task", "任务", timeout=12, optional=True)
        # 「全部领取」有奖励时是彩色、领完变灰，模板匹配不可靠，直接按固定坐标点
        c.point("claim2", 1462, 204, post=700)
        c.custom("pop2", "close_popups", {"templates": ["确定弹窗", "确定弹窗OK"], "rounds": 6})
        return c.name("home"), c.build()

    if task_id == "free_gacha":
        c = Chain("gacha", cfg)
        _home(c)
        # 活动期招募页默认落在限定池，不再显示「交换所」，改用左下角常驻的
        # 「招募详情」按钮判定已进入招募页。
        c.tap_until("entry", "招募", ["交换所", "招募详情"], timeout=16, threshold=0.72)
        # 进招募页默认选中付费池，会弹「付费星石不足」；点按钮无效，按返回键关
        c.custom("dismiss", "press_back",
                 {"templates": ["付费星石不足弹窗"], "max": 4}, timeout=30000)
        c.custom("scroll", "scroll_find",
                 {"template": "免费招募入口", "max": 12,
                  "swipe": [110, 720, 110, 250, 450]}, timeout=90000)
        c.tap_until("label", "免费招募入口", ["免费招募", "免费招募已用完"], timeout=12)
        c.custom("gate", "wait_for",
                 {"templates": ["免费招募", "免费招募已用完"], "timeout": 15}, timeout=20000)
        # 今日次数用完时按钮消失，这两步跳过，后面的轮次会直接识别「剩余0回」退出
        c.tap("pull", "免费招募", timeout=10, optional=True, post=500)
        c.tap("confirm", "招募确认", timeout=10, optional=True, post=500)
        for i in range(1, 4):
            c.custom(f"round{i}", "gacha_round",
                     {"skip_templates": ["抽卡跳过动画", "抽卡SKIP右上角", "抽卡跳过"],
                      "popup_templates": ["确定弹窗OK", "确定弹窗2", "确定弹窗"],
                      "next_templates": ["再次招募", "招募确认"],
                      "stop_templates": ["免费招募已用完"],
                      "rounds": 16, "skip_timeout": 30, "popup_timeout": 20,
                      "next_timeout": 6, "threshold": 0.95}, timeout=120000)
        c.tap("close", "结果确定", timeout=5, optional=True)
        c.custom("done", "close_popups", {"templates": ["确定弹窗", "关闭"], "rounds": 3})
        return c.name("home"), c.build()

    if task_id == "upgrade":
        n = int(options.get("upgrade_count", 1) or 1)
        c = Chain("up", cfg)
        _home(c)
        c.tap("member", "成员", timeout=12)
        # 乐队页右上「培养」磁贴：模板点击 + 重试抵御 Unity 吞点击
        c.tap("practice", "培养", timeout=12)
        c.sleep("practice_wait", 3000)
        # 培养页默认停在「成员一览」，点左侧第二项「练习」
        c.point("tab", 160, 390, post=1200)
        for i in range(max(1, min(n, 10))):
            k = f"u{i}"
            # 练习页第一张角色卡位置固定，模板会因卡片排序变化而失配
            c.point(f"{k}_obj", 495, 355, post=1800)
            # 升级页「推荐」按钮位置固定（模板随按钮文字变化不可靠）
            c.point(f"{k}_mat", 1050, 795, post=1500)
            c.point(f"{k}_ok", 1335, 795, post=1000)
            c.tap(f"{k}_train", "特训确认按钮", timeout=10, post=1000)
            c.custom(f"{k}_pop", "close_popups",
                     {"templates": ["确定弹窗", "确定弹窗OK"], "rounds": 4}, timeout=30000)
            c.point(f"{k}_back", 50, 45, post=600)
        return c.name("home"), c.build()

    if task_id == "story":
        kind = str(options.get("story_type", "主线剧情"))
        c = Chain("story", cfg)
        _home(c)
        # 底部「故事」图标位置固定；模板会跟演出图标混淆，直接按坐标进
        c.point("entry", 1220, 830, post=900)
        c.tap("type", kind, timeout=12)
        c.tap("pink", "粉色确定", timeout=8, optional=True)
        c.tap("read", "阅读", timeout=12)
        c.tap("novoice", "无语音", timeout=8, optional=True)
        c.sleep("settle", 2500)
        c.tap("menu", "剧情菜单", timeout=10)
        c.tap("skip", "跳过", timeout=10)
        c.tap("skipok", "跳过确认", timeout=10)
        c.sleep("tail", 800)
        return c.name("home"), c.build()

    if task_id in ("auto_play", "daily_stamina"):
        n = int(options.get("play_count" if task_id == "auto_play" else "stamina_max", 1) or 1)
        n = max(1, min(n, 8))
        c = Chain(task_id, cfg)
        _home(c)
        for i in range(n):
            _play_round(c, i)
        return c.name("home"), c.build()

    raise ValueError(f"未知任务: {task_id}")


def required_templates(task_id: str, options: dict, presets: dict) -> list[str]:
    preset = presets.get(task_id)
    if not preset:
        return []
    return list(preset.get("templates", []))
