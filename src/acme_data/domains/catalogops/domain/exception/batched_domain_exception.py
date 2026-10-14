"""Batched domain exceptions: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedDomainExceptionStatus(StrEnum):
    """Where a batched domain exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedDomainException:
    """A batched domain exception. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    tags: list[str]
    owner_id: str
    maximum: float
    weight: float
    active: bool
    starts_at: int
    cost: float
    status: BatchedDomainExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDomainExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedDomainExceptionStatus) -> bool:
        match self.status:
            case BatchedDomainExceptionStatus.DRAFT:
                match next_:
                    case BatchedDomainExceptionStatus.ACTIVE | BatchedDomainExceptionStatus.SUSPENDED:
                        return True
                return False
            case BatchedDomainExceptionStatus.PENDING:
                match next_:
                    case BatchedDomainExceptionStatus.ACTIVE | BatchedDomainExceptionStatus.CLOSED:
                        return True
                return False
            case BatchedDomainExceptionStatus.ACTIVE:
                match next_:
                    case BatchedDomainExceptionStatus.SUSPENDED | BatchedDomainExceptionStatus.CLOSED:
                        return True
                return False
            case BatchedDomainExceptionStatus.SUSPENDED:
                match next_:
                    case BatchedDomainExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDomainExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched domain exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'batched domain exception'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.weight * self.cost, 2)

    def copy(self) -> BatchedDomainException:
        return BatchedDomainException(
            code=self.code,
            title=self.title,
            category=self.category,
            tags=self.tags,
            owner_id=self.owner_id,
            maximum=self.maximum,
            weight=self.weight,
            active=self.active,
            starts_at=self.starts_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_domain_exception(code: str, title: str) -> BatchedDomainException:
    """Starts a batched domain exception in status draft."""
    return BatchedDomainException(
        code=code,
        title=title,
        category="",
        tags=[],
        owner_id="",
        maximum=0.0,
        weight=0.0,
        active=False,
        starts_at=0,
        cost=0.0,
        status=BatchedDomainExceptionStatus.DRAFT,
    )


class BatchedDomainExceptionRule(Protocol):
    """A rule a batched domain exception must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDomainException) -> list[str]: ...


@dataclass
class BatchedDomainExceptionTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedDomainException) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedDomainExceptionRequiredOwnerIdRule:
    message: str

    def check(self, item: BatchedDomainException) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainExceptionRequiredCategoryRule:
    message: str

    def check(self, item: BatchedDomainException) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainExceptionRequiredCodeRule:
    message: str

    def check(self, item: BatchedDomainException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainExceptionValidator:
    """Runs every rule of a batched domain exception."""

    rules: list[BatchedDomainExceptionRule]

    def validate(self, item: BatchedDomainException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedDomainException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDomainException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_domain_exception_validator() -> BatchedDomainExceptionValidator:
    return BatchedDomainExceptionValidator(
        rules=[BatchedDomainExceptionTagsLimitRule(max_count=32, banned=["primary"]), BatchedDomainExceptionRequiredOwnerIdRule(message="batched domain exception needs this field"), BatchedDomainExceptionRequiredCategoryRule(message="batched domain exception needs a value"), BatchedDomainExceptionRequiredCodeRule(message="batched domain exception needs this field")],
    )


class BatchedDomainExceptionModifier(Protocol):
    """One step of the batched domain exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDomainException, value: float) -> float: ...


@dataclass
class CapBatchedDomainExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDomainException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedDomainExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDomainException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBatchedDomainExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedDomainException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedDomainExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDomainException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedDomainExceptionStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: BatchedDomainException, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class RoundingBatchedDomainExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDomainException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedDomainExceptionEngine:
    """Runs the batched domain exception steps in order and keeps a trace of each."""

    steps: list[BatchedDomainExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedDomainException) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BatchedDomainException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_domain_exception_engine(flags: Registry) -> BatchedDomainExceptionEngine:
    return BatchedDomainExceptionEngine(
        steps=[CapBatchedDomainExceptionAdjuster(cap=45084.0), TieredBatchedDomainExceptionAdjuster(bounds=[939.0, 1995.0, 3144.0, 4115.0], rates=[1.01, 1.17, 1.11, 1.1]), FlaggedBatchedDomainExceptionAdjuster(flags=flags, flag="batched-domain-exception-batched", percent=-2.5), PercentBatchedDomainExceptionAdjuster(percent=15.0), BatchedDomainExceptionStartsAtOffsetAdjuster(weight=1.26), RoundingBatchedDomainExceptionAdjuster(step=0.5)],
        trace=[],
        floor=1.5,
        ceiling=80767.5,
    )


@dataclass
class BatchedDomainExceptionView:
    """How screens and exports show a batched domain exception."""

    code: str
    title: str
    category: str
    owner_id: str
    maximum: str
    weight_text: str
    active: str
    starts_at: str
    cost: str
    status_label: str


def to_batched_domain_exception_view(item: BatchedDomainException) -> BatchedDomainExceptionView:
    return BatchedDomainExceptionView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 120),
        category=item.category,
        owner_id=truncate(item.owner_id, 120),
        maximum=format(item.maximum, ".2f"),
        weight_text=format(item.weight, ".2f"),
        active=f"{item.active}",
        starts_at=str(item.starts_at),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_domain_exception_views(items: list[BatchedDomainException]) -> list[BatchedDomainExceptionView]:
    views: list[BatchedDomainExceptionView] = []
    for item in items:
        views.append(to_batched_domain_exception_view(item))
    return views


def sum_batched_domain_exception_view(view: BatchedDomainExceptionView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_weight = float(view.weight_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_maximum + parsed_weight + float(parsed_starts_at)


@dataclass
class BatchedDomainExceptionReport:
    """Totals of batched domain exceptions by category."""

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


def build_batched_domain_exception_report(
    title: str,
    items: list[BatchedDomainException],
    clock: Clock,
) -> BatchedDomainExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedDomainExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_domain_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def batched_domain_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
