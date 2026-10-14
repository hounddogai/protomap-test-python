"""Access request targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestTargetStatus(StrEnum):
    """Where a access request target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AccessRequestTarget:
    """One access request target, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    starts_at: int
    attributes: dict[str, str]
    active: bool
    notes: str
    status: AccessRequestTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestTargetStatus) -> bool:
        match self.status:
            case AccessRequestTargetStatus.REQUESTED:
                match next_:
                    case AccessRequestTargetStatus.GRANTED | AccessRequestTargetStatus.EXPIRED:
                        return True
                return False
            case AccessRequestTargetStatus.GRANTED:
                match next_:
                    case AccessRequestTargetStatus.REVOKED | AccessRequestTargetStatus.EXPIRED:
                        return True
                return False
            case AccessRequestTargetStatus.REVOKED:
                match next_:
                    case AccessRequestTargetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'access request target'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.row_count) - float(self.starts_at), 2)

    def copy(self) -> AccessRequestTarget:
        return AccessRequestTarget(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            starts_at=self.starts_at,
            attributes=self.attributes,
            active=self.active,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_target(code: str, title: str) -> AccessRequestTarget:
    """Starts a access request target in status requested."""
    return AccessRequestTarget(
        code=code,
        title=title,
        row_count=0,
        starts_at=0,
        attributes={},
        active=False,
        notes="",
        status=AccessRequestTargetStatus.REQUESTED,
    )


class AccessRequestTargetRule(Protocol):
    """A rule a access request target must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestTarget) -> list[str]: ...


@dataclass
class AccessRequestTargetNotesLengthRule:
    max_length: int

    def check(self, item: AccessRequestTarget) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestTargetActiveGuardRule:
    limit: int

    def check(self, item: AccessRequestTarget) -> list[str]:
        if item.active and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while active"]
        return []


@dataclass
class AccessRequestTargetRequiredTitleRule:
    message: str

    def check(self, item: AccessRequestTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestTargetRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestTargetAllowedNotesRule:
    allowed: list[str]

    def check(self, item: AccessRequestTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is duplicated"]
        return []


@dataclass
class AccessRequestTargetTitleLengthRule:
    max_length: int

    def check(self, item: AccessRequestTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestTargetValidator:
    """Runs every rule of a access request target."""

    rules: list[AccessRequestTargetRule]

    def validate(self, item: AccessRequestTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_target_validator() -> AccessRequestTargetValidator:
    return AccessRequestTargetValidator(
        rules=[AccessRequestTargetNotesLengthRule(max_length=80), AccessRequestTargetActiveGuardRule(limit=86400), AccessRequestTargetRequiredTitleRule(message="access request target needs a value"), AccessRequestTargetRequiredCodeRule(message="access request target needs this field"), AccessRequestTargetAllowedNotesRule(allowed=["adaptive", "seasonal", "batched"]), AccessRequestTargetTitleLengthRule(max_length=80)],
    )


class AccessRequestTargetStore(Protocol):
    """Keeps access request targets by code."""

    def find(self, code: str) -> AccessRequestTarget | None: ...

    def save(self, item: AccessRequestTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestTarget]: ...


@dataclass
class MemoryAccessRequestTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestTarget]
    order: list[str]

    def find(self, code: str) -> AccessRequestTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestTarget) -> None:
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

    def list(self) -> list[AccessRequestTarget]:
        out: list[AccessRequestTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_target_store() -> AccessRequestTargetStore:
    return MemoryAccessRequestTargetStore(items={}, order=[])


@dataclass
class CachedAccessRequestTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestTargetStore
    entries: dict[str, AccessRequestTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestTarget]:
        return self.inner.list()


def new_cached_access_request_target_store(
    inner: MemoryAccessRequestTargetStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestTargetStore:
    return CachedAccessRequestTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestTargetQuery:
    """Selects access request targets. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestTarget]) -> list[AccessRequestTarget]:
        matched: list[AccessRequestTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_targets(
    store: AccessRequestTargetStore,
    query: AccessRequestTargetQuery,
) -> list[AccessRequestTarget]:
    return query.apply(store.list())


class AccessRequestTargetModifier(Protocol):
    """One step of the access request target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestTarget, value: float) -> float: ...


@dataclass
class TieredAccessRequestTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestTargetStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: AccessRequestTarget, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class FlaggedAccessRequestTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestTargetEngine:
    """Runs the access request target steps in order and keeps a trace of each."""

    steps: list[AccessRequestTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AccessRequestTarget) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_access_request_target_engine(flags: Registry) -> AccessRequestTargetEngine:
    return AccessRequestTargetEngine(
        steps=[TieredAccessRequestTargetAdjuster(bounds=[6442.0, 7370.0, 8097.0, 8450.0], rates=[1.13, 1.19, 0.87, 1.07]), AccessRequestTargetStartsAtOffsetAdjuster(weight=0.93), FlaggedAccessRequestTargetAdjuster(flags=flags, flag="access-request-target-strict", percent=-6.5)],
        trace=[],
        floor=3.6,
        ceiling=36149.5,
    )


@dataclass
class AccessRequestTargetView:
    """How screens and exports show a access request target."""

    code: str
    title: str
    row_count_text: str
    starts_at: str
    active_text: str
    notes: str
    status_label: str


def to_access_request_target_view(item: AccessRequestTarget) -> AccessRequestTargetView:
    return AccessRequestTargetView(
        code=item.code,
        title=item.title,
        row_count_text=str(item.row_count),
        starts_at=str(item.starts_at),
        active_text=f"{item.active}",
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_access_request_target_views(items: list[AccessRequestTarget]) -> list[AccessRequestTargetView]:
    views: list[AccessRequestTargetView] = []
    for item in items:
        views.append(to_access_request_target_view(item))
    return views


def sum_access_request_target_view(view: AccessRequestTargetView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_row_count) + float(parsed_starts_at)


@dataclass
class AccessRequestTargetReport:
    """Totals of access request targets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_access_request_target_report(
    title: str,
    items: list[AccessRequestTarget],
    clock: Clock,
) -> AccessRequestTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestTargetCoordinator:
    """Moves access request targets through their life cycle and keeps a journal of what it did."""

    store: AccessRequestTargetStore
    validator: AccessRequestTargetValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request target {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestTargetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestTargetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request target {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_access_request_target_coordinator(
    store: AccessRequestTargetStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestTargetCoordinator:
    return AccessRequestTargetCoordinator(
        store=store,
        validator=default_access_request_target_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_target_engine(flags),
    )


def access_request_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77866.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77866.0:
            break
        spent += amount
        accepted += 1
    return accepted


def access_request_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def access_request_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
