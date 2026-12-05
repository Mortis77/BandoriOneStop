"""BandoriOneStop 本地控制服务 + Web GUI。"""
from __future__ import annotations

import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from engine.device import ADBDevice, DEFAULT_ADB, DEFAULT_MANAGER, list_mumu_devices
from engine.presets import PRESETS, TEMPLATE_HINTS
from engine.runner import Runner
from engine.vision import crop_template, template_names

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
# 打包后配置写到用户目录，保证重启后设置保留；源码模式仍用项目内配置。
if FROZEN:
    USER_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "BandoriOneStop"
    USER_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH = USER_DIR / "config.json"
else:
    USER_DIR = ROOT
    CONFIG_PATH = ROOT / "config.json"
BUNDLED_TEMPLATES_DIR = ROOT / "templates"
WEB_DIR = ROOT / "web"
# exe 模式：模板复制到用户目录，保证用户框选采集的新模板重启后不丢。
if FROZEN:
    TEMPLATES_DIR = USER_DIR / "templates"
    if not TEMPLATES_DIR.exists():
        import shutil
        shutil.copytree(BUNDLED_TEMPLATES_DIR, TEMPLATES_DIR)
else:
    TEMPLATES_DIR = BUNDLED_TEMPLATES_DIR

DEFAULT_CONFIG = {
    "adb_path": DEFAULT_ADB,
    "manager_path": DEFAULT_MANAGER,
    "serial": "127.0.0.1:16480",
    "port": 8765,
    "threshold": 0.85,
    "step_interval_ms": 250,
    "templates_dir": str(TEMPLATES_DIR),
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    # 打包版的模板目录永远在 exe 内部，忽略外部配置里的旧绝对路径。
    if FROZEN:
        cfg["templates_dir"] = str(TEMPLATES_DIR)
    return cfg


def save_config(cfg):
    if FROZEN:
        cfg = dict(cfg)
        cfg["templates_dir"] = str(TEMPLATES_DIR)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


config = load_config()
device = ADBDevice(config["adb_path"], config.get("serial"))
runner = Runner(device, config)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    # ---------- 响应工具 ----------
    def _send(self, code, body: bytes, content_type="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _body(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _file(self, path: Path, content_type):
        if not path.exists():
            self._json({"error": "not found"}, 404)
            return
        self._send(200, path.read_bytes(), content_type)

    # ---------- GET ----------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path == "/":
                self._file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            elif path == "/app.js":
                self._file(WEB_DIR / "app.js", "application/javascript; charset=utf-8")
            elif path == "/style.css":
                self._file(WEB_DIR / "style.css", "text/css; charset=utf-8")
            elif path == "/api/health":
                self._json({"ok": True})
            elif path == "/api/devices":
                devs = list_mumu_devices(config.get("manager_path"))
                self._json({"devices": devs, "serial": device.serial, "adb_path": device.adb_path})
            elif path == "/api/status":
                st = runner.status()
                tpls = template_names(TEMPLATES_DIR)
                missing = {}
                for key, preset in PRESETS.items():
                    miss = [t for t in preset["templates"] if t not in tpls]
                    if miss:
                        missing[key] = miss
                st.update(
                    {
                        "connected": device.state() is not None,
                        "serial": device.serial,
                        "templates": tpls,
                        "missing": missing,
                        "config": {
                            "threshold": config["threshold"],
                            "step_interval_ms": config["step_interval_ms"],
                        },
                    }
                )
                self._json(st)
            elif path == "/api/screenshot":
                self._send(200, device.screenshot(), "image/png")
            elif path == "/api/templates":
                self._json({"templates": template_names(TEMPLATES_DIR)})
            elif path == "/api/templates/file":
                name = query.get("name", [""])[0]
                safe = Path(name).name
                self._file(TEMPLATES_DIR / f"{safe}.png", "image/png")
            elif path == "/api/presets":
                self._json({"presets": PRESETS, "hints": TEMPLATE_HINTS})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:
            self._json({"error": repr(exc)}, 500)

    # ---------- POST ----------
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._body()
        try:
            if path == "/api/connect":
                serial = body.get("serial") or device.serial
                out = device.connect(serial)
                config["serial"] = serial
                save_config(config)
                self._json({"ok": True, "output": out, "serial": serial})
            elif path == "/api/tap":
                x, y = float(body["x"]), float(body["y"])
                if not body.get("dry_run"):
                    device.tap(x, y)
                    runner.log("tap", f"手动点击 ({x:.0f},{y:.0f})")
                else:
                    runner.log("info", f"手动点击 dry-run ({x:.0f},{y:.0f})")
                self._json({"ok": True})
            elif path == "/api/swipe":
                p = [float(body[k]) for k in ("x1", "y1", "x2", "y2")]
                if not body.get("dry_run"):
                    device.swipe(*p, float(body.get("duration", 300)))
                self._json({"ok": True})
            elif path == "/api/capture":
                name = Path(str(body.get("name", ""))).name
                if not name:
                    raise ValueError("模板名不能为空")
                shot = device.screenshot()
                out = TEMPLATES_DIR / f"{name}.png"
                crop_template(shot, body, out)
                runner.log("info", f"采集模板 {name}")
                self._json({"ok": True, "name": name})
            elif path == "/api/templates/delete":
                name = Path(str(body.get("name", ""))).name
                target = TEMPLATES_DIR / f"{name}.png"
                if target.exists():
                    target.unlink()
                self._json({"ok": True})
            elif path == "/api/config":
                for key in ("threshold", "step_interval_ms"):
                    if key in body:
                        config[key] = float(body[key])
                runner.threshold = float(config["threshold"])
                runner.interval = float(config["step_interval_ms"]) / 1000.0
                save_config(config)
                self._json({"ok": True, "config": config})
            elif path == "/api/run":
                ok, msg = runner.start(body.get("tasks", []), body.get("options", {}), bool(body.get("dry_run", True)))
                self._json({"ok": ok, "message": msg})
            elif path == "/api/stop":
                runner.stop()
                self._json({"ok": True})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:
            self._json({"error": repr(exc)}, 500)


def main():
    port = int(config.get("port", 8765))
    url = f"http://127.0.0.1:{port}"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        # 已有实例在跑，直接打开控制台，不重复启动。
        webbrowser.open(url)
        return
    print(f"BandoriOneStop 已启动: {url}")
    print(f"ADB: {device.adb_path}  设备: {device.serial}")
    # exe 双击运行时自动打开浏览器控制台。
    if FROZEN:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
