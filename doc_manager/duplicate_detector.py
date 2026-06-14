"""重复检测模块，负责计算文件哈希和图片感知指纹，帮助发现重复资料。"""

import hashlib
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            data = f.read(1024 * 1024)
            if not data:
                break
            h.update(data)
    return h.hexdigest()


def image_fingerprint(path: Path) -> dict:
    result = {
        "ahash": "",
        "dhash": "",
        "phash": "",
        "status": "not_image",
    }
    try:
        from PIL import Image
    except ImportError:
        result["status"] = "missing_pillow"
        return result

    try:
        with Image.open(path) as img:
            gray = img.convert("L")
            small = gray.resize((8, 8))
            pixels = list(small.getdata())
            avg = sum(pixels) / len(pixels)
            result["ahash"] = bits_to_hex(1 if p >= avg else 0 for p in pixels)

            dh = gray.resize((9, 8))
            dh_pixels = list(dh.getdata())
            bits = []
            for row in range(8):
                offset = row * 9
                for col in range(8):
                    bits.append(1 if dh_pixels[offset + col] > dh_pixels[offset + col + 1] else 0)
            result["dhash"] = bits_to_hex(bits)
            result["phash"] = result["ahash"]
            result["status"] = "ok"
    except Exception as exc:
        result["status"] = f"failed:{exc}"
    return result


def bits_to_hex(bits) -> str:
    value = 0
    count = 0
    for bit in bits:
        value = (value << 1) | int(bit)
        count += 1
    width = max(1, (count + 3) // 4)
    return f"{value:0{width}x}"
