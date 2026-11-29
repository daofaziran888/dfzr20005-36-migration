"""克重协议 V2：把文本灌装规格统一解析为以克（g）计的标准克重。

迁移期允许同一实际克重的多种等量写法（如 ``0.5 千克`` 与 ``500 克``、
``500g±2g``），因此协议只做两件事：

1. 能明确识别数字和单位的，换算成整数克并生成标准克重键，等量写法归并到同一键；
2. 只有数字、无法判定单位的（如裸写 ``500``），一律标记为待核并保留原文，
   绝不猜测单位，避免把 500 克误判成 500 千克之类的事故。

本模块是无副作用的纯函数模块，回填中断、配置回滚后重跑结果保持一致（幂等）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 单位 -> 换算到克的倍数。协议 V2 只接受可明确判读的重量单位。
UNIT_FACTORS: dict[str, int] = {
    "kg": 1000,
    "千克": 1000,
    "公斤": 1000,
    "g": 1,
    "克": 1,
    "克重": 1,
}

# 允许 500g、500 g、500克、0.5 千克 等写法；数字支持小数。
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")
# 容差/偏差片段，如 ±2g、+/-2g、±2 克，解析主克重时需要剔除。
_TOLERANCE_RE = re.compile(r"[±\+\-]+\s*\d+(?:\.\d+)?\s*(?:kg|千克|公斤|g|克)?", re.IGNORECASE)


@dataclass(frozen=True)
class WeightParse:
    """单条规格文本的解析结果。

    - ``ok``：是否明确判读出单位并完成克重换算；
    - ``grams``：标准克重（整数克），待核时为 ``None``；
    - ``canonical``：标准克重写法（如 ``500克``），待核时为 ``None``；
    - ``weight_key``：等量归并键（``g500``），待核时为 ``None``；
    - ``tolerance_g``：原文附带的容差克重（如 ``500g±2g`` 中的 2），无则 ``None``；
    - ``status``：``已迁移`` 或 ``待核``；
    - ``reason``：待核原因，便于人工复核。
    """

    ok: bool
    grams: int | None
    canonical: str | None
    weight_key: str | None
    tolerance_g: int | None
    status: str
    reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "grams": self.grams,
            "canonical": self.canonical,
            "weight_key": self.weight_key,
            "tolerance_g": self.tolerance_g,
            "status": self.status,
            "reason": self.reason,
        }


def _extract_unit(text: str) -> tuple[str | None, int | None]:
    """在文本中查找第一个可识别单位，返回 (单位, 换算倍数)。"""
    lowered = text.lower()
    for unit, factor in UNIT_FACTORS.items():
        if unit in lowered or unit in text:
            return unit, factor
    return None, None


def _extract_tolerance(text: str) -> int | None:
    """提取容差片段并换算为克；无法判读时返回 None。"""
    match = _TOLERANCE_RE.search(text)
    if match is None:
        return None
    fragment = match.group(0)
    number = _NUMBER_RE.search(fragment)
    if number is None:
        return None
    value = float(number.group(1))
    _, factor = _extract_unit(fragment)
    # 容差片段未写单位时，按主规格单位处理由调用方决定；这里仅处理自带单位的情况。
    if factor is None:
        return None
    return int(round(value * factor))


def parse_weight(raw: object) -> WeightParse:
    """把任意规格文本解析为标准克重；无法判定单位时返回待核结果。"""
    text = str(raw or "").strip()
    if not text:
        return WeightParse(False, None, None, None, None, "待核", "规格文本为空，无法判读克重")

    tolerance = _extract_tolerance(text)
    _, factor = _extract_unit(text)
    number_match = _NUMBER_RE.search(text)

    if number_match is None:
        return WeightParse(False, None, None, None, tolerance, "待核",
                           f"未识别到数字克重，保留原文：{text}")

    value = float(number_match.group(1))

    if factor is None:
        # 只有数字没有单位：禁止猜测（500 可能是克也可能是千克），保留原文转人工。
        return WeightParse(False, None, None, None, tolerance, "待核",
                           f"无法判定计量单位，保留原文：{text}")

    grams = int(round(value * factor))
    if grams <= 0:
        return WeightParse(False, None, None, None, tolerance, "待核",
                           f"克重换算结果非正：{text}")

    return WeightParse(
        ok=True,
        grams=grams,
        canonical=f"{grams}克",
        weight_key=weight_key(grams),
        tolerance_g=tolerance,
        status="已迁移",
    )


def weight_key(grams: int) -> str:
    """生成等量归并键：0.5 千克与 500 克都归并到 ``g500``。"""
    return f"g{int(grams)}"


def same_actual_weight(grams_a: int | None, grams_b: int | None) -> bool:
    """判断两个标准克重是否为同一实际规格（待核克重不参与等量判断）。"""
    return grams_a is not None and grams_b is not None and grams_a == grams_b
