"""Idle cluster ledgers: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterLedgerStatus(StrEnum):
    """Where a idle cluster ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IdleClusterLedger:
    """A idle cluster ledger. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    ceiling: float
    category: str
    status: IdleClusterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IdleClusterLedgerStatus) -> bool:
        match self.status:
            case IdleClusterLedgerStatus.PROPOSED:
                match next_:
                    case IdleClusterLedgerStatus.REJECTED:
                        return True
                return False
            case IdleClusterLedgerStatus.APPROVED:
                return next_ == IdleClusterLedgerStatus.REJECTED or next_ == IdleClusterLedgerStatus.WITHDRAWN
            case IdleClusterLedgerStatus.REJECTED:
                return next_ == IdleClusterLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: IdleClusterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.schema_version) + self.ceiling, 2)

    def copy(self) -> IdleClusterLedger:
        return IdleClusterLedger(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_idle_cluster_ledger(code: str, label: str) -> IdleClusterLedger:
    """Starts a idle cluster ledger in status proposed."""
    return IdleClusterLedger(
        code=code,
        label=label,
        schema_version=0,
        ceiling=0.0,
        category="",
        status=IdleClusterLedgerStatus.PROPOSED,
    )


class IdleClusterLedgerRule(Protocol):
    """A rule a idle cluster ledger must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterLedger) -> list[str]: ...


@dataclass
class IdleClusterLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: IdleClusterLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class IdleClusterLedgerCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterLedgerCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterLedgerValidator:
    """Runs every rule of a idle cluster ledger."""

    rules: list[IdleClusterLedgerRule]

    def validate(self, item: IdleClusterLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_ledger_validator() -> IdleClusterLedgerValidator:
    return IdleClusterLedgerValidator(
        rules=[IdleClusterLedgerAllowedLabelRule(allowed=["batched", "default", "default"]), IdleClusterLedgerCodePrefixRule(prefix="ACM"), IdleClusterLedgerCodeLengthRule(max_length=1000)],
    )


class IdleClusterLedgerStore(Protocol):
    """Keeps idle cluster ledgers by code."""

    def find(self, code: str) -> IdleClusterLedger | None: ...

    def save(self, item: IdleClusterLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterLedger]: ...


@dataclass
class MemoryIdleClusterLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterLedger]
    order: list[str]

    def find(self, code: str) -> IdleClusterLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterLedger) -> None:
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

    def list(self) -> list[IdleClusterLedger]:
        out: list[IdleClusterLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_ledger_store() -> IdleClusterLedgerStore:
    return MemoryIdleClusterLedgerStore(items={}, order=[])


@dataclass
class CachedIdleClusterLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterLedgerStore
    entries: dict[str, IdleClusterLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterLedger]:
        return self.inner.list()


def new_cached_idle_cluster_ledger_store(
    inner: MemoryIdleClusterLedgerStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterLedgerStore:
    return CachedIdleClusterLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterLedgerQuery:
    """Selects idle cluster ledgers. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterLedger]) -> list[IdleClusterLedger]:
        matched: list[IdleClusterLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_ledgers(
    store: IdleClusterLedgerStore,
    query: IdleClusterLedgerQuery,
) -> list[IdleClusterLedger]:
    return query.apply(store.list())


class IdleClusterLedgerModifier(Protocol):
    """One step of the idle cluster ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterLedger, value: float) -> float: ...


@dataclass
class CapIdleClusterLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentIdleClusterLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingIdleClusterLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumIdleClusterLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IdleClusterLedgerSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: IdleClusterLedger, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class IdleClusterLedgerEngine:
    """Runs the idle cluster ledger steps in order and keeps a trace of each."""

    steps: list[IdleClusterLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterLedger) -> float:
        current = item.adjusted_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_ledger_engine() -> IdleClusterLedgerEngine:
    return IdleClusterLedgerEngine(
        steps=[CapIdleClusterLedgerAdjuster(cap=6125.0), PercentIdleClusterLedgerAdjuster(percent=20.3), RoundingIdleClusterLedgerAdjuster(step=0.5), MinimumIdleClusterLedgerAdjuster(minimum=14.2), IdleClusterLedgerSchemaVersionOffsetAdjuster(weight=1.34)],
        trace=[],
        floor=0.7,
        ceiling=31304.3,
    )


@dataclass
class IdleClusterLedgerView:
    """How screens and exports show a idle cluster ledger."""

    code: str
    label_text: str
    schema_version_text: str
    ceiling: str
    category_text: str
    status_label: str


def to_idle_cluster_ledger_view(item: IdleClusterLedger) -> IdleClusterLedgerView:
    return IdleClusterLedgerView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 64),
        schema_version_text=str(item.schema_version),
        ceiling=format(item.ceiling, ".2f"),
        category_text=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_ledger_views(items: list[IdleClusterLedger]) -> list[IdleClusterLedgerView]:
    views: list[IdleClusterLedgerView] = []
    for item in items:
        views.append(to_idle_cluster_ledger_view(item))
    return views


def sum_idle_cluster_ledger_view(view: IdleClusterLedgerView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_schema_version) + parsed_ceiling


@dataclass
class IdleClusterLedgerManager:
    """Moves idle cluster ledgers through their life cycle and keeps a journal of what it did."""

    store: IdleClusterLedgerStore
    validator: IdleClusterLedgerValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster ledger {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_idle_cluster_ledger_manager(store: IdleClusterLedgerStore, clock: Clock) -> IdleClusterLedgerManager:
    return IdleClusterLedgerManager(
        store=store,
        validator=default_idle_cluster_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_ledger_engine(),
    )


def merge_idle_cluster_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_idle_cluster_ledger_code(code: str) -> str:
    """Puts a idle cluster ledger code in its canonical ICL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICL-"):
        return clean
    return f"ICL-{clean.replace(' ', '-')}"
