"""基于 OpenCV 的模板匹配。模板由用户在实时画面上框选生成。"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def decode_screen(png_bytes: bytes):
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    return img


def _load_image(path: Path):
    """用二进制读取解码，避开 OpenCV 在 Windows 下中文路径乱码。"""
    if not path.exists():
        return None
    data = path.read_bytes()
    return cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)


def find_template(png_bytes: bytes, template_path: Path, threshold: float = 0.85):
    """返回 {'x','y','score','w','h'}，坐标为模板中心；未匹配到返回 None。"""
    screen = decode_screen(png_bytes)
    template = _load_image(template_path)
    if screen is None or template is None:
        return None
    if template.shape[0] > screen.shape[0] or template.shape[1] > screen.shape[1]:
        return None
    result = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    if float(max_val) < threshold:
        return None
    h, w = template.shape[:2]
    return {
        "x": max_loc[0] + w / 2,
        "y": max_loc[1] + h / 2,
        "score": float(max_val),
        "w": w,
        "h": h,
    }


def crop_template(png_bytes: bytes, box: dict, out_path: Path):
    """从截图里裁出模板并保存。box: {x,y,w,h}，均为原生像素坐标。"""
    screen = decode_screen(png_bytes)
    if screen is None:
        raise RuntimeError("截图解码失败")
    x, y, w, h = int(box["x"]), int(box["y"]), int(box["w"]), int(box["h"])
    if w < 5 or h < 5:
        raise RuntimeError("框选区域太小")
    x = max(0, min(x, screen.shape[1] - 1))
    y = max(0, min(y, screen.shape[0] - 1))
    w = min(w, screen.shape[1] - x)
    h = min(h, screen.shape[0] - y)
    crop = screen[y : y + h, x : x + w]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)).save(str(out_path))
    except Exception as exc:
        raise RuntimeError(f"模板保存失败: {out_path} ({exc})") from exc
    return str(out_path)


def template_names(templates_dir: Path):
    if not templates_dir.exists():
        return []
    return sorted(p.stem for p in templates_dir.glob("*.png"))
