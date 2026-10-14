"""Consent drafts: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.snapshot.batched_retention_snapshot import (
    BatchedRetentionSnapshot,
    normalize_batched_retention_snapshot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentDraftStatus(StrEnum):
    """Where a consent draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsentDraft:
    """A consent draft as the consent team keeps it."""

    code: str
    label: str
    category: str
    visible: bool
    description: str
    score: float
    name: str
    status: ConsentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsentDraftStatus) -> bool:
        match self.status:
            case ConsentDraftStatus.NEW:
                return next_ == ConsentDraftStatus.QUEUED
            case ConsentDraftStatus.QUEUED:
                return next_ == ConsentDraftStatus.DONE or next_ == ConsentDraftStatus.FAILED
            case ConsentDraftStatus.RUNNING:
                match next_:
                    case ConsentDraftStatus.DONE | ConsentDraftStatus.FAILED:
                        return True
                return False
            case ConsentDraftStatus.DONE:
                match next_:
                    case ConsentDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consent draft'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ConsentDraft:
        return ConsentDraft(
            code=self.code,
            label=self.label,
            category=self.category,
            visible=self.visible,
            description=self.description,
            score=self.score,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consent_draft(code: str, label: str) -> ConsentDraft:
    """Starts a consent draft in status new."""
    return ConsentDraft(
        code=code,
        label=label,
        category="",
        visible=False,
        description="",
        score=0.0,
        name="",
        status=ConsentDraftStatus.NEW,
    )


class ConsentDraftRule(Protocol):
    """A rule a consent draft must pass. Check returns its problems, or none."""

    def check(self, item: ConsentDraft) -> list[str]: ...


@dataclass
class ConsentDraftRequiredCodeRule:
    message: str

    def check(self, item: ConsentDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentDraftDescriptionLengthRule:
    max_length: int

    def check(self, item: ConsentDraft) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentDraftCodeLengthRule:
    max_length: int

    def check(self, item: ConsentDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentDraftCodePrefixRule:
    prefix: str

    def check(self, item: ConsentDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentDraftRequiredLabelRule:
    message: str

    def check(self, item: ConsentDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentDraftValidator:
    """Runs every rule of a consent draft."""

    rules: list[ConsentDraftRule]

    def validate(self, item: ConsentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_draft_validator() -> ConsentDraftValidator:
    return ConsentDraftValidator(
        rules=[ConsentDraftRequiredCodeRule(message="consent draft needs an entry"), ConsentDraftDescriptionLengthRule(max_length=255), ConsentDraftCodeLengthRule(max_length=80), ConsentDraftCodePrefixRule(prefix="X"), ConsentDraftRequiredLabelRule(message="consent draft needs this field")],
    )


class ConsentDraftFactor(Protocol):
    """One step of the consent draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentDraft, value: float) -> float: ...


@dataclass
class CategoryConsentDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsentDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingConsentDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConsentDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentDraftEngine:
    """Runs the consent draft steps in order and keeps a trace of each."""

    steps: list[ConsentDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_draft_engine(flags: Registry) -> ConsentDraftEngine:
    return ConsentDraftEngine(
        steps=[CategoryConsentDraftAdjuster(factors={"north": 1.15}), CapConsentDraftAdjuster(cap=34383.0), RoundingConsentDraftAdjuster(step=5.0), FlaggedConsentDraftAdjuster(flags=flags, flag="consent-draft-legacy", percent=9.4), TieredConsentDraftAdjuster(bounds=[5570.0, 7123.0, 8433.0, 9928.0], rates=[1.02, 0.86, 1.12, 1.06])],
        trace=[],
        floor=2.0,
        ceiling=15030.0,
    )


@dataclass
class ConsentDraftReport:
    """Totals of consent drafts by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_consent_draft_report(title: str, items: list[ConsentDraft], clock: Clock) -> ConsentDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsentDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_consent_draft(score: float) -> str:
    """Names the band a consent draft score falls in."""
    if score < 19.7:
        return "medium"
    if score < 64.4:
        return "minimal"
    if score < 75.3:
        return "elevated"
    if score < 84.2:
        return "critical"
    return "watch"


def consent_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24000.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24000.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consent_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_retention_snapshots_for_draft(items: list[BatchedRetentionSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_consent_drafts_from_snapshot(items: list[BatchedRetentionSnapshot]) -> list[ConsentDraft]:
    out: list[ConsentDraft] = []
    for item in items:
        derived = new_consent_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_consent_draft(item: ConsentDraft) -> str:
    return normalize_batched_retention_snapshot_code(item.code)
