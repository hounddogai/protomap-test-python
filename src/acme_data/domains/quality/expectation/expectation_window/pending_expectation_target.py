"""Pending expectation targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingExpectationTargetStatus(StrEnum):
    """Where a pending expectation target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingExpectationTarget:
    """A pending expectation target. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    locale: str
    discount: float
    revision: int
    status: PendingExpectationTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExpectationTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingExpectationTargetStatus) -> bool:
        match self.status:
            case PendingExpectationTargetStatus.REQUESTED:
                return next_ == PendingExpectationTargetStatus.GRANTED or next_ == PendingExpectationTargetStatus.EXPIRED
            case PendingExpectationTargetStatus.GRANTED:
                match next_:
                    case PendingExpectationTargetStatus.REVOKED | PendingExpectationTargetStatus.EXPIRED:
                        return True
                return False
            case PendingExpectationTargetStatus.REVOKED:
                return next_ == PendingExpectationTargetStatus.EXPIRED
        return False

    def move_to(self, next_: PendingExpectationTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending expectation target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(self.discount + float(self.ends_at), 2)

    def copy(self) -> PendingExpectationTarget:
        return PendingExpectationTarget(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            locale=self.locale,
            discount=self.discount,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_expectation_target(code: str, name: str) -> PendingExpectationTarget:
    """Starts a pending expectation target in status requested."""
    return PendingExpectationTarget(
        code=code,
        name=name,
        ends_at=0,
        locale="",
        discount=0.0,
        revision=0,
        status=PendingExpectationTargetStatus.REQUESTED,
    )


class PendingExpectationTargetRule(Protocol):
    """A rule a pending expectation target must pass. Check returns its problems, or none."""

    def check(self, item: PendingExpectationTarget) -> list[str]: ...


@dataclass
class PendingExpectationTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingExpectationTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PendingExpectationTargetRequiredNameRule:
    message: str

    def check(self, item: PendingExpectationTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationTargetRequiredLocaleRule:
    message: str

    def check(self, item: PendingExpectationTarget) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationTargetDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingExpectationTarget) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class PendingExpectationTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PendingExpectationTarget) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PendingExpectationTargetRequiredCodeRule:
    message: str

    def check(self, item: PendingExpectationTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExpectationTargetValidator:
    """Runs every rule of a pending expectation target."""

    rules: list[PendingExpectationTargetRule]

    def validate(self, item: PendingExpectationTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingExpectationTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExpectationTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_expectation_target_validator() -> PendingExpectationTargetValidator:
    return PendingExpectationTargetValidator(
        rules=[PendingExpectationTargetAllowedCodeRule(allowed=["manual"]), PendingExpectationTargetRequiredNameRule(message="pending expectation target needs an entry"), PendingExpectationTargetRequiredLocaleRule(message="pending expectation target needs an entry"), PendingExpectationTargetDiscountRangeRule(min=5.4, max=4434.5), PendingExpectationTargetRevisionRangeRule(min=32, max=3600), PendingExpectationTargetRequiredCodeRule(message="pending expectation target needs this field")],
    )


class PendingExpectationTargetStore(Protocol):
    """Keeps pending expectation targets by code."""

    def find(self, code: str) -> PendingExpectationTarget | None: ...

    def save(self, item: PendingExpectationTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExpectationTarget]: ...


@dataclass
class MemoryPendingExpectationTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExpectationTarget]
    order: list[str]

    def find(self, code: str) -> PendingExpectationTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExpectationTarget) -> None:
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

    def list(self) -> list[PendingExpectationTarget]:
        out: list[PendingExpectationTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_expectation_target_store() -> PendingExpectationTargetStore:
    return MemoryPendingExpectationTargetStore(items={}, order=[])


@dataclass
class CachedPendingExpectationTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExpectationTargetStore
    entries: dict[str, PendingExpectationTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExpectationTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExpectationTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExpectationTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExpectationTarget]:
        return self.inner.list()


def new_cached_pending_expectation_target_store(
    inner: MemoryPendingExpectationTargetStore,
    ttl: int,
    clock: Clock,
) -> PendingExpectationTargetStore:
    return CachedPendingExpectationTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExpectationTargetQuery:
    """Selects pending expectation targets. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExpectationTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExpectationTarget]) -> list[PendingExpectationTarget]:
        matched: list[PendingExpectationTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_expectation_targets(
    store: PendingExpectationTargetStore,
    query: PendingExpectationTargetQuery,
) -> list[PendingExpectationTarget]:
    return query.apply(store.list())


class PendingExpectationTargetModifier(Protocol):
    """One step of the pending expectation target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingExpectationTarget, value: float) -> float: ...


@dataclass
class FlaggedPendingExpectationTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingExpectationTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingExpectationTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingExpectationTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocalePendingExpectationTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingExpectationTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingExpectationTargetRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PendingExpectationTarget, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapPendingExpectationTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingExpectationTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingExpectationTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingExpectationTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingExpectationTargetEngine:
    """Runs the pending expectation target steps in order and keeps a trace of each."""

    steps: list[PendingExpectationTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingExpectationTarget) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingExpectationTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_expectation_target_engine(flags: Registry) -> PendingExpectationTargetEngine:
    return PendingExpectationTargetEngine(
        steps=[FlaggedPendingExpectationTargetAdjuster(flags=flags, flag="pending-expectation-target-tiered", percent=-8.9), TieredPendingExpectationTargetAdjuster(bounds=[1979.0, 4171.0, 6180.0, 8808.0], rates=[1.09, 0.86, 0.81, 0.93]), LocalePendingExpectationTargetAdjuster(factors={"retail": 1.36, "central": 0.96, "east": 1.13}), PendingExpectationTargetRevisionOffsetAdjuster(weight=1.92), CapPendingExpectationTargetAdjuster(cap=22193.0), MinimumPendingExpectationTargetAdjuster(minimum=47.2)],
        trace=[],
        floor=2.1,
        ceiling=11233.7,
    )


@dataclass
class PendingExpectationTargetView:
    """How screens and exports show a pending expectation target."""

    code: str
    name_text: str
    ends_at: str
    locale: str
    discount: str
    revision_text: str
    status_label: str


def to_pending_expectation_target_view(item: PendingExpectationTarget) -> PendingExpectationTargetView:
    return PendingExpectationTargetView(
        code=item.code,
        name_text=item.name,
        ends_at=str(item.ends_at),
        locale=item.locale,
        discount=format(item.discount, ".2f"),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_pending_expectation_target_views(
    items: list[PendingExpectationTarget],
) -> list[PendingExpectationTargetView]:
    views: list[PendingExpectationTargetView] = []
    for item in items:
        views.append(to_pending_expectation_target_view(item))
    return views


def sum_pending_expectation_target_view(view: PendingExpectationTargetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_discount = float(view.discount)
    parsed_revision = int(view.revision_text)
    return float(parsed_ends_at) + parsed_discount + float(parsed_revision)


@dataclass
class PendingExpectationTargetReport:
    """Totals of pending expectation targets by locale."""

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


def build_pending_expectation_target_report(
    title: str,
    items: list[PendingExpectationTarget],
    clock: Clock,
) -> PendingExpectationTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingExpectationTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingExpectationTargetService:
    """Moves pending expectation targets through their life cycle and keeps a journal of what it did."""

    store: PendingExpectationTargetStore
    validator: PendingExpectationTargetValidator
    clock: Clock
    journal: list[str]
    engine: PendingExpectationTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation target {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingExpectationTargetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingExpectationTargetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending expectation target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_expectation_target_service(
    store: PendingExpectationTargetStore,
    clock: Clock,
    flags: Registry,
) -> PendingExpectationTargetService:
    return PendingExpectationTargetService(
        store=store,
        validator=default_pending_expectation_target_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_expectation_target_engine(flags),
    )


def probe_pending_expectation_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-expectation-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_expectation_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_pending_expectation_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
