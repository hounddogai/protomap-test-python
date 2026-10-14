"""Training run reservations: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunReservationStatus(StrEnum):
    """Where a training run reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TrainingRunReservation:
    """The record of a training run reservation and its current status."""

    code: str
    label: str
    category: str
    checksum: str
    tags: list[str]
    row_count: int
    created_at: int
    capacity: int
    discount: float
    bytes_scanned: int
    status: TrainingRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunReservationStatus) -> bool:
        match self.status:
            case TrainingRunReservationStatus.DRAFT:
                return next_ == TrainingRunReservationStatus.PENDING or next_ == TrainingRunReservationStatus.ACTIVE
            case TrainingRunReservationStatus.PENDING:
                return next_ == TrainingRunReservationStatus.SUSPENDED
            case TrainingRunReservationStatus.ACTIVE:
                return next_ == TrainingRunReservationStatus.SUSPENDED or next_ == TrainingRunReservationStatus.CLOSED
            case TrainingRunReservationStatus.SUSPENDED:
                return next_ == TrainingRunReservationStatus.CLOSED
        return False

    def move_to(self, next_: TrainingRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'training run reservation'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.bytes_scanned) * float(self.row_count), 2)

    def copy(self) -> TrainingRunReservation:
        return TrainingRunReservation(
            code=self.code,
            label=self.label,
            category=self.category,
            checksum=self.checksum,
            tags=self.tags,
            row_count=self.row_count,
            created_at=self.created_at,
            capacity=self.capacity,
            discount=self.discount,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_training_run_reservation(code: str, label: str) -> TrainingRunReservation:
    """Starts a training run reservation in status draft."""
    return TrainingRunReservation(
        code=code,
        label=label,
        category="",
        checksum="",
        tags=[],
        row_count=0,
        created_at=0,
        capacity=0,
        discount=0.0,
        bytes_scanned=0,
        status=TrainingRunReservationStatus.DRAFT,
    )


class TrainingRunReservationRule(Protocol):
    """A rule a training run reservation must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunReservation) -> list[str]: ...


@dataclass
class TrainingRunReservationCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunReservationChecksumLengthRule:
    max_length: int

    def check(self, item: TrainingRunReservation) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunReservationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunReservation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunReservationTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TrainingRunReservation) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TrainingRunReservationRequiredChecksumRule:
    message: str

    def check(self, item: TrainingRunReservation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunReservationAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: TrainingRunReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is above maximum"]
        return []


@dataclass
class TrainingRunReservationValidator:
    """Runs every rule of a training run reservation."""

    rules: list[TrainingRunReservationRule]

    def validate(self, item: TrainingRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_reservation_validator() -> TrainingRunReservationValidator:
    return TrainingRunReservationValidator(
        rules=[TrainingRunReservationCodeLengthRule(max_length=32), TrainingRunReservationChecksumLengthRule(max_length=64), TrainingRunReservationRowCountRangeRule(min=16, max=64), TrainingRunReservationTagsLimitRule(max_count=120, banned=["default", "weighted"]), TrainingRunReservationRequiredChecksumRule(message="training run reservation needs an entry"), TrainingRunReservationAllowedCategoryRule(allowed=[])],
    )


@dataclass
class TrainingRunReservationView:
    """How screens and exports show a training run reservation."""

    code: str
    label: str
    category_text: str
    checksum_text: str
    row_count: str
    created_at: str
    capacity: str
    discount_text: str
    bytes_scanned: str
    status_label: str


def to_training_run_reservation_view(item: TrainingRunReservation) -> TrainingRunReservationView:
    return TrainingRunReservationView(
        code=item.code,
        label=truncate(item.label, 120),
        category_text=item.category,
        checksum_text=item.checksum,
        row_count=str(item.row_count),
        created_at=str(item.created_at),
        capacity=str(item.capacity),
        discount_text=format(item.discount, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_reservation_views(items: list[TrainingRunReservation]) -> list[TrainingRunReservationView]:
    views: list[TrainingRunReservationView] = []
    for item in items:
        views.append(to_training_run_reservation_view(item))
    return views


def sum_training_run_reservation_view(view: TrainingRunReservationView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at)
    parsed_capacity = int(view.capacity)
    return float(parsed_row_count) + float(parsed_created_at) + float(parsed_capacity)


@dataclass
class TrainingRunReservationReport:
    """Totals of training run reservations by category."""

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


def build_training_run_reservation_report(
    title: str,
    items: list[TrainingRunReservation],
    clock: Clock,
) -> TrainingRunReservationReport:
    groups: dict[str, list[TrainingRunReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return TrainingRunReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def training_run_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_training_run_reservation(score: float) -> str:
    """Names the band a training run reservation score falls in."""
    if score < 12.0:
        return "medium"
    if score < 40.4:
        return "ok"
    if score < 41.4:
        return "low"
    if score < 86.8:
        return "elevated"
    return "high"


def merge_training_run_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_training_run_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
