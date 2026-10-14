"""Lenient query plan ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class LenientQueryPlanLedgerStatus(StrEnum):
    """Where a lenient query plan ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientQueryPlanLedger:
    """A lenient query plan ledger. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    bytes_scanned: int
    sample_rate: float
    dataset_id: str
    cost: float
    minimum: float
    expires_at: int
    status: LenientQueryPlanLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQueryPlanLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientQueryPlanLedgerStatus) -> bool:
        match self.status:
            case LenientQueryPlanLedgerStatus.IDLE:
                return next_ == LenientQueryPlanLedgerStatus.READY
            case LenientQueryPlanLedgerStatus.WARMING:
                return next_ == LenientQueryPlanLedgerStatus.READY or next_ == LenientQueryPlanLedgerStatus.STOPPED
            case LenientQueryPlanLedgerStatus.READY:
                match next_:
                    case LenientQueryPlanLedgerStatus.STOPPED:
                        return True
                return False
            case LenientQueryPlanLedgerStatus.DRAINING:
                match next_:
                    case LenientQueryPlanLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientQueryPlanLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient query plan ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) * self.minimum, 2)

    def copy(self) -> LenientQueryPlanLedger:
        return LenientQueryPlanLedger(
            code=self.code,
            title=self.title,
            weight=self.weight,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            cost=self.cost,
            minimum=self.minimum,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_query_plan_ledger(code: str, title: str) -> LenientQueryPlanLedger:
    """Starts a lenient query plan ledger in status idle."""
    return LenientQueryPlanLedger(
        code=code,
        title=title,
        weight=0.0,
        bytes_scanned=0,
        sample_rate=0.0,
        dataset_id="",
        cost=0.0,
        minimum=0.0,
        expires_at=0,
        status=LenientQueryPlanLedgerStatus.IDLE,
    )


class LenientQueryPlanLedgerRule(Protocol):
    """A rule a lenient query plan ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientQueryPlanLedger) -> list[str]: ...


@dataclass
class LenientQueryPlanLedgerWeightRangeRule:
    min: float
    max: float

    def check(self, item: LenientQueryPlanLedger) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientQueryPlanLedgerSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientQueryPlanLedger) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientQueryPlanLedgerAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: LenientQueryPlanLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is not allowed"]
        return []


@dataclass
class LenientQueryPlanLedgerCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientQueryPlanLedger) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientQueryPlanLedgerTitleLengthRule:
    max_length: int

    def check(self, item: LenientQueryPlanLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQueryPlanLedgerRequiredTitleRule:
    message: str

    def check(self, item: LenientQueryPlanLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientQueryPlanLedgerValidator:
    """Runs every rule of a lenient query plan ledger."""

    rules: list[LenientQueryPlanLedgerRule]

    def validate(self, item: LenientQueryPlanLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientQueryPlanLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQueryPlanLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_query_plan_ledger_validator() -> LenientQueryPlanLedgerValidator:
    return LenientQueryPlanLedgerValidator(
        rules=[LenientQueryPlanLedgerWeightRangeRule(min=5.0, max=1973.6), LenientQueryPlanLedgerSampleRateRangeRule(min=7.3, max=2246.1), LenientQueryPlanLedgerAllowedDatasetIdRule(allowed=["rolling"]), LenientQueryPlanLedgerCostRangeRule(min=1.1, max=2501.5), LenientQueryPlanLedgerTitleLengthRule(max_length=255), LenientQueryPlanLedgerRequiredTitleRule(message="lenient query plan ledger needs this field")],
    )


class LenientQueryPlanLedgerStore(Protocol):
    """Keeps lenient query plan ledgers by code."""

    def find(self, code: str) -> LenientQueryPlanLedger | None: ...

    def save(self, item: LenientQueryPlanLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQueryPlanLedger]: ...


@dataclass
class MemoryLenientQueryPlanLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQueryPlanLedger]
    order: list[str]

    def find(self, code: str) -> LenientQueryPlanLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQueryPlanLedger) -> None:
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

    def list(self) -> list[LenientQueryPlanLedger]:
        out: list[LenientQueryPlanLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_query_plan_ledger_store() -> LenientQueryPlanLedgerStore:
    return MemoryLenientQueryPlanLedgerStore(items={}, order=[])


@dataclass
class CachedLenientQueryPlanLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQueryPlanLedgerStore
    entries: dict[str, LenientQueryPlanLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQueryPlanLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQueryPlanLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQueryPlanLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQueryPlanLedger]:
        return self.inner.list()


def new_cached_lenient_query_plan_ledger_store(
    inner: MemoryLenientQueryPlanLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientQueryPlanLedgerStore:
    return CachedLenientQueryPlanLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQueryPlanLedgerQuery:
    """Selects lenient query plan ledgers. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQueryPlanLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQueryPlanLedger]) -> list[LenientQueryPlanLedger]:
        matched: list[LenientQueryPlanLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_query_plan_ledgers(
    store: LenientQueryPlanLedgerStore,
    query: LenientQueryPlanLedgerQuery,
) -> list[LenientQueryPlanLedger]:
    return query.apply(store.list())


@dataclass
class LenientQueryPlanLedgerView:
    """How screens and exports show a lenient query plan ledger."""

    code: str
    title_text: str
    weight: str
    bytes_scanned_text: str
    sample_rate: str
    dataset_id: str
    cost_text: str
    minimum: str
    expires_at: str
    status_label: str


def to_lenient_query_plan_ledger_view(item: LenientQueryPlanLedger) -> LenientQueryPlanLedgerView:
    return LenientQueryPlanLedgerView(
        code=item.code,
        title_text=truncate(item.title, 40),
        weight=format(item.weight, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        sample_rate=format(item.sample_rate, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        cost_text=format(item.cost, ".2f"),
        minimum=format(item.minimum, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_query_plan_ledger_views(items: list[LenientQueryPlanLedger]) -> list[LenientQueryPlanLedgerView]:
    views: list[LenientQueryPlanLedgerView] = []
    for item in items:
        views.append(to_lenient_query_plan_ledger_view(item))
    return views


def sum_lenient_query_plan_ledger_view(view: LenientQueryPlanLedgerView) -> float:
    parsed_weight = float(view.weight)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_weight + float(parsed_bytes_scanned) + parsed_sample_rate


@dataclass
class LenientQueryPlanLedgerCoordinator:
    """Moves lenient query plan ledgers through their life cycle and keeps a journal of what it did."""

    store: LenientQueryPlanLedgerStore
    validator: LenientQueryPlanLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query plan ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientQueryPlanLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient query plan ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientQueryPlanLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_query_plan_ledger_coordinator(
    store: LenientQueryPlanLedgerStore,
    clock: Clock,
) -> LenientQueryPlanLedgerCoordinator:
    return LenientQueryPlanLedgerCoordinator(
        store=store,
        validator=default_lenient_query_plan_ledger_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_query_plan_ledger_code(code: str) -> str:
    """Puts a lenient query plan ledger code in its canonical LQPL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQPL-"):
        return clean
    return f"LQPL-{clean.replace(' ', '-')}"


def merge_lenient_query_plan_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_lenient_query_plan_ledger(score: float) -> str:
    """Names the band a lenient query plan ledger score falls in."""
    if score < 31.0:
        return "medium"
    if score < 78.7:
        return "minimal"
    return "watch"
