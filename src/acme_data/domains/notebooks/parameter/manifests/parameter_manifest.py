"""Parameter manifests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ParameterManifestStatus(StrEnum):
    """Where a parameter manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterManifest:
    """The record of a parameter manifest and its current status."""

    code: str
    label: str
    segment: str
    partition: str
    minimum: float
    status: ParameterManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterManifestStatus) -> bool:
        match self.status:
            case ParameterManifestStatus.NEW:
                match next_:
                    case ParameterManifestStatus.DONE | ParameterManifestStatus.FAILED:
                        return True
                return False
            case ParameterManifestStatus.QUEUED:
                return next_ == ParameterManifestStatus.DONE
            case ParameterManifestStatus.RUNNING:
                return next_ == ParameterManifestStatus.DONE or next_ == ParameterManifestStatus.FAILED
            case ParameterManifestStatus.DONE:
                match next_:
                    case ParameterManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'parameter manifest'} {self.code}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> ParameterManifest:
        return ParameterManifest(
            code=self.code,
            label=self.label,
            segment=self.segment,
            partition=self.partition,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_parameter_manifest(code: str, label: str) -> ParameterManifest:
    """Starts a parameter manifest in status new."""
    return ParameterManifest(
        code=code,
        label=label,
        segment="",
        partition="",
        minimum=0.0,
        status=ParameterManifestStatus.NEW,
    )


class ParameterManifestRule(Protocol):
    """A rule a parameter manifest must pass. Check returns its problems, or none."""

    def check(self, item: ParameterManifest) -> list[str]: ...


@dataclass
class ParameterManifestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ParameterManifest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterManifestSegmentLengthRule:
    max_length: int

    def check(self, item: ParameterManifest) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterManifestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ParameterManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class ParameterManifestRequiredLabelRule:
    message: str

    def check(self, item: ParameterManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterManifestCodePrefixRule:
    prefix: str

    def check(self, item: ParameterManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterManifestCodeLengthRule:
    max_length: int

    def check(self, item: ParameterManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterManifestValidator:
    """Runs every rule of a parameter manifest."""

    rules: list[ParameterManifestRule]

    def validate(self, item: ParameterManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_manifest_validator() -> ParameterManifestValidator:
    return ParameterManifestValidator(
        rules=[ParameterManifestMinimumRangeRule(min=4.8, max=1836.7), ParameterManifestSegmentLengthRule(max_length=1000), ParameterManifestAllowedLabelRule(allowed=[]), ParameterManifestRequiredLabelRule(message="parameter manifest needs an entry"), ParameterManifestCodePrefixRule(prefix="OPS"), ParameterManifestCodeLengthRule(max_length=32)],
    )


class ParameterManifestStore(Protocol):
    """Keeps parameter manifests by code."""

    def find(self, code: str) -> ParameterManifest | None: ...

    def save(self, item: ParameterManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterManifest]: ...


@dataclass
class MemoryParameterManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterManifest]
    order: list[str]

    def find(self, code: str) -> ParameterManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterManifest) -> None:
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

    def list(self) -> list[ParameterManifest]:
        out: list[ParameterManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_manifest_store() -> ParameterManifestStore:
    return MemoryParameterManifestStore(items={}, order=[])


@dataclass
class CachedParameterManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterManifestStore
    entries: dict[str, ParameterManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterManifest]:
        return self.inner.list()


def new_cached_parameter_manifest_store(
    inner: MemoryParameterManifestStore,
    ttl: int,
    clock: Clock,
) -> ParameterManifestStore:
    return CachedParameterManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterManifestQuery:
    """Selects parameter manifests. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterManifest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterManifest]) -> list[ParameterManifest]:
        matched: list[ParameterManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_manifests(
    store: ParameterManifestStore,
    query: ParameterManifestQuery,
) -> list[ParameterManifest]:
    return query.apply(store.list())


@dataclass
class ParameterManifestView:
    """How screens and exports show a parameter manifest."""

    code_text: str
    label: str
    segment_text: str
    partition: str
    minimum: str
    status_label: str


def to_parameter_manifest_view(item: ParameterManifest) -> ParameterManifestView:
    return ParameterManifestView(
        code_text=truncate(item.code, 80),
        label=item.label,
        segment_text=item.segment,
        partition=item.partition,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_manifest_views(items: list[ParameterManifest]) -> list[ParameterManifestView]:
    views: list[ParameterManifestView] = []
    for item in items:
        views.append(to_parameter_manifest_view(item))
    return views


def sum_parameter_manifest_view(view: ParameterManifestView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


@dataclass
class ParameterManifestManager:
    """Moves parameter manifests through their life cycle and keeps a journal of what it did."""

    store: ParameterManifestStore
    validator: ParameterManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_parameter_manifest_manager(store: ParameterManifestStore, clock: Clock) -> ParameterManifestManager:
    return ParameterManifestManager(
        store=store,
        validator=default_parameter_manifest_validator(),
        clock=clock,
        journal=[],
    )


def probe_parameter_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_parameter_manifest_code(code: str) -> str:
    """Puts a parameter manifest code in its canonical PM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PM-"):
        return clean
    return f"PM-{clean.replace(' ', '-')}"
