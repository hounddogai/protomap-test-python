"""Batched backfill windows: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_variance.backfill_window import backfill_window_weight
from acme_data.domains.ingestion.backfill.backfill_variance.manual_backfill_manifest import ManualBackfillManifest
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedBackfillWindowStatus(StrEnum):
    """Where a batched backfill window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedBackfillWindow:
    """A batched backfill window as the backfill team keeps it."""

    code: str
    name: str
    budget: float
    discount: float
    category: str
    capacity: int
    status: BatchedBackfillWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedBackfillWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedBackfillWindowStatus) -> bool:
        match self.status:
            case BatchedBackfillWindowStatus.NEW:
                match next_:
                    case BatchedBackfillWindowStatus.DONE | BatchedBackfillWindowStatus.FAILED:
                        return True
                return False
            case BatchedBackfillWindowStatus.QUEUED:
                return next_ == BatchedBackfillWindowStatus.RUNNING
            case BatchedBackfillWindowStatus.RUNNING:
                match next_:
                    case BatchedBackfillWindowStatus.DONE:
                        return True
                return False
            case BatchedBackfillWindowStatus.DONE:
                match next_:
                    case BatchedBackfillWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedBackfillWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched backfill window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(float(self.capacity) - self.budget, 2)

    def copy(self) -> BatchedBackfillWindow:
        return BatchedBackfillWindow(
            code=self.code,
            name=self.name,
            budget=self.budget,
            discount=self.discount,
            category=self.category,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_backfill_window(code: str, name: str) -> BatchedBackfillWindow:
    """Starts a batched backfill window in status new."""
    return BatchedBackfillWindow(
        code=code,
        name=name,
        budget=0.0,
        discount=0.0,
        category="",
        capacity=0,
        status=BatchedBackfillWindowStatus.NEW,
    )


class BatchedBackfillWindowRule(Protocol):
    """A rule a batched backfill window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedBackfillWindow) -> list[str]: ...


@dataclass
class BatchedBackfillWindowBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedBackfillWindow) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BatchedBackfillWindowCodePrefixRule:
    prefix: str

    def check(self, item: BatchedBackfillWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedBackfillWindowCategoryLengthRule:
    max_length: int

    def check(self, item: BatchedBackfillWindow) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedBackfillWindowRequiredNameRule:
    message: str

    def check(self, item: BatchedBackfillWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedBackfillWindowRequiredCategoryRule:
    message: str

    def check(self, item: BatchedBackfillWindow) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedBackfillWindowRequiredCodeRule:
    message: str

    def check(self, item: BatchedBackfillWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedBackfillWindowValidator:
    """Runs every rule of a batched backfill window."""

    rules: list[BatchedBackfillWindowRule]

    def validate(self, item: BatchedBackfillWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedBackfillWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedBackfillWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_backfill_window_validator() -> BatchedBackfillWindowValidator:
    return BatchedBackfillWindowValidator(
        rules=[BatchedBackfillWindowBudgetRangeRule(min=2.0, max=594.4), BatchedBackfillWindowCodePrefixRule(prefix="Q"), BatchedBackfillWindowCategoryLengthRule(max_length=120), BatchedBackfillWindowRequiredNameRule(message="batched backfill window needs an entry"), BatchedBackfillWindowRequiredCategoryRule(message="batched backfill window needs an entry"), BatchedBackfillWindowRequiredCodeRule(message="batched backfill window needs an entry")],
    )


@dataclass
class BatchedBackfillWindowView:
    """How screens and exports show a batched backfill window."""

    code_text: str
    name: str
    budget: str
    discount: str
    category: str
    capacity: str
    status_label: str


def to_batched_backfill_window_view(item: BatchedBackfillWindow) -> BatchedBackfillWindowView:
    return BatchedBackfillWindowView(
        code_text=item.code,
        name=truncate(item.name, 40),
        budget=format(item.budget, ".2f"),
        discount=format(item.discount, ".2f"),
        category=item.category,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_batched_backfill_window_views(items: list[BatchedBackfillWindow]) -> list[BatchedBackfillWindowView]:
    views: list[BatchedBackfillWindowView] = []
    for item in items:
        views.append(to_batched_backfill_window_view(item))
    return views


def sum_batched_backfill_window_view(view: BatchedBackfillWindowView) -> float:
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    parsed_capacity = int(view.capacity)
    return parsed_budget + parsed_discount + float(parsed_capacity)


def probe_batched_backfill_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-backfill-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_backfill_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_manual_backfill_manifests_for_window(items: list[ManualBackfillManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_batched_backfill_windows_from_manifest(
    items: list[ManualBackfillManifest],
) -> list[BatchedBackfillWindow]:
    out: list[BatchedBackfillWindow] = []
    for item in items:
        derived = new_batched_backfill_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_batched_backfill_window(item: BatchedBackfillWindow) -> float:
    return backfill_window_weight(3, True)
