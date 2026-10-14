"""Measure targets: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.snapshot.measure_snapshot import classify_measure_snapshot
from acme_data.domains.semantic.measure.snapshot.rolling_measure_proposal import RollingMeasureProposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MeasureTargetStatus(StrEnum):
    """Where a measure target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureTarget:
    """A measure target. Its code is unique within a tenant."""

    code: str
    title: str
    locale: str
    threshold: float
    dataset_id: str
    drift: float
    quantity: int
    status: MeasureTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureTargetStatus) -> bool:
        match self.status:
            case MeasureTargetStatus.OPEN:
                match next_:
                    case MeasureTargetStatus.IN_REVIEW | MeasureTargetStatus.RESOLVED:
                        return True
                return False
            case MeasureTargetStatus.IN_REVIEW:
                return next_ == MeasureTargetStatus.RESOLVED
            case MeasureTargetStatus.RESOLVED:
                match next_:
                    case MeasureTargetStatus.REOPENED | MeasureTargetStatus.ARCHIVED:
                        return True
                return False
            case MeasureTargetStatus.REOPENED:
                return next_ == MeasureTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: MeasureTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'measure target'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.drift * self.threshold, 2)

    def copy(self) -> MeasureTarget:
        return MeasureTarget(
            code=self.code,
            title=self.title,
            locale=self.locale,
            threshold=self.threshold,
            dataset_id=self.dataset_id,
            drift=self.drift,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_measure_target(code: str, title: str) -> MeasureTarget:
    """Starts a measure target in status open."""
    return MeasureTarget(
        code=code,
        title=title,
        locale="",
        threshold=0.0,
        dataset_id="",
        drift=0.0,
        quantity=0,
        status=MeasureTargetStatus.OPEN,
    )


class MeasureTargetRule(Protocol):
    """A rule a measure target must pass. Check returns its problems, or none."""

    def check(self, item: MeasureTarget) -> list[str]: ...


@dataclass
class MeasureTargetDatasetIdLengthRule:
    max_length: int

    def check(self, item: MeasureTarget) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureTargetRequiredCodeRule:
    message: str

    def check(self, item: MeasureTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureTargetRequiredTitleRule:
    message: str

    def check(self, item: MeasureTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureTargetValidator:
    """Runs every rule of a measure target."""

    rules: list[MeasureTargetRule]

    def validate(self, item: MeasureTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_target_validator() -> MeasureTargetValidator:
    return MeasureTargetValidator(
        rules=[MeasureTargetDatasetIdLengthRule(max_length=86400), MeasureTargetRequiredCodeRule(message="measure target needs an entry"), MeasureTargetRequiredTitleRule(message="measure target needs an entry")],
    )


class MeasureTargetStore(Protocol):
    """Keeps measure targets by code."""

    def find(self, code: str) -> MeasureTarget | None: ...

    def save(self, item: MeasureTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureTarget]: ...


@dataclass
class MemoryMeasureTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureTarget]
    order: list[str]

    def find(self, code: str) -> MeasureTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureTarget) -> None:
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

    def list(self) -> list[MeasureTarget]:
        out: list[MeasureTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_target_store() -> MeasureTargetStore:
    return MemoryMeasureTargetStore(items={}, order=[])


@dataclass
class CachedMeasureTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureTargetStore
    entries: dict[str, MeasureTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureTarget]:
        return self.inner.list()


def new_cached_measure_target_store(inner: MemoryMeasureTargetStore, ttl: int, clock: Clock) -> MeasureTargetStore:
    return CachedMeasureTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureTargetQuery:
    """Selects measure targets. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureTarget]) -> list[MeasureTarget]:
        matched: list[MeasureTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_targets(store: MeasureTargetStore, query: MeasureTargetQuery) -> list[MeasureTarget]:
    return query.apply(store.list())


@dataclass
class MeasureTargetView:
    """How screens and exports show a measure target."""

    code: str
    title: str
    locale: str
    threshold: str
    dataset_id: str
    drift: str
    quantity: str
    status_label: str


def to_measure_target_view(item: MeasureTarget) -> MeasureTargetView:
    return MeasureTargetView(
        code=item.code,
        title=truncate(item.title, 40),
        locale=truncate(item.locale, 120),
        threshold=format(item.threshold, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        drift=format(item.drift, ".2f"),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_measure_target_views(items: list[MeasureTarget]) -> list[MeasureTargetView]:
    views: list[MeasureTargetView] = []
    for item in items:
        views.append(to_measure_target_view(item))
    return views


def sum_measure_target_view(view: MeasureTargetView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_drift = float(view.drift)
    parsed_quantity = int(view.quantity)
    return parsed_threshold + parsed_drift + float(parsed_quantity)


@dataclass
class MeasureTargetReport:
    """Totals of measure targets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_measure_target_report(title: str, items: list[MeasureTarget], clock: Clock) -> MeasureTargetReport:
    groups: dict[str, list[MeasureTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return MeasureTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureTargetService:
    """Moves measure targets through their life cycle and keeps a journal of what it did."""

    store: MeasureTargetStore
    validator: MeasureTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure target {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_measure_target_service(store: MeasureTargetStore, clock: Clock) -> MeasureTargetService:
    return MeasureTargetService(store=store, validator=default_measure_target_validator(), clock=clock, journal=[])


def measure_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97843.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97843.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_measure_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_measure_proposals_for_target(items: list[RollingMeasureProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_measure_targets_from_proposal(items: list[RollingMeasureProposal]) -> list[MeasureTarget]:
    out: list[MeasureTarget] = []
    for item in items:
        derived = new_measure_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_measure_target(item: MeasureTarget) -> str:
    return classify_measure_snapshot(item.adjusted_total())
