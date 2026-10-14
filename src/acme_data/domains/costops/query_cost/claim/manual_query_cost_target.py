"""Manual query cost targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualQueryCostTargetStatus(StrEnum):
    """Where a manual query cost target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualQueryCostTarget:
    """A manual query cost target. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    dataset_id: str
    maximum: float
    pinned: bool
    status: ManualQueryCostTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryCostTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualQueryCostTargetStatus) -> bool:
        match self.status:
            case ManualQueryCostTargetStatus.NEW:
                return next_ == ManualQueryCostTargetStatus.QUEUED or next_ == ManualQueryCostTargetStatus.FAILED
            case ManualQueryCostTargetStatus.QUEUED:
                return next_ == ManualQueryCostTargetStatus.FAILED
            case ManualQueryCostTargetStatus.RUNNING:
                match next_:
                    case ManualQueryCostTargetStatus.DONE | ManualQueryCostTargetStatus.FAILED:
                        return True
                return False
            case ManualQueryCostTargetStatus.DONE:
                match next_:
                    case ManualQueryCostTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualQueryCostTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query cost target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ManualQueryCostTarget:
        return ManualQueryCostTarget(
            code=self.code,
            name=self.name,
            partition=self.partition,
            dataset_id=self.dataset_id,
            maximum=self.maximum,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_query_cost_target(code: str, name: str) -> ManualQueryCostTarget:
    """Starts a manual query cost target in status new."""
    return ManualQueryCostTarget(
        code=code,
        name=name,
        partition="",
        dataset_id="",
        maximum=0.0,
        pinned=False,
        status=ManualQueryCostTargetStatus.NEW,
    )


class ManualQueryCostTargetRule(Protocol):
    """A rule a manual query cost target must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryCostTarget) -> list[str]: ...


@dataclass
class ManualQueryCostTargetRequiredNameRule:
    message: str

    def check(self, item: ManualQueryCostTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostTargetRequiredPartitionRule:
    message: str

    def check(self, item: ManualQueryCostTarget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostTargetAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: ManualQueryCostTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is missing"]
        return []


@dataclass
class ManualQueryCostTargetPartitionLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostTarget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostTargetValidator:
    """Runs every rule of a manual query cost target."""

    rules: list[ManualQueryCostTargetRule]

    def validate(self, item: ManualQueryCostTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualQueryCostTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryCostTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_cost_target_validator() -> ManualQueryCostTargetValidator:
    return ManualQueryCostTargetValidator(
        rules=[ManualQueryCostTargetRequiredNameRule(message="manual query cost target needs an entry"), ManualQueryCostTargetRequiredPartitionRule(message="manual query cost target needs an entry"), ManualQueryCostTargetAllowedDatasetIdRule(allowed=["capped", "strict"]), ManualQueryCostTargetPartitionLengthRule(max_length=32)],
    )


class ManualQueryCostTargetStore(Protocol):
    """Keeps manual query cost targets by code."""

    def find(self, code: str) -> ManualQueryCostTarget | None: ...

    def save(self, item: ManualQueryCostTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryCostTarget]: ...


@dataclass
class MemoryManualQueryCostTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryCostTarget]
    order: list[str]

    def find(self, code: str) -> ManualQueryCostTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryCostTarget) -> None:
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

    def list(self) -> list[ManualQueryCostTarget]:
        out: list[ManualQueryCostTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_cost_target_store() -> ManualQueryCostTargetStore:
    return MemoryManualQueryCostTargetStore(items={}, order=[])


@dataclass
class CachedManualQueryCostTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryCostTargetStore
    entries: dict[str, ManualQueryCostTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryCostTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryCostTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryCostTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryCostTarget]:
        return self.inner.list()


def new_cached_manual_query_cost_target_store(
    inner: MemoryManualQueryCostTargetStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryCostTargetStore:
    return CachedManualQueryCostTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryCostTargetQuery:
    """Selects manual query cost targets. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryCostTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryCostTarget]) -> list[ManualQueryCostTarget]:
        matched: list[ManualQueryCostTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_cost_targets(
    store: ManualQueryCostTargetStore,
    query: ManualQueryCostTargetQuery,
) -> list[ManualQueryCostTarget]:
    return query.apply(store.list())


@dataclass
class ManualQueryCostTargetView:
    """How screens and exports show a manual query cost target."""

    code: str
    name: str
    partition: str
    dataset_id_text: str
    maximum: str
    pinned: str
    status_label: str


def to_manual_query_cost_target_view(item: ManualQueryCostTarget) -> ManualQueryCostTargetView:
    return ManualQueryCostTargetView(
        code=truncate(item.code, 120),
        name=item.name,
        partition=truncate(item.partition, 40),
        dataset_id_text=item.dataset_id,
        maximum=format(item.maximum, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_query_cost_target_views(items: list[ManualQueryCostTarget]) -> list[ManualQueryCostTargetView]:
    views: list[ManualQueryCostTargetView] = []
    for item in items:
        views.append(to_manual_query_cost_target_view(item))
    return views


def sum_manual_query_cost_target_view(view: ManualQueryCostTargetView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


@dataclass
class ManualQueryCostTargetReport:
    """Totals of manual query cost targets by name."""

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


def build_manual_query_cost_target_report(
    title: str,
    items: list[ManualQueryCostTarget],
    clock: Clock,
) -> ManualQueryCostTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualQueryCostTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualQueryCostTargetCoordinator:
    """Moves manual query cost targets through their life cycle and keeps a journal of what it did."""

    store: ManualQueryCostTargetStore
    validator: ManualQueryCostTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQueryCostTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQueryCostTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_query_cost_target_coordinator(
    store: ManualQueryCostTargetStore,
    clock: Clock,
) -> ManualQueryCostTargetCoordinator:
    return ManualQueryCostTargetCoordinator(
        store=store,
        validator=default_manual_query_cost_target_validator(),
        clock=clock,
        journal=[],
    )


def manual_query_cost_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_manual_query_cost_target_code(code: str) -> str:
    """Puts a manual query cost target code in its canonical MQCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQCT-"):
        return clean
    return f"MQCT-{clean.replace(' ', '-')}"


def manual_query_cost_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
