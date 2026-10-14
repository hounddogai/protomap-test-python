"""Experiment estimates: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentEstimateStatus(StrEnum):
    """Where a experiment estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExperimentEstimate:
    """A experiment estimate as the experiment team keeps it."""

    code: str
    name: str
    minimum: float
    row_count: int
    archived: bool
    label: str
    sequence: int
    batch_size: int
    threshold: float
    bytes_scanned: int
    revision: int
    status: ExperimentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExperimentEstimateStatus) -> bool:
        match self.status:
            case ExperimentEstimateStatus.OPEN:
                match next_:
                    case ExperimentEstimateStatus.IN_REVIEW | ExperimentEstimateStatus.RESOLVED:
                        return True
                return False
            case ExperimentEstimateStatus.IN_REVIEW:
                match next_:
                    case ExperimentEstimateStatus.REOPENED | ExperimentEstimateStatus.ARCHIVED:
                        return True
                return False
            case ExperimentEstimateStatus.RESOLVED:
                match next_:
                    case ExperimentEstimateStatus.REOPENED | ExperimentEstimateStatus.ARCHIVED:
                        return True
                return False
            case ExperimentEstimateStatus.REOPENED:
                return next_ == ExperimentEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: ExperimentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) * float(self.row_count), 2)

    def copy(self) -> ExperimentEstimate:
        return ExperimentEstimate(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            row_count=self.row_count,
            archived=self.archived,
            label=self.label,
            sequence=self.sequence,
            batch_size=self.batch_size,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_estimate(code: str, name: str) -> ExperimentEstimate:
    """Starts a experiment estimate in status open."""
    return ExperimentEstimate(
        code=code,
        name=name,
        minimum=0.0,
        row_count=0,
        archived=False,
        label="",
        sequence=0,
        batch_size=0,
        threshold=0.0,
        bytes_scanned=0,
        revision=0,
        status=ExperimentEstimateStatus.OPEN,
    )


class ExperimentEstimateRule(Protocol):
    """A rule a experiment estimate must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentEstimate) -> list[str]: ...


@dataclass
class ExperimentEstimateNameLengthRule:
    max_length: int

    def check(self, item: ExperimentEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentEstimateBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentEstimate) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentEstimateRequiredLabelRule:
    message: str

    def check(self, item: ExperimentEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentEstimateValidator:
    """Runs every rule of a experiment estimate."""

    rules: list[ExperimentEstimateRule]

    def validate(self, item: ExperimentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_estimate_validator() -> ExperimentEstimateValidator:
    return ExperimentEstimateValidator(
        rules=[ExperimentEstimateNameLengthRule(max_length=80), ExperimentEstimateBatchSizeRangeRule(min=64, max=255), ExperimentEstimateCodeLengthRule(max_length=120), ExperimentEstimateRequiredLabelRule(message="experiment estimate needs a value"), ExperimentEstimateCodePrefixRule(prefix="OPS")],
    )


class ExperimentEstimateStore(Protocol):
    """Keeps experiment estimates by code."""

    def find(self, code: str) -> ExperimentEstimate | None: ...

    def save(self, item: ExperimentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentEstimate]: ...


@dataclass
class MemoryExperimentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentEstimate]
    order: list[str]

    def find(self, code: str) -> ExperimentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentEstimate) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ExperimentEstimate]:
        out: list[ExperimentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_estimate_store() -> ExperimentEstimateStore:
    return MemoryExperimentEstimateStore(items={}, order=[])


@dataclass
class CachedExperimentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentEstimateStore
    entries: dict[str, ExperimentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentEstimate]:
        return self.inner.list()


def new_cached_experiment_estimate_store(
    inner: MemoryExperimentEstimateStore,
    ttl: int,
    clock: Clock,
) -> ExperimentEstimateStore:
    return CachedExperimentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentEstimateQuery:
    """Selects experiment estimates. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentEstimate]) -> list[ExperimentEstimate]:
        matched: list[ExperimentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_estimates(
    store: ExperimentEstimateStore,
    query: ExperimentEstimateQuery,
) -> list[ExperimentEstimate]:
    return query.apply(store.list())


@dataclass
class ExperimentEstimateView:
    """How screens and exports show a experiment estimate."""

    code: str
    name_text: str
    minimum_text: str
    row_count_text: str
    archived: str
    label: str
    sequence_text: str
    batch_size_text: str
    threshold_text: str
    bytes_scanned_text: str
    revision: str
    status_label: str


def to_experiment_estimate_view(item: ExperimentEstimate) -> ExperimentEstimateView:
    return ExperimentEstimateView(
        code=item.code,
        name_text=item.name,
        minimum_text=format(item.minimum, ".2f"),
        row_count_text=str(item.row_count),
        archived=f"{item.archived}",
        label=item.label,
        sequence_text=str(item.sequence),
        batch_size_text=str(item.batch_size),
        threshold_text=format(item.threshold, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_estimate_views(items: list[ExperimentEstimate]) -> list[ExperimentEstimateView]:
    views: list[ExperimentEstimateView] = []
    for item in items:
        views.append(to_experiment_estimate_view(item))
    return views


def sum_experiment_estimate_view(view: ExperimentEstimateView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_row_count = int(view.row_count_text)
    parsed_sequence = int(view.sequence_text)
    return parsed_minimum + float(parsed_row_count) + float(parsed_sequence)


@dataclass
class ExperimentEstimateReport:
    """Totals of experiment estimates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_experiment_estimate_report(
    title: str,
    items: list[ExperimentEstimate],
    clock: Clock,
) -> ExperimentEstimateReport:
    groups: dict[str, list[ExperimentEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ExperimentEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_experiment_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_experiment_estimate(score: float) -> str:
    """Names the band a experiment estimate score falls in."""
    if score < 2.7:
        return "high"
    if score < 6.2:
        return "low"
    if score < 54.6:
        return "watch"
    if score < 85.8:
        return "ok"
    return "medium"
