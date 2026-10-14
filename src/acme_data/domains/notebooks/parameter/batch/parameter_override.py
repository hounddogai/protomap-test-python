"""Parameter overrides: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ParameterOverrideStatus(StrEnum):
    """Where a parameter override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterOverride:
    """One parameter override, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    feature_name: str
    drift: float
    margin: float
    budget: float
    status: ParameterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterOverrideStatus) -> bool:
        match self.status:
            case ParameterOverrideStatus.NEW:
                match next_:
                    case ParameterOverrideStatus.QUEUED:
                        return True
                return False
            case ParameterOverrideStatus.QUEUED:
                match next_:
                    case ParameterOverrideStatus.DONE | ParameterOverrideStatus.FAILED:
                        return True
                return False
            case ParameterOverrideStatus.RUNNING:
                match next_:
                    case ParameterOverrideStatus.DONE | ParameterOverrideStatus.FAILED:
                        return True
                return False
            case ParameterOverrideStatus.DONE:
                match next_:
                    case ParameterOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(self.drift + float(self.sequence), 2)

    def copy(self) -> ParameterOverride:
        return ParameterOverride(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            feature_name=self.feature_name,
            drift=self.drift,
            margin=self.margin,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_override(code: str, name: str) -> ParameterOverride:
    """Starts a parameter override in status new."""
    return ParameterOverride(
        code=code,
        name=name,
        sequence=0,
        feature_name="",
        drift=0.0,
        margin=0.0,
        budget=0.0,
        status=ParameterOverrideStatus.NEW,
    )


class ParameterOverrideRule(Protocol):
    """A rule a parameter override must pass. Check returns its problems, or none."""

    def check(self, item: ParameterOverride) -> list[str]: ...


@dataclass
class ParameterOverrideFeatureNameLengthRule:
    max_length: int

    def check(self, item: ParameterOverride) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ParameterOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ParameterOverrideRequiredNameRule:
    message: str

    def check(self, item: ParameterOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterOverrideSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ParameterOverride) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ParameterOverrideValidator:
    """Runs every rule of a parameter override."""

    rules: list[ParameterOverrideRule]

    def validate(self, item: ParameterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_override_validator() -> ParameterOverrideValidator:
    return ParameterOverrideValidator(
        rules=[ParameterOverrideFeatureNameLengthRule(max_length=16), ParameterOverrideAllowedCodeRule(allowed=[]), ParameterOverrideRequiredNameRule(message="parameter override needs an entry"), ParameterOverrideSequenceRangeRule(min=16, max=86400)],
    )


class ParameterOverrideStore(Protocol):
    """Keeps parameter overrides by code."""

    def find(self, code: str) -> ParameterOverride | None: ...

    def save(self, item: ParameterOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterOverride]: ...


@dataclass
class MemoryParameterOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterOverride]
    order: list[str]

    def find(self, code: str) -> ParameterOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterOverride) -> None:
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

    def list(self) -> list[ParameterOverride]:
        out: list[ParameterOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_override_store() -> ParameterOverrideStore:
    return MemoryParameterOverrideStore(items={}, order=[])


@dataclass
class CachedParameterOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterOverrideStore
    entries: dict[str, ParameterOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterOverride]:
        return self.inner.list()


def new_cached_parameter_override_store(
    inner: MemoryParameterOverrideStore,
    ttl: int,
    clock: Clock,
) -> ParameterOverrideStore:
    return CachedParameterOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterOverrideQuery:
    """Selects parameter overrides. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterOverride]) -> list[ParameterOverride]:
        matched: list[ParameterOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_overrides(
    store: ParameterOverrideStore,
    query: ParameterOverrideQuery,
) -> list[ParameterOverride]:
    return query.apply(store.list())


@dataclass
class ParameterOverrideView:
    """How screens and exports show a parameter override."""

    code: str
    name_text: str
    sequence: str
    feature_name: str
    drift: str
    margin: str
    budget: str
    status_label: str


def to_parameter_override_view(item: ParameterOverride) -> ParameterOverrideView:
    return ParameterOverrideView(
        code=truncate(item.code, 64),
        name_text=item.name,
        sequence=str(item.sequence),
        feature_name=truncate(item.feature_name, 120),
        drift=format(item.drift, ".2f"),
        margin=format(item.margin, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_override_views(items: list[ParameterOverride]) -> list[ParameterOverrideView]:
    views: list[ParameterOverrideView] = []
    for item in items:
        views.append(to_parameter_override_view(item))
    return views


def sum_parameter_override_view(view: ParameterOverrideView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_drift = float(view.drift)
    parsed_margin = float(view.margin)
    return float(parsed_sequence) + parsed_drift + parsed_margin


def probe_parameter_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def parameter_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15895.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15895.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_parameter_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
