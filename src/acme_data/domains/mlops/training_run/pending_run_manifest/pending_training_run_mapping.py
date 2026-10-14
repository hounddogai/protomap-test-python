"""Pending training run mappings: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingTrainingRunMappingStatus(StrEnum):
    """Where a pending training run mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingTrainingRunMapping:
    """A pending training run mapping as the training run team keeps it."""

    code: str
    label: str
    duration_minutes: int
    row_count: int
    margin: float
    timezone: str
    null_ratio: float
    status: PendingTrainingRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTrainingRunMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingTrainingRunMappingStatus) -> bool:
        match self.status:
            case PendingTrainingRunMappingStatus.REQUESTED:
                match next_:
                    case PendingTrainingRunMappingStatus.REVOKED | PendingTrainingRunMappingStatus.EXPIRED:
                        return True
                return False
            case PendingTrainingRunMappingStatus.GRANTED:
                return next_ == PendingTrainingRunMappingStatus.REVOKED or next_ == PendingTrainingRunMappingStatus.EXPIRED
            case PendingTrainingRunMappingStatus.REVOKED:
                return next_ == PendingTrainingRunMappingStatus.EXPIRED
        return False

    def move_to(self, next_: PendingTrainingRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending training run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending training run mapping'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.margin + float(self.duration_minutes), 2)

    def copy(self) -> PendingTrainingRunMapping:
        return PendingTrainingRunMapping(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            margin=self.margin,
            timezone=self.timezone,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_training_run_mapping(code: str, label: str) -> PendingTrainingRunMapping:
    """Starts a pending training run mapping in status requested."""
    return PendingTrainingRunMapping(
        code=code,
        label=label,
        duration_minutes=0,
        row_count=0,
        margin=0.0,
        timezone="",
        null_ratio=0.0,
        status=PendingTrainingRunMappingStatus.REQUESTED,
    )


class PendingTrainingRunMappingRule(Protocol):
    """A rule a pending training run mapping must pass. Check returns its problems, or none."""

    def check(self, item: PendingTrainingRunMapping) -> list[str]: ...


@dataclass
class PendingTrainingRunMappingDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PendingTrainingRunMapping) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class PendingTrainingRunMappingRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PendingTrainingRunMapping) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PendingTrainingRunMappingTimezoneLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunMapping) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunMappingCodeLengthRule:
    max_length: int

    def check(self, item: PendingTrainingRunMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTrainingRunMappingRequiredCodeRule:
    message: str

    def check(self, item: PendingTrainingRunMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTrainingRunMappingValidator:
    """Runs every rule of a pending training run mapping."""

    rules: list[PendingTrainingRunMappingRule]

    def validate(self, item: PendingTrainingRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingTrainingRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTrainingRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_training_run_mapping_validator() -> PendingTrainingRunMappingValidator:
    return PendingTrainingRunMappingValidator(
        rules=[PendingTrainingRunMappingDurationMinutesRangeRule(min=16, max=80), PendingTrainingRunMappingRowCountRangeRule(min=32, max=3600), PendingTrainingRunMappingTimezoneLengthRule(max_length=3600), PendingTrainingRunMappingCodeLengthRule(max_length=80), PendingTrainingRunMappingRequiredCodeRule(message="pending training run mapping needs a value")],
    )


class PendingTrainingRunMappingStore(Protocol):
    """Keeps pending training run mappings by code."""

    def find(self, code: str) -> PendingTrainingRunMapping | None: ...

    def save(self, item: PendingTrainingRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTrainingRunMapping]: ...


@dataclass
class MemoryPendingTrainingRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTrainingRunMapping]
    order: list[str]

    def find(self, code: str) -> PendingTrainingRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTrainingRunMapping) -> None:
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

    def list(self) -> list[PendingTrainingRunMapping]:
        out: list[PendingTrainingRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_training_run_mapping_store() -> PendingTrainingRunMappingStore:
    return MemoryPendingTrainingRunMappingStore(items={}, order=[])


@dataclass
class CachedPendingTrainingRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTrainingRunMappingStore
    entries: dict[str, PendingTrainingRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTrainingRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTrainingRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTrainingRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTrainingRunMapping]:
        return self.inner.list()


def new_cached_pending_training_run_mapping_store(
    inner: MemoryPendingTrainingRunMappingStore,
    ttl: int,
    clock: Clock,
) -> PendingTrainingRunMappingStore:
    return CachedPendingTrainingRunMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTrainingRunMappingQuery:
    """Selects pending training run mappings. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTrainingRunMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTrainingRunMapping]) -> list[PendingTrainingRunMapping]:
        matched: list[PendingTrainingRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_training_run_mappings(
    store: PendingTrainingRunMappingStore,
    query: PendingTrainingRunMappingQuery,
) -> list[PendingTrainingRunMapping]:
    return query.apply(store.list())


@dataclass
class PendingTrainingRunMappingView:
    """How screens and exports show a pending training run mapping."""

    code: str
    label: str
    duration_minutes_text: str
    row_count: str
    margin: str
    timezone: str
    null_ratio: str
    status_label: str


def to_pending_training_run_mapping_view(item: PendingTrainingRunMapping) -> PendingTrainingRunMappingView:
    return PendingTrainingRunMappingView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 80),
        duration_minutes_text=str(item.duration_minutes),
        row_count=str(item.row_count),
        margin=format(item.margin, ".2f"),
        timezone=truncate(item.timezone, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_training_run_mapping_views(
    items: list[PendingTrainingRunMapping],
) -> list[PendingTrainingRunMappingView]:
    views: list[PendingTrainingRunMappingView] = []
    for item in items:
        views.append(to_pending_training_run_mapping_view(item))
    return views


def sum_pending_training_run_mapping_view(view: PendingTrainingRunMappingView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_row_count = int(view.row_count)
    parsed_margin = float(view.margin)
    return float(parsed_duration_minutes) + float(parsed_row_count) + parsed_margin


@dataclass
class PendingTrainingRunMappingReport:
    """Totals of pending training run mappings by label."""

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


def build_pending_training_run_mapping_report(
    title: str,
    items: list[PendingTrainingRunMapping],
    clock: Clock,
) -> PendingTrainingRunMappingReport:
    groups: dict[str, list[PendingTrainingRunMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingTrainingRunMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return PendingTrainingRunMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingTrainingRunMappingManager:
    """Moves pending training run mappings through their life cycle and keeps a journal of what it did."""

    store: PendingTrainingRunMappingStore
    validator: PendingTrainingRunMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingTrainingRunMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending training run mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingTrainingRunMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_pending_training_run_mapping_manager(
    store: PendingTrainingRunMappingStore,
    clock: Clock,
) -> PendingTrainingRunMappingManager:
    return PendingTrainingRunMappingManager(
        store=store,
        validator=default_pending_training_run_mapping_validator(),
        clock=clock,
        journal=[],
    )


def merge_pending_training_run_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_training_run_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18141.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18141.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_pending_training_run_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-training-run-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_training_run_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
