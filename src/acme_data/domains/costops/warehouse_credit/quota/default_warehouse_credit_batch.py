"""Default warehouse credit batches: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultWarehouseCreditBatchStatus(StrEnum):
    """Where a default warehouse credit batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultWarehouseCreditBatch:
    """A default warehouse credit batch. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    description: str
    maximum: float
    window_days: int
    updated_at: int
    reviewer: str
    ratio: float
    external_ref: str
    status: DefaultWarehouseCreditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultWarehouseCreditBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultWarehouseCreditBatchStatus) -> bool:
        match self.status:
            case DefaultWarehouseCreditBatchStatus.PROPOSED:
                match next_:
                    case DefaultWarehouseCreditBatchStatus.APPROVED:
                        return True
                return False
            case DefaultWarehouseCreditBatchStatus.APPROVED:
                match next_:
                    case DefaultWarehouseCreditBatchStatus.REJECTED:
                        return True
                return False
            case DefaultWarehouseCreditBatchStatus.REJECTED:
                return next_ == DefaultWarehouseCreditBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultWarehouseCreditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default warehouse credit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default warehouse credit batch'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.quantity) - self.ratio, 2)

    def copy(self) -> DefaultWarehouseCreditBatch:
        return DefaultWarehouseCreditBatch(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            description=self.description,
            maximum=self.maximum,
            window_days=self.window_days,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            ratio=self.ratio,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_warehouse_credit_batch(code: str, label: str) -> DefaultWarehouseCreditBatch:
    """Starts a default warehouse credit batch in status proposed."""
    return DefaultWarehouseCreditBatch(
        code=code,
        label=label,
        quantity=0,
        description="",
        maximum=0.0,
        window_days=0,
        updated_at=0,
        reviewer="",
        ratio=0.0,
        external_ref="",
        status=DefaultWarehouseCreditBatchStatus.PROPOSED,
    )


class DefaultWarehouseCreditBatchRule(Protocol):
    """A rule a default warehouse credit batch must pass. Check returns its problems, or none."""

    def check(self, item: DefaultWarehouseCreditBatch) -> list[str]: ...


@dataclass
class DefaultWarehouseCreditBatchCodeLengthRule:
    max_length: int

    def check(self, item: DefaultWarehouseCreditBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultWarehouseCreditBatchRequiredReviewerRule:
    message: str

    def check(self, item: DefaultWarehouseCreditBatch) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultWarehouseCreditBatchRequiredLabelRule:
    message: str

    def check(self, item: DefaultWarehouseCreditBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultWarehouseCreditBatchValidator:
    """Runs every rule of a default warehouse credit batch."""

    rules: list[DefaultWarehouseCreditBatchRule]

    def validate(self, item: DefaultWarehouseCreditBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultWarehouseCreditBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultWarehouseCreditBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_warehouse_credit_batch_validator() -> DefaultWarehouseCreditBatchValidator:
    return DefaultWarehouseCreditBatchValidator(
        rules=[DefaultWarehouseCreditBatchCodeLengthRule(max_length=255), DefaultWarehouseCreditBatchRequiredReviewerRule(message="default warehouse credit batch needs a value"), DefaultWarehouseCreditBatchRequiredLabelRule(message="default warehouse credit batch needs an entry")],
    )


@dataclass
class DefaultWarehouseCreditBatchReport:
    """Totals of default warehouse credit batches by label."""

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


def build_default_warehouse_credit_batch_report(
    title: str,
    items: list[DefaultWarehouseCreditBatch],
    clock: Clock,
) -> DefaultWarehouseCreditBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultWarehouseCreditBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_warehouse_credit_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-warehouse-credit-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_warehouse_credit_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88181.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88181.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_warehouse_credit_batch(score: float) -> str:
    """Names the band a default warehouse credit batch score falls in."""
    if score < 67.7:
        return "minimal"
    if score < 77.7:
        return "high"
    if score < 93.8:
        return "elevated"
    return "critical"


def default_warehouse_credit_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
