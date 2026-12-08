import json
import math
from decimal import Decimal, ROUND_HALF_UP

from arena.services.judge_scoring import MULTI_DIMENSIONS, ranking_key, weighted_score


class JudgeFormatError(ValueError):
    pass


def extract_json(text: str) -> dict:
    decoder = json.JSONDecoder()
    # Tolerate fences and commentary, without evaluating Python or executing content.
    for index, char in enumerate(text):
        if char == "{":
            try:
                data, _ = decoder.raw_decode(text[index:])
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                continue
    raise JudgeFormatError("未找到有效的 JSON 对象")


def score(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 10:
        raise JudgeFormatError("评分必须在 0–10 之间")
    return round(float(value), 1)


def validate_judge(data: dict, candidates: dict[str, str]) -> dict:
    if not candidates:
        raise JudgeFormatError("缺少候选译文")
    cards = data.get("candidates")
    if not isinstance(cards, dict):
        raise JudgeFormatError("缺少多维评分")
    if set(cards) != set(candidates):
        raise JudgeFormatError("候选评分与提供的译文不一致")
    clean = {}
    for key in candidates:
        card = cards.get(key)
        if not isinstance(card, dict):
            raise JudgeFormatError("候选评分不完整")
        if any(dim not in card for dim in MULTI_DIMENSIONS):
            raise JudgeFormatError("候选维度评分不完整")
        item = {dim: None if dim == "terminology" and card[dim] is None else score(card[dim])
                for dim in MULTI_DIMENSIONS}
        clean[key] = item
    if len({card["terminology"] is None for card in clean.values()}) != 1:
        raise JudgeFormatError("术语维度的适用性必须对全部候选一致")
    winner = max(clean, key=lambda key: ranking_key(clean[key]))
    return {"winner": winner, "candidates": clean,
            "scores": {key: float(weighted_score(card)) for key, card in clean.items()}}


def _probability(value, label: str = "概率") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise JudgeFormatError(f"{label}必须是有效数字")
    if not -1e-6 <= value <= 1.0 + 1e-6:
        raise JudgeFormatError(f"{label}必须在 0–1 之间")
    return min(1.0, max(0.0, float(value)))


def validate_systemone_verdict(model: str, per_candidate_answers: dict[str, dict], candidates: dict[str, str], *,
                               scale_max: int = 5,
                               per_candidate_diagnostics: dict[str, dict] | None = None) -> dict:
    if not candidates:
        raise JudgeFormatError("缺少候选译文")
    if not isinstance(per_candidate_answers, dict) or set(per_candidate_answers) != set(candidates):
        raise JudgeFormatError("SystemOne 候选评估结果不完整")
    if scale_max <= 0:
        raise JudgeFormatError("无效的评分刻度上限")

    for key in candidates:
        if not isinstance(per_candidate_answers.get(key), dict):
            raise JudgeFormatError(f"候选 {key} 未返回有效评估结果")

    clean = {}
    dimension_details = {}
    term_probs = []
    for key in candidates:
        term_ans = per_candidate_answers[key].get("terminology_applicable")
        if not isinstance(term_ans, dict) or term_ans.get("type") != "noul" or "noul" not in term_ans:
            raise JudgeFormatError(f"缺少候选 {key} 的术语适用性判断")
        term_probs.append(_probability(term_ans["noul"], f"候选 {key} 术语适用性概率"))
    avg_term_prob = sum(term_probs) / len(term_probs)
    terminology_applicable = avg_term_prob >= 0.5

    for key in candidates:
        answers = per_candidate_answers[key]
        clean[key] = {}
        dimension_details[key] = {}
        for dim in MULTI_DIMENSIONS:
            ans = answers.get(dim)
            if not isinstance(ans, dict) or ans.get("type") != "score" or "score" not in ans:
                raise JudgeFormatError(f"缺少候选 {key} 的 {dim} 评分")
            raw_val = ans["score"]
            if (isinstance(raw_val, bool) or not isinstance(raw_val, (int, float))
                    or not math.isfinite(raw_val) or not -0.05 <= raw_val <= scale_max + 0.05):
                raise JudgeFormatError(f"候选 {key} 的 {dim} 评分超出范围")
            clamped = min(float(scale_max), max(0.0, float(raw_val)))
            mapped_dec = ((Decimal(str(clamped)) * Decimal("10")) / Decimal(str(scale_max))).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            mapped = score(float(mapped_dec))
            clean[key][dim] = None if (dim == "terminology" and not terminology_applicable) else mapped

            conf = None
            if ans.get("confidence") is not None:
                conf = round(_probability(ans["confidence"], f"{key}.{dim} 置信度"), 4)
            probs = {}
            if isinstance(ans.get("probabilities"), dict):
                probs = {str(lvl): round(_probability(p, f"{key}.{dim} 分布"), 4)
                         for lvl, p in ans["probabilities"].items()}
            dimension_details[key][dim] = {
                "score": mapped,
                "raw_score": round(clamped, 4),
                "confidence": conf,
                "probabilities": probs,
            }
    scores = {key: float(weighted_score(card)) for key, card in clean.items()}

    mistranslation = {}
    for key in candidates:
        mis_ans = per_candidate_answers[key].get("mistranslation")
        if not isinstance(mis_ans, dict) or mis_ans.get("type") != "noul" or "noul" not in mis_ans:
            raise JudgeFormatError(f"缺少候选 {key} 的严重翻译错误概率")
        mistranslation[key] = round(_probability(mis_ans["noul"], f"候选 {key} 严重翻译错误概率"), 4)

    winner = max(
        clean,
        key=lambda key: (
            ranking_key(clean[key]),
            -Decimal(str(mistranslation[key])),
        ),
    )

    clean_diag = {}
    if isinstance(per_candidate_diagnostics, dict):
        for key in candidates:
            diag_map = per_candidate_diagnostics.get(key)
            if not isinstance(diag_map, dict):
                continue
            for q_name, diag in diag_map.items():
                if isinstance(q_name, str) and isinstance(diag, dict):
                    mass = diag.get("label_mass")
                    if not isinstance(mass, bool) and isinstance(mass, (int, float)) and math.isfinite(mass):
                        clean_diag[f"{key}.{q_name}"] = {
                            "label_mass": round(float(mass), 4),
                            "argmax_is_label": bool(diag.get("argmax_is_label", True)),
                        }
    low_confidence = [q for q, d in clean_diag.items() if d["label_mass"] < 0.8]

    return {
        "model": model,
        "status": "completed",
        "error": "",
        "tasks": ["quality_score", "mistranslation"],
        "winner_basis": "quality_score",
        "winner": winner,
        "candidates": clean,
        "scores": scores,
        "mistranslation": mistranslation,
        "mistranslation_scope": "major",
        "terminology_applicable": terminology_applicable,
        "terminology_probability": round(avg_term_prob, 4),
        "dimension_details": dimension_details,
        "diagnostics": clean_diag,
        "low_confidence_questions": low_confidence,
    }

