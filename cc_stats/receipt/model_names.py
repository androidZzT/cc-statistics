"""把记录里的模型名整理成能印在图上的样子。

模型名是外部输入，可能是本地路径、接口地址，也可能带着邮箱和公司名。小票会被转发，
所以按「像不像网址、邮箱、主目录」的形状来挡，不靠一份域名后缀名单。
"""

from __future__ import annotations

import re

UNNAMED = "未记名模型"

_MAX_LENGTH = 80
_MAX_INPUT = 300
_SCHEME_AND_HOST = re.compile(r"^[^/\\]*://[^/\\]*")
_HOME_FOLDER = re.compile(r"(?:^|[/\\])(?:users|home)[/\\][^/\\]+$", re.I)
_IP_ADDRESS = re.compile(r"\d+(?:\.\d+){3}")
_MODEL_FILES = frozenset(("bin", "ggml", "gguf", "llamafile", "mlx", "onnx", "pt", "pth", "safetensors"))
_CLOUD_VERSIONS = frozenset(("default", "latest"))  # Vertex 写法：模型名@版本


def display_model(name: str) -> str:
    path = _SCHEME_AND_HOST.sub("", name.strip()).rstrip("/\\")
    if _HOME_FOLDER.search(path):
        return UNNAMED
    last = re.split(r"[/\\]", path)[-1][:_MAX_INPUT]
    clean = "".join(ch for ch in last if ch.isprintable())
    return ":".join(_safe_parts(clean.split(":")))[:_MAX_LENGTH].strip() or UNNAMED


def merge_by_name(tokens: dict[str, int]) -> list[tuple[str, int]]:
    """同一个模型的不同写法印出来一样，合成一行；从多到少排。"""
    merged: dict[str, int] = {}
    for model, count in tokens.items():
        name = display_model(model)
        merged[name] = merged.get(name, 0) + count
    return sorted(((name, count) for name, count in merged.items() if count), key=lambda item: item[1], reverse=True)


def _safe_parts(parts: list[str]) -> list[str]:
    lowered = [part.strip().lower() for part in parts]
    if "ft" in lowered:  # OpenAI 微调是 ft:底模:组织:后缀:编号，只留底模
        start = lowered.index("ft")
        parts = ["ft", *parts[start + 1:start + 2]]
    kept: list[str] = []
    after_address = False
    for part in parts:
        is_port = after_address and part.isdigit()
        after_address = _is_address(part.strip().lower())
        if not is_port and not after_address:
            kept.append(part)
    return kept


def _is_address(text: str) -> bool:
    """邮箱、IP、localhost 和「点分域名」形状的都算。"""
    _, at, after = text.rpartition("@")
    if at:
        return not (after.isdigit() or after in _CLOUD_VERSIONS)
    if text == "localhost" or _IP_ADDRESS.fullmatch(text):
        return True
    labels = text.strip(".").split(".")
    ending = labels[-1]
    looks_like_domain = len(ending) >= 2 and (ending.isalpha() or ending.startswith("xn--"))
    return len(labels) > 1 and looks_like_domain and ending not in _MODEL_FILES
