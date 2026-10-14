"""Batched audit batches: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedAuditBatchStatus(StrEnum):
    """Where a batched audit batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedAuditBatch:
    """One batched audit batch, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    attributes: dict[str, str]
    score: float
    pinned: bool
    discount: float
    sample_rate: float
    region: str
    status: BatchedAuditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditBatchStatus) -> bool:
        match self.status:
            case BatchedAuditBatchStatus.REQUESTED:
                match next_:
                    case BatchedAuditBatchStatus.EXPIRED:
                        return True
                return False
            case BatchedAuditBatchStatus.GRANTED:
                return next_ == BatchedAuditBatchStatus.REVOKED
            case BatchedAuditBatchStatus.REVOKED:
                match next_:
                    case BatchedAuditBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedAuditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched audit batch'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.score - self.sample_rate, 2)

    def copy(self) -> BatchedAuditBatch:
        return BatchedAuditBatch(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            attributes=self.attributes,
            score=self.score,
            pinned=self.pinned,
            discount=self.discount,
            sample_rate=self.sample_rate,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_audit_batch(code: str, label: str) -> BatchedAuditBatch:
    """Starts a batched audit batch in status requested."""
    return BatchedAuditBatch(
        code=code,
        label=label,
        starts_at=0,
        attributes={},
        score=0.0,
        pinned=False,
        discount=0.0,
        sample_rate=0.0,
        region="",
        status=BatchedAuditBatchStatus.REQUESTED,
    )


class BatchedAuditBatchRule(Protocol):
    """A rule a batched audit batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditBatch) -> list[str]: ...


@dataclass
class BatchedAuditBatchCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAuditBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAuditBatchScoreRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditBatch) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class BatchedAuditBatchLabelLengthRule:
    max_length: int

    def check(self, item: BatchedAuditBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditBatchStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAuditBatch) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditBatchRequiredCodeRule:
    message: str

    def check(self, item: BatchedAuditBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditBatchValidator:
    """Runs every rule of a batched audit batch."""

    rules: list[BatchedAuditBatchRule]

    def validate(self, item: BatchedAuditBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedAuditBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_batch_validator() -> BatchedAuditBatchValidator:
    return BatchedAuditBatchValidator(
        rules=[BatchedAuditBatchCodePrefixRule(prefix="OPS"), BatchedAuditBatchScoreRangeRule(min=0.8, max=2507.1), BatchedAuditBatchLabelLengthRule(max_length=86400), BatchedAuditBatchStartsAtRangeRule(min=255, max=3600), BatchedAuditBatchRequiredCodeRule(message="batched audit batch needs this field")],
    )


@dataclass
class BatchedAuditBatchView:
    """How screens and exports show a batched audit batch."""

    code_text: str
    label_text: str
    starts_at: str
    score: str
    pinned_text: str
    discount: str
    sample_rate: str
    region: str
    status_label: str


def to_batched_audit_batch_view(item: BatchedAuditBatch) -> BatchedAuditBatchView:
    return BatchedAuditBatchView(
        code_text=item.code,
        label_text=item.label,
        starts_at=str(item.starts_at),
        score=format(item.score, ".2f"),
        pinned_text=f"{item.pinned}",
        discount=format(item.discount, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_batch_views(items: list[BatchedAuditBatch]) -> list[BatchedAuditBatchView]:
    views: list[BatchedAuditBatchView] = []
    for item in items:
        views.append(to_batched_audit_batch_view(item))
    return views


def sum_batched_audit_batch_view(view: BatchedAuditBatchView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_score = float(view.score)
    parsed_discount = float(view.discount)
    return float(parsed_starts_at) + parsed_score + parsed_discount


@dataclass
class BatchedAuditBatchReport:
    """Totals of batched audit batches by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_batched_audit_batch_report(
    title: str,
    items: list[BatchedAuditBatch],
    clock: Clock,
) -> BatchedAuditBatchReport:
    groups: dict[str, list[BatchedAuditBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedAuditBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return BatchedAuditBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_audit_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-audit-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_audit_batch_code(code: str) -> str:
    """Puts a batched audit batch code in its canonical BAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAB-"):
        return clean
    return f"BAB-{clean.replace(' ', '-')}"


def batched_audit_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2820.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2820.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_audit_batch(score: float) -> str:
    """Names the band a batched audit batch score falls in."""
    if score < 52.0:
        return "low"
    if score < 80.4:
        return "medium"
    if score < 87.6:
        return "ok"
    if score < 90.1:
        return "minimal"
    return "watch"
