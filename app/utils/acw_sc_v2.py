from __future__ import annotations

import re

_ARG1_RE = re.compile(r"arg1\s*=\s*'([0-9A-Fa-f]{40})'")

# 常见的 acw_sc__v2 固定乱序表（长度 40）
_SBOX = [
    0x0F,
    0x23,
    0x1D,
    0x18,
    0x21,
    0x10,
    0x01,
    0x26,
    0x0A,
    0x09,
    0x13,
    0x1F,
    0x28,
    0x1B,
    0x16,
    0x17,
    0x19,
    0x0D,
    0x06,
    0x0B,
    0x27,
    0x12,
    0x14,
    0x08,
    0x0E,
    0x15,
    0x20,
    0x1A,
    0x02,
    0x1E,
    0x07,
    0x04,
    0x11,
    0x05,
    0x03,
    0x1C,
    0x22,
    0x25,
    0x0C,
    0x24,
]

# 常见的固定异或 key（长度 40 hex）
_XOR_KEY = "3000176000856006061501533003690027800375"


def extract_arg1(html: str) -> str | None:
    m = _ARG1_RE.search(html)
    return m.group(1) if m else None


def _unsbox(arg1: str) -> str:
    # 参考常见逆向代码：按 _SBOX 指定的位置重排
    return "".join(arg1[i - 1] for i in _SBOX)


def _hexxor(s1: str, s2: str) -> str:
    out = []
    for i in range(0, len(s1), 2):
        b1 = int(s1[i : i + 2], 16)
        b2 = int(s2[i : i + 2], 16)
        out.append(f"{b1 ^ b2:02x}")
    return "".join(out)


def calc_acw_sc__v2_from_arg1(arg1: str) -> str:
    arg1 = arg1.strip()
    return _hexxor(_unsbox(arg1), _XOR_KEY)
