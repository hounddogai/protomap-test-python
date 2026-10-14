"""Regional analysis ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalAnalysisLedgerStatus(StrEnum):
    """Where a regional analysis ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalAnalysisLedger:
    """The record of a regional analysis ledger and its current status."""

    code: str
    label: str
    limit: int
    owner_team: str
    capacity: int
    column: str
    null_ratio: float
    status: RegionalAnalysisLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAnalysisLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalAnalysisLedgerStatus) -> bool:
        match self.status:
            case RegionalAnalysisLedgerStatus.IDLE:
                return next_ == RegionalAnalysisLedgerStatus.WARMING or next_ == RegionalAnalysisLedgerStatus.DRAINING
            case RegionalAnalysisLedgerStatus.WARMING:
                return next_ == RegionalAnalysisLedgerStatus.DRAINING
            case RegionalAnalysisLedgerStatus.READY:
                return next_ == RegionalAnalysisLedgerStatus.STOPPED
            case RegionalAnalysisLedgerStatus.DRAINING:
                return next_ == RegionalAnalysisLedgerStatus.STOPPED
        return False

    def move_to(self, next_: RegionalAnalysisLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional analysis ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.limit) - float(self.capacity), 2)

    def copy(self) -> RegionalAnalysisLedger:
        return RegionalAnalysisLedger(
            code=self.code,
            label=self.label,
            limit=self.limit,
            owner_team=self.owner_team,
            capacity=self.capacity,
            column=self.column,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_analysis_ledger(code: str, label: str) -> RegionalAnalysisLedger:
    """Starts a regional analysis ledger in status idle."""
    return RegionalAnalysisLedger(
        code=code,
        label=label,
        limit=0,
        owner_team="",
        capacity=0,
        column="",
        null_ratio=0.0,
        status=RegionalAnalysisLedgerStatus.IDLE,
    )


class RegionalAnalysisLedgerRule(Protocol):
    """A rule a regional analysis ledger must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAnalysisLedger) -> list[str]: ...


@dataclass
class RegionalAnalysisLedgerRequiredLabelRule:
    message: str

    def check(self, item: RegionalAnalysisLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAnalysisLedgerCodeLengthRule:
    max_length: int

    def check(self, item: RegionalAnalysisLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalAnalysisLedgerNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalAnalysisLedger) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalAnalysisLedgerCodePrefixRule:
    prefix: str

    def check(self, item: RegionalAnalysisLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalAnalysisLedgerRequiredCodeRule:
    message: str

    def check(self, item: RegionalAnalysisLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAnalysisLedgerValidator:
    """Runs every rule of a regional analysis ledger."""

    rules: list[RegionalAnalysisLedgerRule]

    def validate(self, item: RegionalAnalysisLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalAnalysisLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAnalysisLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_analysis_ledger_validator() -> RegionalAnalysisLedgerValidator:
    return RegionalAnalysisLedgerValidator(
        rules=[RegionalAnalysisLedgerRequiredLabelRule(message="regional analysis ledger needs this field"), RegionalAnalysisLedgerCodeLengthRule(max_length=80), RegionalAnalysisLedgerNullRatioRangeRule(min=2.9, max=4532.1), RegionalAnalysisLedgerCodePrefixRule(prefix="REF"), RegionalAnalysisLedgerRequiredCodeRule(message="regional analysis ledger needs a value")],
    )


class RegionalAnalysisLedgerStore(Protocol):
    """Keeps regional analysis ledgers by code."""

    def find(self, code: str) -> RegionalAnalysisLedger | None: ...

    def save(self, item: RegionalAnalysisLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAnalysisLedger]: ...


@dataclass
class MemoryRegionalAnalysisLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAnalysisLedger]
    order: list[str]

    def find(self, code: str) -> RegionalAnalysisLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAnalysisLedger) -> None:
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

    def list(self) -> list[RegionalAnalysisLedger]:
        out: list[RegionalAnalysisLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_analysis_ledger_store() -> RegionalAnalysisLedgerStore:
    return MemoryRegionalAnalysisLedgerStore(items={}, order=[])


@dataclass
class CachedRegionalAnalysisLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAnalysisLedgerStore
    entries: dict[str, RegionalAnalysisLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAnalysisLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAnalysisLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAnalysisLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAnalysisLedger]:
        return self.inner.list()


def new_cached_regional_analysis_ledger_store(
    inner: MemoryRegionalAnalysisLedgerStore,
    ttl: int,
    clock: Clock,
) -> RegionalAnalysisLedgerStore:
    return CachedRegionalAnalysisLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAnalysisLedgerQuery:
    """Selects regional analysis ledgers. Empty fields match all."""

    owner_team: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAnalysisLedger) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAnalysisLedger]) -> list[RegionalAnalysisLedger]:
        matched: list[RegionalAnalysisLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_analysis_ledgers(
    store: RegionalAnalysisLedgerStore,
    query: RegionalAnalysisLedgerQuery,
) -> list[RegionalAnalysisLedger]:
    return query.apply(store.list())


@dataclass
class RegionalAnalysisLedgerView:
    """How screens and exports show a regional analysis ledger."""

    code: str
    label: str
    limit: str
    owner_team: str
    capacity: str
    column: str
    null_ratio: str
    status_label: str


def to_regional_analysis_ledger_view(item: RegionalAnalysisLedger) -> RegionalAnalysisLedgerView:
    return RegionalAnalysisLedgerView(
        code=truncate(item.code, 64),
        label=item.label,
        limit=str(item.limit),
        owner_team=item.owner_team,
        capacity=str(item.capacity),
        column=item.column,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_analysis_ledger_views(items: list[RegionalAnalysisLedger]) -> list[RegionalAnalysisLedgerView]:
    views: list[RegionalAnalysisLedgerView] = []
    for item in items:
        views.append(to_regional_analysis_ledger_view(item))
    return views


def sum_regional_analysis_ledger_view(view: RegionalAnalysisLedgerView) -> float:
    parsed_limit = int(view.limit)
    parsed_capacity = int(view.capacity)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_limit) + float(parsed_capacity) + parsed_null_ratio


@dataclass
class RegionalAnalysisLedgerCoordinator:
    """Moves regional analysis ledgers through their life cycle and keeps a journal of what it did."""

    store: RegionalAnalysisLedgerStore
    validator: RegionalAnalysisLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional analysis ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalAnalysisLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional analysis ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalAnalysisLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_regional_analysis_ledger_coordinator(
    store: RegionalAnalysisLedgerStore,
    clock: Clock,
) -> RegionalAnalysisLedgerCoordinator:
    return RegionalAnalysisLedgerCoordinator(
        store=store,
        validator=default_regional_analysis_ledger_validator(),
        clock=clock,
        journal=[],
    )


def probe_regional_analysis_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-analysis-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_analysis_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_analysis_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_analysis_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71020.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71020.0:
            break
        spent += amount
        accepted += 1
    return accepted
