"""本地加密保险箱模块，用密码派生密钥对敏感文件做加密和解密。"""

import base64
import io
import json
import os
import shutil
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from path_guard import ensure_allowed_path
from policy_engine import expand_policy_path, load_policy


VAULT_SUFFIX = ".vault"
PBKDF2_ITERATIONS = 390000


@dataclass
class VaultResult:
    source_path: str
    output_path: str
    status: str
    message: str


def derive_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


def encrypt_file(source: str | Path, password: str, output_dir: str | Path | None = None, delete_original: bool = False) -> VaultResult:
    policy = load_policy()
    source_path = ensure_allowed_path(source, policy, "加密源文件")
    if not source_path.exists() or not (source_path.is_file() or source_path.is_dir()):
        raise FileNotFoundError(f"加密源路径不存在：{source_path}")

    vault_root = Path(output_dir) if output_dir else expand_policy_path(policy.get("security", {}).get("vault_root") or source_path.parent)
    vault_root = ensure_allowed_path(vault_root, policy, "保险箱目录")
    vault_root.mkdir(parents=True, exist_ok=True)
    output_path = unique_vault_path(vault_root / f"{source_path.name}{VAULT_SUFFIX}")

    salt = os.urandom(16)
    fernet = Fernet(derive_key(password, salt))
    source_type = "directory" if source_path.is_dir() else "file"
    raw_data = pack_directory(source_path) if source_path.is_dir() else source_path.read_bytes()
    token = fernet.encrypt(raw_data)
    header = {
        "format": "ai-file-sorter-vault",
        "version": 1,
        "source_type": source_type,
        "encrypted_at": datetime.now().isoformat(timespec="seconds"),
        "original_name": source_path.name,
        "original_suffix": source_path.suffix,
        "salt": base64.b64encode(salt).decode("ascii"),
        "kdf": "PBKDF2HMAC-SHA256",
        "iterations": PBKDF2_ITERATIONS,
    }
    with output_path.open("wb") as f:
        f.write(json.dumps(header, ensure_ascii=False).encode("utf-8"))
        f.write(b"\n")
        f.write(token)

    if delete_original:
        if source_path.is_dir():
            shutil.rmtree(source_path)
        else:
            source_path.unlink()
    return VaultResult(str(source_path), str(output_path), "encrypted", "加密完成")


def decrypt_file(source: str | Path, password: str, output_dir: str | Path | None = None, overwrite: bool = False) -> VaultResult:
    policy = load_policy()
    source_path = ensure_allowed_path(source, policy, "解密源文件")
    if not source_path.exists() or not source_path.is_file():
        raise FileNotFoundError(f"解密源文件不存在：{source_path}")

    with source_path.open("rb") as f:
        header_line = f.readline()
        token = f.read()
    header = json.loads(header_line.decode("utf-8"))
    salt = base64.b64decode(header["salt"])

    try:
        data = Fernet(derive_key(password, salt)).decrypt(token)
    except InvalidToken as exc:
        raise ValueError("密码错误或保险箱文件已损坏") from exc

    target_dir = Path(output_dir or source_path.parent)
    target_dir = ensure_allowed_path(target_dir, policy, "解密输出目录")
    target_dir.mkdir(parents=True, exist_ok=True)
    original_name = header.get("original_name") or source_path.stem
    output_path = target_dir / original_name
    if output_path.exists() and not overwrite:
        output_path = unique_plain_path(output_path)

    if header.get("source_type") == "directory":
        if output_path.exists() and overwrite:
            remove_existing_output(output_path)
        unpack_directory(data, output_path)
    else:
        if output_path.exists() and overwrite:
            remove_existing_output(output_path)
        output_path.write_bytes(data)
        shutil.copystat(source_path, output_path, follow_symlinks=True)
    return VaultResult(str(source_path), str(output_path), "decrypted", "解密完成")


def pack_directory(source_path: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        entries = sorted(source_path.rglob("*"), key=lambda item: str(item.relative_to(source_path)).lower())
        for item in entries:
            arcname = item.relative_to(source_path).as_posix()
            if item.is_dir():
                archive.write(item, arcname + "/")
            else:
                archive.write(item, arcname)
    return buffer.getvalue()


def unpack_directory(data: bytes, output_path: Path) -> None:
    output_root = output_path.resolve(strict=False)
    output_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
        for member in archive.infolist():
            member_path = Path(member.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise ValueError(f"保险箱目录内容路径不安全：{member.filename}")
            target = (output_root / member.filename).resolve(strict=False)
            if not is_within(target, output_root):
                raise ValueError(f"保险箱目录内容越过输出目录：{member.filename}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def remove_existing_output(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def unique_vault_path(path: Path) -> Path:
    if not path.exists():
        return path
    index = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def unique_plain_path(path: Path) -> Path:
    if not path.exists():
        return path
    index = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
        index += 1
