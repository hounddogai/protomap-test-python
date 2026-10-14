"""Fallback profile adjustments: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackProfileAdjustmentStatus(StrEnum):
    """Where a fallback profile adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackProfileAdjustment:
    """A fallback profile adjustment as the profile team keeps it."""

    code: str
    label: str
    watermark: int
    drift: float
    dataset_id: str
    status: FallbackProfileAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackProfileAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackProfileAdjustmentStatus) -> bool:
        match self.status:
            case FallbackProfileAdjustmentStatus.OPEN:
                match next_:
                    case FallbackProfileAdjustmentStatus.IN_REVIEW | FallbackProfileAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case FallbackProfileAdjustmentStatus.IN_REVIEW:
                return next_ == FallbackProfileAdjustmentStatus.RESOLVED or next_ == FallbackProfileAdjustmentStatus.ARCHIVED
            case FallbackProfileAdjustmentStatus.RESOLVED:
                return next_ == FallbackProfileAdjustmentStatus.ARCHIVED
            case FallbackProfileAdjustmentStatus.REOPENED:
                return next_ == FallbackProfileAdjustmentStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackProfileAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback profile adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback profile adjustment'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.drift - float(self.watermark), 2)

    def copy(self) -> FallbackProfileAdjustment:
        return FallbackProfileAdjustment(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            drift=self.drift,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_profile_adjustment(code: str, label: str) -> FallbackProfileAdjustment:
    """Starts a fallback profile adjustment in status open."""
    return FallbackProfileAdjustment(
        code=code,
        label=label,
        watermark=0,
        drift=0.0,
        dataset_id="",
        status=FallbackProfileAdjustmentStatus.OPEN,
    )


class FallbackProfileAdjustmentRule(Protocol):
    """A rule a fallback profile adjustment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackProfileAdjustment) -> list[str]: ...


@dataclass
class FallbackProfileAdjustmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackProfileAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class FallbackProfileAdjustmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: FallbackProfileAdjustment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackProfileAdjustmentRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackProfileAdjustment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackProfileAdjustmentValidator:
    """Runs every rule of a fallback profile adjustment."""

    rules: list[FallbackProfileAdjustmentRule]

    def validate(self, item: FallbackProfileAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackProfileAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackProfileAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_profile_adjustment_validator() -> FallbackProfileAdjustmentValidator:
    return FallbackProfileAdjustmentValidator(
        rules=[FallbackProfileAdjustmentAllowedLabelRule(allowed=["weighted"]), FallbackProfileAdjustmentDatasetIdLengthRule(max_length=86400), FallbackProfileAdjustmentRequiredDatasetIdRule(message="fallback profile adjustment needs a value")],
    )


class FallbackProfileAdjustmentStore(Protocol):
    """Keeps fallback profile adjustments by code."""

    def find(self, code: str) -> FallbackProfileAdjustment | None: ...

    def save(self, item: FallbackProfileAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackProfileAdjustment]: ...


@dataclass
class MemoryFallbackProfileAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackProfileAdjustment]
    order: list[str]

    def find(self, code: str) -> FallbackProfileAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackProfileAdjustment) -> None:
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

    def list(self) -> list[FallbackProfileAdjustment]:
        out: list[FallbackProfileAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_profile_adjustment_store() -> FallbackProfileAdjustmentStore:
    return MemoryFallbackProfileAdjustmentStore(items={}, order=[])


@dataclass
class CachedFallbackProfileAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackProfileAdjustmentStore
    entries: dict[str, FallbackProfileAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackProfileAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackProfileAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackProfileAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackProfileAdjustment]:
        return self.inner.list()


def new_cached_fallback_profile_adjustment_store(
    inner: MemoryFallbackProfileAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackProfileAdjustmentStore:
    return CachedFallbackProfileAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackProfileAdjustmentQuery:
    """Selects fallback profile adjustments. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackProfileAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackProfileAdjustment]) -> list[FallbackProfileAdjustment]:
        matched: list[FallbackProfileAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_profile_adjustments(
    store: FallbackProfileAdjustmentStore,
    query: FallbackProfileAdjustmentQuery,
) -> list[FallbackProfileAdjustment]:
    return query.apply(store.list())


@dataclass
class FallbackProfileAdjustmentView:
    """How screens and exports show a fallback profile adjustment."""

    code: str
    label: str
    watermark_text: str
    drift: str
    dataset_id: str
    status_label: str


def to_fallback_profile_adjustment_view(item: FallbackProfileAdjustment) -> FallbackProfileAdjustmentView:
    return FallbackProfileAdjustmentView(
        code=item.code,
        label=truncate(item.label, 64),
        watermark_text=str(item.watermark),
        drift=format(item.drift, ".2f"),
        dataset_id=truncate(item.dataset_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_profile_adjustment_views(
    items: list[FallbackProfileAdjustment],
) -> list[FallbackProfileAdjustmentView]:
    views: list[FallbackProfileAdjustmentView] = []
    for item in items:
        views.append(to_fallback_profile_adjustment_view(item))
    return views


def sum_fallback_profile_adjustment_view(view: FallbackProfileAdjustmentView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_drift = float(view.drift)
    return float(parsed_watermark) + parsed_drift


@dataclass
class FallbackProfileAdjustmentReport:
    """Totals of fallback profile adjustments by label."""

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


def build_fallback_profile_adjustment_report(
    title: str,
    items: list[FallbackProfileAdjustment],
    clock: Clock,
) -> FallbackProfileAdjustmentReport:
    groups: dict[str, list[FallbackProfileAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackProfileAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return FallbackProfileAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackProfileAdjustmentService:
    """Moves fallback profile adjustments through their life cycle and keeps a journal of what it did."""

    store: FallbackProfileAdjustmentStore
    validator: FallbackProfileAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackProfileAdjustmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackProfileAdjustmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_profile_adjustment_service(
    store: FallbackProfileAdjustmentStore,
    clock: Clock,
) -> FallbackProfileAdjustmentService:
    return FallbackProfileAdjustmentService(
        store=store,
        validator=default_fallback_profile_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def fallback_profile_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_profile_adjustment(score: float) -> str:
    """Names the band a fallback profile adjustment score falls in."""
    if score < 67.5:
        return "medium"
    if score < 68.8:
        return "watch"
    return "minimal"


def normalize_fallback_profile_adjustment_code(code: str) -> str:
    """Puts a fallback profile adjustment code in its canonical FPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FPA-"):
        return clean
    return f"FPA-{clean.replace(' ', '-')}"
