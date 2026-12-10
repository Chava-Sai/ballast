"""Judge calibration: how far can the free local evaluator be trusted?

LLM-judge-based SLOs can give false precision if the judge itself is miscalibrated. We track
agreement between the tier-1 local verdict and the tier-2 LLM judge on the same answers
(Cohen's kappa, accuracy, and the confusion matrix). High agreement justifies running the
free evaluator on 100% of traffic and the judge on a sample only.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Agreement:
    n: int
    accuracy: float
    kappa: float | None
    both_pass: int
    both_fail: int
    local_pass_judge_fail: int
    local_fail_judge_pass: int


def cohens_kappa(pairs: list[tuple[bool, bool]]) -> Agreement:
    n = len(pairs)
    tp = sum(1 for a, b in pairs if a and b)
    tn = sum(1 for a, b in pairs if not a and not b)
    fp = sum(1 for a, b in pairs if a and not b)
    fn = sum(1 for a, b in pairs if not a and b)
    if n == 0:
        return Agreement(0, 0.0, None, 0, 0, 0, 0)
    po = (tp + tn) / n
    p_yes = ((tp + fp) / n) * ((tp + fn) / n)
    p_no = ((tn + fn) / n) * ((tn + fp) / n)
    pe = p_yes + p_no
    kappa = None if pe >= 1.0 else (po - pe) / (1 - pe)
    return Agreement(n, round(po, 4), None if kappa is None else round(kappa, 4), tp, tn, fp, fn)
