"""Weighted idle cluster mappings: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedIdleClusterMappingStatus(StrEnum):
    """Where a weighted idle cluster mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedIdleClusterMapping:
    """A weighted idle cluster mapping as the idle cluster team keeps it."""

    code: str
    label: str
    limit: int
    sequence: int
    model_id: str
    status: WeightedIdleClusterMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIdleClusterMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedIdleClusterMappingStatus) -> bool:
        match self.status:
            case WeightedIdleClusterMappingStatus.IDLE:
                match next_:
                    case WeightedIdleClusterMappingStatus.WARMING | WeightedIdleClusterMappingStatus.DRAINING:
                        return True
                return False
            case WeightedIdleClusterMappingStatus.WARMING:
                match next_:
                    case WeightedIdleClusterMappingStatus.DRAINING:
                        return True
                return False
            case WeightedIdleClusterMappingStatus.READY:
                match next_:
                    case WeightedIdleClusterMappingStatus.DRAINING:
                        return True
                return False
            case WeightedIdleClusterMappingStatus.DRAINING:
                return next_ == WeightedIdleClusterMappingStatus.STOPPED
        return False

    def move_to(self, next_: WeightedIdleClusterMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted idle cluster mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.sequence) - float(self.limit), 2)

    def copy(self) -> WeightedIdleClusterMapping:
        return WeightedIdleClusterMapping(
            code=self.code,
            label=self.label,
            limit=self.limit,
            sequence=self.sequence,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_idle_cluster_mapping(code: str, label: str) -> WeightedIdleClusterMapping:
    """Starts a weighted idle cluster mapping in status idle."""
    return WeightedIdleClusterMapping(
        code=code,
        label=label,
        limit=0,
        sequence=0,
        model_id="",
        status=WeightedIdleClusterMappingStatus.IDLE,
    )


class WeightedIdleClusterMappingRule(Protocol):
    """A rule a weighted idle cluster mapping must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIdleClusterMapping) -> list[str]: ...


@dataclass
class WeightedIdleClusterMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: WeightedIdleClusterMapping) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class WeightedIdleClusterMappingCodeLengthRule:
    max_length: int

    def check(self, item: WeightedIdleClusterMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIdleClusterMappingRequiredModelIdRule:
    message: str

    def check(self, item: WeightedIdleClusterMapping) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedIdleClusterMappingLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedIdleClusterMapping) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedIdleClusterMappingModelIdLengthRule:
    max_length: int

    def check(self, item: WeightedIdleClusterMapping) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIdleClusterMappingValidator:
    """Runs every rule of a weighted idle cluster mapping."""

    rules: list[WeightedIdleClusterMappingRule]

    def validate(self, item: WeightedIdleClusterMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedIdleClusterMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIdleClusterMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_idle_cluster_mapping_validator() -> WeightedIdleClusterMappingValidator:
    return WeightedIdleClusterMappingValidator(
        rules=[WeightedIdleClusterMappingSequenceRangeRule(min=32, max=1000), WeightedIdleClusterMappingCodeLengthRule(max_length=1000), WeightedIdleClusterMappingRequiredModelIdRule(message="weighted idle cluster mapping needs a value"), WeightedIdleClusterMappingLimitRangeRule(min=32, max=1000), WeightedIdleClusterMappingModelIdLengthRule(max_length=80)],
    )


class WeightedIdleClusterMappingStore(Protocol):
    """Keeps weighted idle cluster mappings by code."""

    def find(self, code: str) -> WeightedIdleClusterMapping | None: ...

    def save(self, item: WeightedIdleClusterMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIdleClusterMapping]: ...


@dataclass
class MemoryWeightedIdleClusterMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIdleClusterMapping]
    order: list[str]

    def find(self, code: str) -> WeightedIdleClusterMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIdleClusterMapping) -> None:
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

    def list(self) -> list[WeightedIdleClusterMapping]:
        out: list[WeightedIdleClusterMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_idle_cluster_mapping_store() -> WeightedIdleClusterMappingStore:
    return MemoryWeightedIdleClusterMappingStore(items={}, order=[])


@dataclass
class CachedWeightedIdleClusterMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIdleClusterMappingStore
    entries: dict[str, WeightedIdleClusterMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIdleClusterMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIdleClusterMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIdleClusterMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIdleClusterMapping]:
        return self.inner.list()


def new_cached_weighted_idle_cluster_mapping_store(
    inner: MemoryWeightedIdleClusterMappingStore,
    ttl: int,
    clock: Clock,
) -> WeightedIdleClusterMappingStore:
    return CachedWeightedIdleClusterMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIdleClusterMappingQuery:
    """Selects weighted idle cluster mappings. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIdleClusterMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIdleClusterMapping]) -> list[WeightedIdleClusterMapping]:
        matched: list[WeightedIdleClusterMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_idle_cluster_mappings(
    store: WeightedIdleClusterMappingStore,
    query: WeightedIdleClusterMappingQuery,
) -> list[WeightedIdleClusterMapping]:
    return query.apply(store.list())


@dataclass
class WeightedIdleClusterMappingView:
    """How screens and exports show a weighted idle cluster mapping."""

    code_text: str
    label_text: str
    limit_text: str
    sequence: str
    model_id: str
    status_label: str


def to_weighted_idle_cluster_mapping_view(item: WeightedIdleClusterMapping) -> WeightedIdleClusterMappingView:
    return WeightedIdleClusterMappingView(
        code_text=item.code,
        label_text=item.label,
        limit_text=str(item.limit),
        sequence=str(item.sequence),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_idle_cluster_mapping_views(
    items: list[WeightedIdleClusterMapping],
) -> list[WeightedIdleClusterMappingView]:
    views: list[WeightedIdleClusterMappingView] = []
    for item in items:
        views.append(to_weighted_idle_cluster_mapping_view(item))
    return views


def sum_weighted_idle_cluster_mapping_view(view: WeightedIdleClusterMappingView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_sequence = int(view.sequence)
    return float(parsed_limit) + float(parsed_sequence)


@dataclass
class WeightedIdleClusterMappingDesk:
    """Moves weighted idle cluster mappings through their life cycle and keeps a journal of what it did."""

    store: WeightedIdleClusterMappingStore
    validator: WeightedIdleClusterMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedIdleClusterMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedIdleClusterMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_weighted_idle_cluster_mapping_desk(
    store: WeightedIdleClusterMappingStore,
    clock: Clock,
) -> WeightedIdleClusterMappingDesk:
    return WeightedIdleClusterMappingDesk(
        store=store,
        validator=default_weighted_idle_cluster_mapping_validator(),
        clock=clock,
        journal=[],
    )


def weighted_idle_cluster_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46068.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46068.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_idle_cluster_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_idle_cluster_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-idle-cluster-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_weighted_idle_cluster_mapping(score: float) -> str:
    """Names the band a weighted idle cluster mapping score falls in."""
    if score < 42.5:
        return "minimal"
    if score < 88.7:
        return "medium"
    if score < 91.8:
        return "elevated"
    if score < 96.4:
        return "critical"
    return "high"
