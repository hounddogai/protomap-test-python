"""Rolling measure thresholds: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rule.join_path_exception import join_path_exception_bucket
from acme_data.domains.semantic.join_path.rule.join_path_rule import JoinPathRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollingMeasureThresholdStatus(StrEnum):
    """Where a rolling measure threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingMeasureThreshold:
    """A rolling measure threshold. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    drift: float
    discount: float
    revision: int
    status: RollingMeasureThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureThresholdStatus) -> bool:
        match self.status:
            case RollingMeasureThresholdStatus.PLANNED:
                match next_:
                    case RollingMeasureThresholdStatus.CANCELLED:
                        return True
                return False
            case RollingMeasureThresholdStatus.SCHEDULED:
                match next_:
                    case RollingMeasureThresholdStatus.IN_PROGRESS | RollingMeasureThresholdStatus.CANCELLED:
                        return True
                return False
            case RollingMeasureThresholdStatus.IN_PROGRESS:
                match next_:
                    case RollingMeasureThresholdStatus.COMPLETED | RollingMeasureThresholdStatus.CANCELLED:
                        return True
                return False
            case RollingMeasureThresholdStatus.COMPLETED:
                match next_:
                    case RollingMeasureThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMeasureThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.drift * float(self.revision), 2)

    def copy(self) -> RollingMeasureThreshold:
        return RollingMeasureThreshold(
            code=self.code,
            name=self.name,
            approved=self.approved,
            drift=self.drift,
            discount=self.discount,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_measure_threshold(code: str, name: str) -> RollingMeasureThreshold:
    """Starts a rolling measure threshold in status planned."""
    return RollingMeasureThreshold(
        code=code,
        name=name,
        approved=False,
        drift=0.0,
        discount=0.0,
        revision=0,
        status=RollingMeasureThresholdStatus.PLANNED,
    )


class RollingMeasureThresholdRule(Protocol):
    """A rule a rolling measure threshold must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasureThreshold) -> list[str]: ...


@dataclass
class RollingMeasureThresholdAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingMeasureThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class RollingMeasureThresholdRequiredNameRule:
    message: str

    def check(self, item: RollingMeasureThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMeasureThresholdRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingMeasureThreshold) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class RollingMeasureThresholdDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingMeasureThreshold) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RollingMeasureThresholdValidator:
    """Runs every rule of a rolling measure threshold."""

    rules: list[RollingMeasureThresholdRule]

    def validate(self, item: RollingMeasureThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMeasureThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasureThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_threshold_validator() -> RollingMeasureThresholdValidator:
    return RollingMeasureThresholdValidator(
        rules=[RollingMeasureThresholdAllowedNameRule(allowed=["strict", "weighted", "adaptive"]), RollingMeasureThresholdRequiredNameRule(message="rolling measure threshold needs a value"), RollingMeasureThresholdRevisionRangeRule(min=255, max=1000), RollingMeasureThresholdDriftRangeRule(min=1.1, max=3429.0)],
    )


class RollingMeasureThresholdStore(Protocol):
    """Keeps rolling measure thresholds by code."""

    def find(self, code: str) -> RollingMeasureThreshold | None: ...

    def save(self, item: RollingMeasureThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMeasureThreshold]: ...


@dataclass
class MemoryRollingMeasureThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMeasureThreshold]
    order: list[str]

    def find(self, code: str) -> RollingMeasureThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMeasureThreshold) -> None:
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

    def list(self) -> list[RollingMeasureThreshold]:
        out: list[RollingMeasureThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_measure_threshold_store() -> RollingMeasureThresholdStore:
    return MemoryRollingMeasureThresholdStore(items={}, order=[])


@dataclass
class CachedRollingMeasureThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMeasureThresholdStore
    entries: dict[str, RollingMeasureThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMeasureThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMeasureThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMeasureThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMeasureThreshold]:
        return self.inner.list()


def new_cached_rolling_measure_threshold_store(
    inner: MemoryRollingMeasureThresholdStore,
    ttl: int,
    clock: Clock,
) -> RollingMeasureThresholdStore:
    return CachedRollingMeasureThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMeasureThresholdQuery:
    """Selects rolling measure thresholds. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMeasureThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMeasureThreshold]) -> list[RollingMeasureThreshold]:
        matched: list[RollingMeasureThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_measure_thresholds(
    store: RollingMeasureThresholdStore,
    query: RollingMeasureThresholdQuery,
) -> list[RollingMeasureThreshold]:
    return query.apply(store.list())


@dataclass
class RollingMeasureThresholdView:
    """How screens and exports show a rolling measure threshold."""

    code_text: str
    name_text: str
    approved: str
    drift: str
    discount: str
    revision: str
    status_label: str


def to_rolling_measure_threshold_view(item: RollingMeasureThreshold) -> RollingMeasureThresholdView:
    return RollingMeasureThresholdView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        approved=f"{item.approved}",
        drift=format(item.drift, ".2f"),
        discount=format(item.discount, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_measure_threshold_views(items: list[RollingMeasureThreshold]) -> list[RollingMeasureThresholdView]:
    views: list[RollingMeasureThresholdView] = []
    for item in items:
        views.append(to_rolling_measure_threshold_view(item))
    return views


def sum_rolling_measure_threshold_view(view: RollingMeasureThresholdView) -> float:
    parsed_drift = float(view.drift)
    parsed_discount = float(view.discount)
    parsed_revision = int(view.revision)
    return parsed_drift + parsed_discount + float(parsed_revision)


@dataclass
class RollingMeasureThresholdCoordinator:
    """Moves rolling measure thresholds through their life cycle and keeps a journal of what it did."""

    store: RollingMeasureThresholdStore
    validator: RollingMeasureThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMeasureThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMeasureThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_rolling_measure_threshold_coordinator(
    store: RollingMeasureThresholdStore,
    clock: Clock,
) -> RollingMeasureThresholdCoordinator:
    return RollingMeasureThresholdCoordinator(
        store=store,
        validator=default_rolling_measure_threshold_validator(),
        clock=clock,
        journal=[],
    )


def merge_rolling_measure_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_measure_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_join_path_rules_for_threshold(items: list[JoinPathRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rolling_measure_thresholds_from_rule(items: list[JoinPathRule]) -> list[RollingMeasureThreshold]:
    out: list[RollingMeasureThreshold] = []
    for item in items:
        derived = new_rolling_measure_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_rolling_measure_threshold(item: RollingMeasureThreshold) -> str:
    return join_path_exception_bucket(item.net_volume())
