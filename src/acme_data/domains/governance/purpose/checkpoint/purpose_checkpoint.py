"""Purpose checkpoints: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rule.access_request_plan import AccessRequestPlan
from acme_data.domains.governance.access_request.rule.access_request_summary import access_request_summary_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeCheckpointStatus(StrEnum):
    """Where a purpose checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PurposeCheckpoint:
    """The record of a purpose checkpoint and its current status."""

    code: str
    title: str
    row_count: int
    model_id: str
    rate: float
    category: str
    description: str
    status: PurposeCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PurposeCheckpointStatus) -> bool:
        match self.status:
            case PurposeCheckpointStatus.IDLE:
                match next_:
                    case PurposeCheckpointStatus.READY:
                        return True
                return False
            case PurposeCheckpointStatus.WARMING:
                return next_ == PurposeCheckpointStatus.READY
            case PurposeCheckpointStatus.READY:
                return next_ == PurposeCheckpointStatus.STOPPED
            case PurposeCheckpointStatus.DRAINING:
                match next_:
                    case PurposeCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.rate - float(self.row_count), 2)

    def copy(self) -> PurposeCheckpoint:
        return PurposeCheckpoint(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            model_id=self.model_id,
            rate=self.rate,
            category=self.category,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_purpose_checkpoint(code: str, title: str) -> PurposeCheckpoint:
    """Starts a purpose checkpoint in status idle."""
    return PurposeCheckpoint(
        code=code,
        title=title,
        row_count=0,
        model_id="",
        rate=0.0,
        category="",
        description="",
        status=PurposeCheckpointStatus.IDLE,
    )


class PurposeCheckpointRule(Protocol):
    """A rule a purpose checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PurposeCheckpoint) -> list[str]: ...


@dataclass
class PurposeCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PurposeCheckpoint) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: PurposeCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeCheckpointRequiredCategoryRule:
    message: str

    def check(self, item: PurposeCheckpoint) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: PurposeCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeCheckpointCategoryLengthRule:
    max_length: int

    def check(self, item: PurposeCheckpoint) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeCheckpointValidator:
    """Runs every rule of a purpose checkpoint."""

    rules: list[PurposeCheckpointRule]

    def validate(self, item: PurposeCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_checkpoint_validator() -> PurposeCheckpointValidator:
    return PurposeCheckpointValidator(
        rules=[PurposeCheckpointRowCountRangeRule(min=1000, max=3600), PurposeCheckpointCodePrefixRule(prefix="Q"), PurposeCheckpointRequiredCategoryRule(message="purpose checkpoint needs this field"), PurposeCheckpointCodeLengthRule(max_length=64), PurposeCheckpointCategoryLengthRule(max_length=255)],
    )


class PurposeCheckpointAdjuster(Protocol):
    """One step of the purpose checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeCheckpoint, value: float) -> float: ...


@dataclass
class CapPurposeCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryPurposeCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PurposeCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPurposeCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PurposeCheckpointEngine:
    """Runs the purpose checkpoint steps in order and keeps a trace of each."""

    steps: list[PurposeCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeCheckpoint) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PurposeCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_checkpoint_engine() -> PurposeCheckpointEngine:
    return PurposeCheckpointEngine(
        steps=[CapPurposeCheckpointAdjuster(cap=19827.0), CategoryPurposeCheckpointAdjuster(factors={"retail": 1.15, "online": 0.91}), MinimumPurposeCheckpointAdjuster(minimum=26.7)],
        trace=[],
        floor=2.8,
        ceiling=4513.7,
    )


@dataclass
class PurposeCheckpointReport:
    """Totals of purpose checkpoints by category."""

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


def build_purpose_checkpoint_report(
    title: str,
    items: list[PurposeCheckpoint],
    clock: Clock,
) -> PurposeCheckpointReport:
    groups: dict[str, list[PurposeCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return PurposeCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_purpose_checkpoint(score: float) -> str:
    """Names the band a purpose checkpoint score falls in."""
    if score < 35.6:
        return "watch"
    if score < 43.0:
        return "medium"
    return "minimal"


def merge_purpose_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_purpose_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_access_request_plans_for_checkpoint(items: list[AccessRequestPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_purpose_checkpoints_from_plan(items: list[AccessRequestPlan]) -> list[PurposeCheckpoint]:
    out: list[PurposeCheckpoint] = []
    for item in items:
        derived = new_purpose_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_purpose_checkpoint(item: PurposeCheckpoint) -> str:
    return access_request_summary_bucket(item.adjusted_exposure())
