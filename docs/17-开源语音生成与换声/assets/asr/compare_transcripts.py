#!/usr/bin/env python3
"""Compare ASR hypotheses, explicitly retaining their non-ground-truth status."""

import json
import re
from pathlib import Path

import jiwer
from zhconv import convert

root = Path(__file__).resolve().parent
assets = root.parent
samples = {
    item["id"]: item for item in json.loads((root / "transcripts.json").read_text())["samples"]
}


def normalize(text, language):
    if language == "zh":
        return " ".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", convert(text, "zh-cn")))
    return " ".join(re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower().replace("’", "'")))


def compare(reference, hypothesis, language):
    reference_normalized, hypothesis_normalized = (
        normalize(reference, language),
        normalize(hypothesis, language),
    )
    result = jiwer.process_words(reference_normalized, hypothesis_normalized)
    return {
        "reference": reference,
        "hypothesis": hypothesis,
        "reference_normalized": reference_normalized,
        "hypothesis_normalized": hypothesis_normalized,
        "substitutions": result.substitutions,
        "deletions": result.deletions,
        "insertions": result.insertions,
        "asr_derived_token_error_ratio": result.wer,
        "warning": "ASR hypotheses are not verified transcripts; this ratio is not synthesis ground-truth WER/CER.",
    }


results = {}
for target in ("trump", "obama", "michelle"):
    name = "biden-to-" + target
    results[name] = compare(
        samples["biden-source"]["transcript"], samples[name]["transcript"], "en"
    )
for name, relative, language in [
    ("ming-zh-warm", "results/ming3/zh-warm.request.json", "zh"),
    ("breeze-design-en", "results/breeze2/breeze-design-en.request.json", "en"),
    ("breeze-design-zh", "results/breeze2/breeze-design-zh.request.json", "zh"),
]:
    text = json.loads((assets / relative).read_text())["text"]
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", text)
    results[name] = compare(text, samples[name]["transcript"], language)
(root / "comparisons.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
print(json.dumps(results, ensure_ascii=False, indent=2))
