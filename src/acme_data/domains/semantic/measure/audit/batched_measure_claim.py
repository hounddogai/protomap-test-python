"""Batched measure claims: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedMeasureClaimStatus(StrEnum):
    """Where a batched measure claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedMeasureClaim:
    """A batched measure claim. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    attributes: dict[str, str]
    minimum: float
    score: float
    channel: str
    model_id: str
    phone: str
    weight: float
    status: BatchedMeasureClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMeasureClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedMeasureClaimStatus) -> bool:
        match self.status:
            case BatchedMeasureClaimStatus.PROPOSED:
                match next_:
                    case BatchedMeasureClaimStatus.APPROVED:
                        return True
                return False
            case BatchedMeasureClaimStatus.APPROVED:
                match next_:
                    case BatchedMeasureClaimStatus.REJECTED | BatchedMeasureClaimStatus.WITHDRAWN:
                        return True
                return False
            case BatchedMeasureClaimStatus.REJECTED:
                return next_ == BatchedMeasureClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedMeasureClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched measure claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.margin - self.weight, 2)

    def copy(self) -> BatchedMeasureClaim:
        return BatchedMeasureClaim(
            code=self.code,
            label=self.label,
            margin=self.margin,
            attributes=self.attributes,
            minimum=self.minimum,
            score=self.score,
            channel=self.channel,
            model_id=self.model_id,
            phone=self.phone,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_measure_claim(code: str, label: str) -> BatchedMeasureClaim:
    """Starts a batched measure claim in status proposed."""
    return BatchedMeasureClaim(
        code=code,
        label=label,
        margin=0.0,
        attributes={},
        minimum=0.0,
        score=0.0,
        channel="",
        model_id="",
        phone="",
        weight=0.0,
        status=BatchedMeasureClaimStatus.PROPOSED,
    )


class BatchedMeasureClaimRule(Protocol):
    """A rule a batched measure claim must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMeasureClaim) -> list[str]: ...


@dataclass
class BatchedMeasureClaimMarginRangeRule:
    min: float
    max: float

    def check(self, item: BatchedMeasureClaim) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class BatchedMeasureClaimRequiredChannelRule:
    message: str

    def check(self, item: BatchedMeasureClaim) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMeasureClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedMeasureClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class BatchedMeasureClaimValidator:
    """Runs every rule of a batched measure claim."""

    rules: list[BatchedMeasureClaimRule]

    def validate(self, item: BatchedMeasureClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedMeasureClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMeasureClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_measure_claim_validator() -> BatchedMeasureClaimValidator:
    return BatchedMeasureClaimValidator(
        rules=[BatchedMeasureClaimMarginRangeRule(min=6.4, max=1951.5), BatchedMeasureClaimRequiredChannelRule(message="batched measure claim needs an entry"), BatchedMeasureClaimAllowedCodeRule(allowed=["lenient", "capped", "scheduled"])],
    )


class BatchedMeasureClaimModifier(Protocol):
    """One step of the batched measure claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMeasureClaim, value: float) -> float: ...


@dataclass
class ChannelBatchedMeasureClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedMeasureClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedMeasureClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMeasureClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedMeasureClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMeasureClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedMeasureClaimMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: BatchedMeasureClaim, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapBatchedMeasureClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedMeasureClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedMeasureClaimEngine:
    """Runs the batched measure claim steps in order and keeps a trace of each."""

    steps: list[BatchedMeasureClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedMeasureClaim) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMeasureClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_measure_claim_engine() -> BatchedMeasureClaimEngine:
    return BatchedMeasureClaimEngine(
        steps=[ChannelBatchedMeasureClaimAdjuster(factors={"retail": 0.96, "north": 0.83}), TieredBatchedMeasureClaimAdjuster(bounds=[1067.0, 2821.0, 4925.0, 5772.0], rates=[0.87, 0.89, 1.19, 0.98]), MinimumBatchedMeasureClaimAdjuster(minimum=35.9), BatchedMeasureClaimMarginOffsetAdjuster(weight=0.9), CapBatchedMeasureClaimAdjuster(cap=37310.0)],
        trace=[],
        floor=4.5,
        ceiling=3730.5,
    )


@dataclass
class BatchedMeasureClaimReport:
    """Totals of batched measure claims by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_batched_measure_claim_report(
    title: str,
    items: list[BatchedMeasureClaim],
    clock: Clock,
) -> BatchedMeasureClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedMeasureClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_measure_claim_code(code: str) -> str:
    """Puts a batched measure claim code in its canonical BMC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BMC-"):
        return clean
    return f"BMC-{clean.replace(' ', '-')}"


def merge_batched_measure_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_measure_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_batched_measure_claim(score: float) -> str:
    """Names the band a batched measure claim score falls in."""
    if score < 12.0:
        return "watch"
    if score < 18.9:
        return "medium"
    if score < 40.2:
        return "elevated"
    if score < 48.1:
        return "high"
    return "minimal"
