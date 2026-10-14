"""Strict domain snapshots: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.milestone.capped_glossary_term_snapshot import (
    CappedGlossaryTermSnapshot,
)
from acme_data.domains.catalogops.glossary_term.milestone.primary_glossary_term_preference import (
    classify_primary_glossary_term_preference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class StrictDomainSnapshotStatus(StrEnum):
    """Where a strict domain snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictDomainSnapshot:
    """The record of a strict domain snapshot and its current status."""

    code: str
    label: str
    approved: bool
    rate: float
    category: str
    channel: str
    summary: str
    freshness_hours: int
    status: StrictDomainSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDomainSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictDomainSnapshotStatus) -> bool:
        match self.status:
            case StrictDomainSnapshotStatus.IDLE:
                return next_ == StrictDomainSnapshotStatus.READY
            case StrictDomainSnapshotStatus.WARMING:
                return next_ == StrictDomainSnapshotStatus.DRAINING
            case StrictDomainSnapshotStatus.READY:
                match next_:
                    case StrictDomainSnapshotStatus.DRAINING:
                        return True
                return False
            case StrictDomainSnapshotStatus.DRAINING:
                match next_:
                    case StrictDomainSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDomainSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict domain snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict domain snapshot'} {self.code}"

    def projected_value(self) -> float:
        return round(self.rate + float(self.freshness_hours), 2)

    def copy(self) -> StrictDomainSnapshot:
        return StrictDomainSnapshot(
            code=self.code,
            label=self.label,
            approved=self.approved,
            rate=self.rate,
            category=self.category,
            channel=self.channel,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_domain_snapshot(code: str, label: str) -> StrictDomainSnapshot:
    """Starts a strict domain snapshot in status idle."""
    return StrictDomainSnapshot(
        code=code,
        label=label,
        approved=False,
        rate=0.0,
        category="",
        channel="",
        summary="",
        freshness_hours=0,
        status=StrictDomainSnapshotStatus.IDLE,
    )


class StrictDomainSnapshotRule(Protocol):
    """A rule a strict domain snapshot must pass. Check returns its problems, or none."""

    def check(self, item: StrictDomainSnapshot) -> list[str]: ...


@dataclass
class StrictDomainSnapshotRequiredCategoryRule:
    message: str

    def check(self, item: StrictDomainSnapshot) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDomainSnapshotAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: StrictDomainSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is duplicated"]
        return []


@dataclass
class StrictDomainSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: StrictDomainSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDomainSnapshotChannelLengthRule:
    max_length: int

    def check(self, item: StrictDomainSnapshot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: StrictDomainSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainSnapshotValidator:
    """Runs every rule of a strict domain snapshot."""

    rules: list[StrictDomainSnapshotRule]

    def validate(self, item: StrictDomainSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictDomainSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDomainSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_domain_snapshot_validator() -> StrictDomainSnapshotValidator:
    return StrictDomainSnapshotValidator(
        rules=[StrictDomainSnapshotRequiredCategoryRule(message="strict domain snapshot needs a value"), StrictDomainSnapshotAllowedCategoryRule(allowed=[]), StrictDomainSnapshotCodePrefixRule(prefix="OPS"), StrictDomainSnapshotChannelLengthRule(max_length=16), StrictDomainSnapshotCodeLengthRule(max_length=86400)],
    )


class StrictDomainSnapshotStore(Protocol):
    """Keeps strict domain snapshots by code."""

    def find(self, code: str) -> StrictDomainSnapshot | None: ...

    def save(self, item: StrictDomainSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDomainSnapshot]: ...


@dataclass
class MemoryStrictDomainSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDomainSnapshot]
    order: list[str]

    def find(self, code: str) -> StrictDomainSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDomainSnapshot) -> None:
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

    def list(self) -> list[StrictDomainSnapshot]:
        out: list[StrictDomainSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_domain_snapshot_store() -> StrictDomainSnapshotStore:
    return MemoryStrictDomainSnapshotStore(items={}, order=[])


@dataclass
class CachedStrictDomainSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDomainSnapshotStore
    entries: dict[str, StrictDomainSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDomainSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDomainSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDomainSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDomainSnapshot]:
        return self.inner.list()


def new_cached_strict_domain_snapshot_store(
    inner: MemoryStrictDomainSnapshotStore,
    ttl: int,
    clock: Clock,
) -> StrictDomainSnapshotStore:
    return CachedStrictDomainSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDomainSnapshotQuery:
    """Selects strict domain snapshots. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDomainSnapshot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDomainSnapshot]) -> list[StrictDomainSnapshot]:
        matched: list[StrictDomainSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_domain_snapshots(
    store: StrictDomainSnapshotStore,
    query: StrictDomainSnapshotQuery,
) -> list[StrictDomainSnapshot]:
    return query.apply(store.list())


class StrictDomainSnapshotModifier(Protocol):
    """One step of the strict domain snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDomainSnapshot, value: float) -> float: ...


@dataclass
class CapStrictDomainSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictDomainSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictDomainSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictDomainSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictDomainSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDomainSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryStrictDomainSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StrictDomainSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictDomainSnapshotRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: StrictDomainSnapshot, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class StrictDomainSnapshotEngine:
    """Runs the strict domain snapshot steps in order and keeps a trace of each."""

    steps: list[StrictDomainSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictDomainSnapshot) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[StrictDomainSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_domain_snapshot_engine(flags: Registry) -> StrictDomainSnapshotEngine:
    return StrictDomainSnapshotEngine(
        steps=[CapStrictDomainSnapshotAdjuster(cap=1036.0), PercentStrictDomainSnapshotAdjuster(percent=15.7), FlaggedStrictDomainSnapshotAdjuster(flags=flags, flag="strict-domain-snapshot-weighted", percent=4.4), CategoryStrictDomainSnapshotAdjuster(factors={"east": 1.31}), StrictDomainSnapshotRateOffsetAdjuster(weight=1.38)],
        trace=[],
        floor=2.4,
        ceiling=8332.3,
    )


@dataclass
class StrictDomainSnapshotView:
    """How screens and exports show a strict domain snapshot."""

    code_text: str
    label: str
    approved_text: str
    rate_text: str
    category: str
    channel_text: str
    summary: str
    freshness_hours: str
    status_label: str


def to_strict_domain_snapshot_view(item: StrictDomainSnapshot) -> StrictDomainSnapshotView:
    return StrictDomainSnapshotView(
        code_text=item.code,
        label=truncate(item.label, 64),
        approved_text=f"{item.approved}",
        rate_text=format(item.rate, ".2f"),
        category=item.category,
        channel_text=item.channel,
        summary=truncate(item.summary, 40),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_strict_domain_snapshot_views(items: list[StrictDomainSnapshot]) -> list[StrictDomainSnapshotView]:
    views: list[StrictDomainSnapshotView] = []
    for item in items:
        views.append(to_strict_domain_snapshot_view(item))
    return views


def sum_strict_domain_snapshot_view(view: StrictDomainSnapshotView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_rate + float(parsed_freshness_hours)


@dataclass
class StrictDomainSnapshotService:
    """Moves strict domain snapshots through their life cycle and keeps a journal of what it did."""

    store: StrictDomainSnapshotStore
    validator: StrictDomainSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: StrictDomainSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDomainSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDomainSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain snapshot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_strict_domain_snapshot_service(
    store: StrictDomainSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> StrictDomainSnapshotService:
    return StrictDomainSnapshotService(
        store=store,
        validator=default_strict_domain_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_domain_snapshot_engine(flags),
    )


def normalize_strict_domain_snapshot_code(code: str) -> str:
    """Puts a strict domain snapshot code in its canonical SDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDS-"):
        return clean
    return f"SDS-{clean.replace(' ', '-')}"


def strict_domain_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_capped_glossary_term_snapshots_for_snapshot(
    items: list[CappedGlossaryTermSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_domain_snapshots_from_snapshot(
    items: list[CappedGlossaryTermSnapshot],
) -> list[StrictDomainSnapshot]:
    out: list[StrictDomainSnapshot] = []
    for item in items:
        derived = new_strict_domain_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_strict_domain_snapshot(item: StrictDomainSnapshot) -> str:
    return classify_primary_glossary_term_preference(item.projected_value())
