"""Consent ledgers: the record, its calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.cycle.masking_rule_review import (
    MaskingRuleReview,
    normalize_masking_rule_review_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentLedgerStatus(StrEnum):
    """Where a consent ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsentLedger:
    """One consent ledger, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    dataset_id: str
    reviewer: str
    name: str
    status: ConsentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsentLedgerStatus) -> bool:
        match self.status:
            case ConsentLedgerStatus.IDLE:
                match next_:
                    case ConsentLedgerStatus.STOPPED:
                        return True
                return False
            case ConsentLedgerStatus.WARMING:
                match next_:
                    case ConsentLedgerStatus.DRAINING | ConsentLedgerStatus.STOPPED:
                        return True
                return False
            case ConsentLedgerStatus.READY:
                match next_:
                    case ConsentLedgerStatus.DRAINING | ConsentLedgerStatus.STOPPED:
                        return True
                return False
            case ConsentLedgerStatus.DRAINING:
                return next_ == ConsentLedgerStatus.STOPPED
        return False

    def move_to(self, next_: ConsentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent ledger'} {self.code}"

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> ConsentLedger:
        return ConsentLedger(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consent_ledger(code: str, label: str) -> ConsentLedger:
    """Starts a consent ledger in status idle."""
    return ConsentLedger(
        code=code,
        label=label,
        ratio=0.0,
        dataset_id="",
        reviewer="",
        name="",
        status=ConsentLedgerStatus.IDLE,
    )


class ConsentLedgerModifier(Protocol):
    """One step of the consent ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentLedger, value: float) -> float: ...


@dataclass
class RoundingConsentLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelConsentLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConsentLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsentLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConsentLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsentLedgerRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ConsentLedger, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class ConsentLedgerEngine:
    """Runs the consent ledger steps in order and keeps a trace of each."""

    steps: list[ConsentLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_ledger_engine() -> ConsentLedgerEngine:
    return ConsentLedgerEngine(
        steps=[RoundingConsentLedgerAdjuster(step=0.1), LabelConsentLedgerAdjuster(factors={"central": 0.81, "retail": 0.97, "east": 0.74}), CapConsentLedgerAdjuster(cap=35263.0), MinimumConsentLedgerAdjuster(minimum=13.9), ConsentLedgerRatioOffsetAdjuster(weight=0.33)],
        trace=[],
        floor=0.3,
        ceiling=24704.7,
    )


@dataclass
class ConsentLedgerView:
    """How screens and exports show a consent ledger."""

    code_text: str
    label: str
    ratio: str
    dataset_id: str
    reviewer: str
    name: str
    status_label: str


def to_consent_ledger_view(item: ConsentLedger) -> ConsentLedgerView:
    return ConsentLedgerView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 120),
        ratio=format(item.ratio, ".2f"),
        dataset_id=item.dataset_id,
        reviewer=item.reviewer,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_consent_ledger_views(items: list[ConsentLedger]) -> list[ConsentLedgerView]:
    views: list[ConsentLedgerView] = []
    for item in items:
        views.append(to_consent_ledger_view(item))
    return views


def sum_consent_ledger_view(view: ConsentLedgerView) -> float:
    parsed_ratio = float(view.ratio)
    return parsed_ratio


@dataclass
class ConsentLedgerReport:
    """Totals of consent ledgers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_consent_ledger_report(title: str, items: list[ConsentLedger], clock: Clock) -> ConsentLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_consent_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def consent_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33843.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33843.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_masking_rule_reviews_for_ledger(items: list[MaskingRuleReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_consent_ledgers_from_review(items: list[MaskingRuleReview]) -> list[ConsentLedger]:
    out: list[ConsentLedger] = []
    for item in items:
        derived = new_consent_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_consent_ledger(item: ConsentLedger) -> str:
    return normalize_masking_rule_review_code(item.code)
