"""路径安全检查模块，防止 API 或整理操作越过允许访问的根目录。"""

from pathlib import Path

from policy_engine import get_allowed_roots, load_policy


def resolve_path(path: str | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def ensure_allowed_path(path: str | Path, policy: dict | None = None, label: str = "路径") -> Path:
    resolved = resolve_path(path)
    allowed_roots = get_allowed_roots(policy or load_policy())
    if not allowed_roots:
        raise ValueError("没有配置 allowed_roots，拒绝访问文件系统")
    if any(is_within(resolved, root) for root in allowed_roots):
        return resolved
    joined = "；".join(str(root) for root in allowed_roots)
    raise ValueError(f"{label} 不在允许根目录内：{resolved}；允许根目录：{joined}")


def ensure_output_within_allowed(path: str | Path, policy: dict | None = None) -> Path:
    return ensure_allowed_path(path, policy, "输出路径")


def ensure_source_and_target_allowed(source: str | Path, target: str | Path, policy: dict | None = None) -> tuple[Path, Path]:
    policy = policy or load_policy()
    return (
        ensure_allowed_path(source, policy, "源路径"),
        ensure_allowed_path(target, policy, "目标路径"),
    )


def is_within(path: Path, root: Path) -> bool:
    path = path.resolve(strict=False)
    root = root.resolve(strict=False)
    return path == root or root in path.parents
