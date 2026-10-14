"""Tiered snapshot reviews: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.rule.cell_run_rule import CellRunRule
from acme_data.domains.notebooks.cell_run.rule.primary_cell_run_rule import primary_cell_run_rule_bucket
from acme_data.domains.notebooks.parameter.estimate.parameter_notice import ParameterNotice, parameter_notice_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredSnapshotReviewStatus(StrEnum):
    """Where a tiered snapshot review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredSnapshotReview:
    """A tiered snapshot review. Its code is unique within a tenant."""

    code: str
    label: str
    dataset_id: str
    visible: bool
    limit: int
    priority: int
    model_id: str
    reviewer: str
    ratio: float
    unit: str
    status: TieredSnapshotReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSnapshotReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredSnapshotReviewStatus) -> bool:
        match self.status:
            case TieredSnapshotReviewStatus.CREATED:
                return next_ == TieredSnapshotReviewStatus.PUBLISHED or next_ == TieredSnapshotReviewStatus.RETIRED
            case TieredSnapshotReviewStatus.VALIDATED:
                match next_:
                    case TieredSnapshotReviewStatus.PUBLISHED | TieredSnapshotReviewStatus.RETIRED:
                        return True
                return False
            case TieredSnapshotReviewStatus.PUBLISHED:
                match next_:
                    case TieredSnapshotReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSnapshotReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered snapshot review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(float(self.limit) - self.ratio, 2)

    def copy(self) -> TieredSnapshotReview:
        return TieredSnapshotReview(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            visible=self.visible,
            limit=self.limit,
            priority=self.priority,
            model_id=self.model_id,
            reviewer=self.reviewer,
            ratio=self.ratio,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_snapshot_review(code: str, label: str) -> TieredSnapshotReview:
    """Starts a tiered snapshot review in status created."""
    return TieredSnapshotReview(
        code=code,
        label=label,
        dataset_id="",
        visible=False,
        limit=0,
        priority=0,
        model_id="",
        reviewer="",
        ratio=0.0,
        unit="",
        status=TieredSnapshotReviewStatus.CREATED,
    )


class TieredSnapshotReviewRule(Protocol):
    """A rule a tiered snapshot review must pass. Check returns its problems, or none."""

    def check(self, item: TieredSnapshotReview) -> list[str]: ...


@dataclass
class TieredSnapshotReviewPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TieredSnapshotReview) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSnapshotReviewVisibleGuardRule:
    limit: int

    def check(self, item: TieredSnapshotReview) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class TieredSnapshotReviewLabelLengthRule:
    max_length: int

    def check(self, item: TieredSnapshotReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSnapshotReviewRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredSnapshotReview) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredSnapshotReviewCodeLengthRule:
    max_length: int

    def check(self, item: TieredSnapshotReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSnapshotReviewDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredSnapshotReview) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSnapshotReviewValidator:
    """Runs every rule of a tiered snapshot review."""

    rules: list[TieredSnapshotReviewRule]

    def validate(self, item: TieredSnapshotReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSnapshotReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSnapshotReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_snapshot_review_validator() -> TieredSnapshotReviewValidator:
    return TieredSnapshotReviewValidator(
        rules=[TieredSnapshotReviewPriorityRangeRule(min=32, max=3600), TieredSnapshotReviewVisibleGuardRule(limit=32), TieredSnapshotReviewLabelLengthRule(max_length=80), TieredSnapshotReviewRatioRangeRule(min=8.7, max=894.5), TieredSnapshotReviewCodeLengthRule(max_length=16), TieredSnapshotReviewDatasetIdLengthRule(max_length=32)],
    )


class TieredSnapshotReviewStore(Protocol):
    """Keeps tiered snapshot reviews by code."""

    def find(self, code: str) -> TieredSnapshotReview | None: ...

    def save(self, item: TieredSnapshotReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSnapshotReview]: ...


@dataclass
class MemoryTieredSnapshotReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSnapshotReview]
    order: list[str]

    def find(self, code: str) -> TieredSnapshotReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSnapshotReview) -> None:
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

    def list(self) -> list[TieredSnapshotReview]:
        out: list[TieredSnapshotReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_snapshot_review_store() -> TieredSnapshotReviewStore:
    return MemoryTieredSnapshotReviewStore(items={}, order=[])


@dataclass
class CachedTieredSnapshotReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSnapshotReviewStore
    entries: dict[str, TieredSnapshotReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSnapshotReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSnapshotReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSnapshotReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSnapshotReview]:
        return self.inner.list()


def new_cached_tiered_snapshot_review_store(
    inner: MemoryTieredSnapshotReviewStore,
    ttl: int,
    clock: Clock,
) -> TieredSnapshotReviewStore:
    return CachedTieredSnapshotReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSnapshotReviewQuery:
    """Selects tiered snapshot reviews. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSnapshotReview) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSnapshotReview]) -> list[TieredSnapshotReview]:
        matched: list[TieredSnapshotReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_snapshot_reviews(
    store: TieredSnapshotReviewStore,
    query: TieredSnapshotReviewQuery,
) -> list[TieredSnapshotReview]:
    return query.apply(store.list())


@dataclass
class TieredSnapshotReviewView:
    """How screens and exports show a tiered snapshot review."""

    code: str
    label: str
    dataset_id: str
    visible_text: str
    limit_text: str
    priority: str
    model_id_text: str
    reviewer: str
    ratio: str
    unit: str
    status_label: str


def to_tiered_snapshot_review_view(item: TieredSnapshotReview) -> TieredSnapshotReviewView:
    return TieredSnapshotReviewView(
        code=item.code,
        label=item.label,
        dataset_id=item.dataset_id,
        visible_text=f"{item.visible}",
        limit_text=str(item.limit),
        priority=str(item.priority),
        model_id_text=item.model_id,
        reviewer=truncate(item.reviewer, 64),
        ratio=format(item.ratio, ".2f"),
        unit=truncate(item.unit, 120),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_snapshot_review_views(items: list[TieredSnapshotReview]) -> list[TieredSnapshotReviewView]:
    views: list[TieredSnapshotReviewView] = []
    for item in items:
        views.append(to_tiered_snapshot_review_view(item))
    return views


def sum_tiered_snapshot_review_view(view: TieredSnapshotReviewView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_priority = int(view.priority)
    parsed_ratio = float(view.ratio)
    return float(parsed_limit) + float(parsed_priority) + parsed_ratio


@dataclass
class TieredSnapshotReviewReport:
    """Totals of tiered snapshot reviews by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_tiered_snapshot_review_report(
    title: str,
    items: list[TieredSnapshotReview],
    clock: Clock,
) -> TieredSnapshotReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredSnapshotReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredSnapshotReviewCoordinator:
    """Moves tiered snapshot reviews through their life cycle and keeps a journal of what it did."""

    store: TieredSnapshotReviewStore
    validator: TieredSnapshotReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered snapshot review {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSnapshotReviewStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered snapshot review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSnapshotReviewStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_snapshot_review_coordinator(
    store: TieredSnapshotReviewStore,
    clock: Clock,
) -> TieredSnapshotReviewCoordinator:
    return TieredSnapshotReviewCoordinator(
        store=store,
        validator=default_tiered_snapshot_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_snapshot_review(score: float) -> str:
    """Names the band a tiered snapshot review score falls in."""
    if score < 8.1:
        return "critical"
    if score < 30.5:
        return "high"
    if score < 67.3:
        return "medium"
    if score < 92.5:
        return "ok"
    return "elevated"


def tiered_snapshot_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_snapshot_review_code(code: str) -> str:
    """Puts a tiered snapshot review code in its canonical TSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSR-"):
        return clean
    return f"TSR-{clean.replace(' ', '-')}"


def summarize_cell_run_rules_for_review(items: list[CellRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_tiered_snapshot_reviews_from_rule(items: list[CellRunRule]) -> list[TieredSnapshotReview]:
    out: list[TieredSnapshotReview] = []
    for item in items:
        derived = new_tiered_snapshot_review(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_tiered_snapshot_review(item: TieredSnapshotReview) -> str:
    return primary_cell_run_rule_bucket(item.net_total())


def summarize_parameter_notices_for_review(items: list[ParameterNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_tiered_snapshot_reviews_from_notice(items: list[ParameterNotice]) -> list[TieredSnapshotReview]:
    out: list[TieredSnapshotReview] = []
    for item in items:
        derived = new_tiered_snapshot_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_tiered_snapshot_review(item: TieredSnapshotReview) -> str:
    return parameter_notice_bucket(item.net_total())
