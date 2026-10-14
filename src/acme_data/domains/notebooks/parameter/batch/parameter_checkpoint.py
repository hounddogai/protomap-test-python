"""Parameter checkpoints: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.review.adaptive_parameter_review import AdaptiveParameterReview
from acme_data.domains.notebooks.parameter.review.lenient_parameter_estimate import (
    lenient_parameter_estimate_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterCheckpointStatus(StrEnum):
    """Where a parameter checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterCheckpoint:
    """A parameter checkpoint as the parameter team keeps it."""

    code: str
    title: str
    quantity: int
    archived: bool
    ceiling: float
    window_days: int
    locale: str
    model_id: str
    segment: str
    notes: str
    status: ParameterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterCheckpointStatus) -> bool:
        match self.status:
            case ParameterCheckpointStatus.REQUESTED:
                return next_ == ParameterCheckpointStatus.REVOKED
            case ParameterCheckpointStatus.GRANTED:
                match next_:
                    case ParameterCheckpointStatus.EXPIRED:
                        return True
                return False
            case ParameterCheckpointStatus.REVOKED:
                return next_ == ParameterCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: ParameterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'parameter checkpoint'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.quantity) * self.ceiling, 2)

    def copy(self) -> ParameterCheckpoint:
        return ParameterCheckpoint(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            archived=self.archived,
            ceiling=self.ceiling,
            window_days=self.window_days,
            locale=self.locale,
            model_id=self.model_id,
            segment=self.segment,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_parameter_checkpoint(code: str, title: str) -> ParameterCheckpoint:
    """Starts a parameter checkpoint in status requested."""
    return ParameterCheckpoint(
        code=code,
        title=title,
        quantity=0,
        archived=False,
        ceiling=0.0,
        window_days=0,
        locale="",
        model_id="",
        segment="",
        notes="",
        status=ParameterCheckpointStatus.REQUESTED,
    )


class ParameterCheckpointRule(Protocol):
    """A rule a parameter checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ParameterCheckpoint) -> list[str]: ...


@dataclass
class ParameterCheckpointRequiredModelIdRule:
    message: str

    def check(self, item: ParameterCheckpoint) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterCheckpointLocaleLengthRule:
    max_length: int

    def check(self, item: ParameterCheckpoint) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterCheckpointCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ParameterCheckpoint) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ParameterCheckpointAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: ParameterCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is too long"]
        return []


@dataclass
class ParameterCheckpointValidator:
    """Runs every rule of a parameter checkpoint."""

    rules: list[ParameterCheckpointRule]

    def validate(self, item: ParameterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_checkpoint_validator() -> ParameterCheckpointValidator:
    return ParameterCheckpointValidator(
        rules=[ParameterCheckpointRequiredModelIdRule(message="parameter checkpoint needs this field"), ParameterCheckpointLocaleLengthRule(max_length=32), ParameterCheckpointCeilingRangeRule(min=7.5, max=3032.9), ParameterCheckpointAllowedLocaleRule(allowed=[])],
    )


class ParameterCheckpointStore(Protocol):
    """Keeps parameter checkpoints by code."""

    def find(self, code: str) -> ParameterCheckpoint | None: ...

    def save(self, item: ParameterCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterCheckpoint]: ...


@dataclass
class MemoryParameterCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterCheckpoint]
    order: list[str]

    def find(self, code: str) -> ParameterCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterCheckpoint) -> None:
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

    def list(self) -> list[ParameterCheckpoint]:
        out: list[ParameterCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_checkpoint_store() -> ParameterCheckpointStore:
    return MemoryParameterCheckpointStore(items={}, order=[])


@dataclass
class CachedParameterCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterCheckpointStore
    entries: dict[str, ParameterCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterCheckpoint]:
        return self.inner.list()


def new_cached_parameter_checkpoint_store(
    inner: MemoryParameterCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ParameterCheckpointStore:
    return CachedParameterCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterCheckpointQuery:
    """Selects parameter checkpoints. Empty fields match all."""

    locale: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterCheckpoint]) -> list[ParameterCheckpoint]:
        matched: list[ParameterCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_checkpoints(
    store: ParameterCheckpointStore,
    query: ParameterCheckpointQuery,
) -> list[ParameterCheckpoint]:
    return query.apply(store.list())


@dataclass
class ParameterCheckpointReport:
    """Totals of parameter checkpoints by locale."""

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


def build_parameter_checkpoint_report(
    title: str,
    items: list[ParameterCheckpoint],
    clock: Clock,
) -> ParameterCheckpointReport:
    groups: dict[str, list[ParameterCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ParameterCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterCheckpointService:
    """Moves parameter checkpoints through their life cycle and keeps a journal of what it did."""

    store: ParameterCheckpointStore
    validator: ParameterCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_parameter_checkpoint_service(store: ParameterCheckpointStore, clock: Clock) -> ParameterCheckpointService:
    return ParameterCheckpointService(
        store=store,
        validator=default_parameter_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def parameter_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_parameter_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_adaptive_parameter_reviews_for_checkpoint(items: list[AdaptiveParameterReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_parameter_checkpoints_from_review(items: list[AdaptiveParameterReview]) -> list[ParameterCheckpoint]:
    out: list[ParameterCheckpoint] = []
    for item in items:
        derived = new_parameter_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_parameter_checkpoint(item: ParameterCheckpoint) -> str:
    return lenient_parameter_estimate_bucket(item.net_volume())
