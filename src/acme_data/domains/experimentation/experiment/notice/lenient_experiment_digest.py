"""Lenient experiment digests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientExperimentDigestStatus(StrEnum):
    """Where a lenient experiment digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientExperimentDigest:
    """A lenient experiment digest. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    attributes: dict[str, str]
    visible: bool
    quantity: int
    status: LenientExperimentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExperimentDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientExperimentDigestStatus) -> bool:
        match self.status:
            case LenientExperimentDigestStatus.DRAFT:
                match next_:
                    case LenientExperimentDigestStatus.ACTIVE:
                        return True
                return False
            case LenientExperimentDigestStatus.PENDING:
                match next_:
                    case LenientExperimentDigestStatus.SUSPENDED:
                        return True
                return False
            case LenientExperimentDigestStatus.ACTIVE:
                return next_ == LenientExperimentDigestStatus.SUSPENDED or next_ == LenientExperimentDigestStatus.CLOSED
            case LenientExperimentDigestStatus.SUSPENDED:
                match next_:
                    case LenientExperimentDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExperimentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient experiment digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient experiment digest'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LenientExperimentDigest:
        return LenientExperimentDigest(
            code=self.code,
            title=self.title,
            country=self.country,
            attributes=self.attributes,
            visible=self.visible,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_experiment_digest(code: str, title: str) -> LenientExperimentDigest:
    """Starts a lenient experiment digest in status draft."""
    return LenientExperimentDigest(
        code=code,
        title=title,
        country="",
        attributes={},
        visible=False,
        quantity=0,
        status=LenientExperimentDigestStatus.DRAFT,
    )


class LenientExperimentDigestRule(Protocol):
    """A rule a lenient experiment digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientExperimentDigest) -> list[str]: ...


@dataclass
class LenientExperimentDigestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientExperimentDigest) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientExperimentDigestCodeLengthRule:
    max_length: int

    def check(self, item: LenientExperimentDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExperimentDigestRequiredTitleRule:
    message: str

    def check(self, item: LenientExperimentDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExperimentDigestVisibleGuardRule:
    limit: int

    def check(self, item: LenientExperimentDigest) -> list[str]:
        if item.visible and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while visible"]
        return []


@dataclass
class LenientExperimentDigestValidator:
    """Runs every rule of a lenient experiment digest."""

    rules: list[LenientExperimentDigestRule]

    def validate(self, item: LenientExperimentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExperimentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExperimentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_experiment_digest_validator() -> LenientExperimentDigestValidator:
    return LenientExperimentDigestValidator(
        rules=[LenientExperimentDigestQuantityRangeRule(min=255, max=3600), LenientExperimentDigestCodeLengthRule(max_length=120), LenientExperimentDigestRequiredTitleRule(message="lenient experiment digest needs this field"), LenientExperimentDigestVisibleGuardRule(limit=16)],
    )


class LenientExperimentDigestStore(Protocol):
    """Keeps lenient experiment digests by code."""

    def find(self, code: str) -> LenientExperimentDigest | None: ...

    def save(self, item: LenientExperimentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExperimentDigest]: ...


@dataclass
class MemoryLenientExperimentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExperimentDigest]
    order: list[str]

    def find(self, code: str) -> LenientExperimentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExperimentDigest) -> None:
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

    def list(self) -> list[LenientExperimentDigest]:
        out: list[LenientExperimentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_experiment_digest_store() -> LenientExperimentDigestStore:
    return MemoryLenientExperimentDigestStore(items={}, order=[])


@dataclass
class CachedLenientExperimentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExperimentDigestStore
    entries: dict[str, LenientExperimentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExperimentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExperimentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExperimentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExperimentDigest]:
        return self.inner.list()


def new_cached_lenient_experiment_digest_store(
    inner: MemoryLenientExperimentDigestStore,
    ttl: int,
    clock: Clock,
) -> LenientExperimentDigestStore:
    return CachedLenientExperimentDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExperimentDigestQuery:
    """Selects lenient experiment digests. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExperimentDigest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExperimentDigest]) -> list[LenientExperimentDigest]:
        matched: list[LenientExperimentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_experiment_digests(
    store: LenientExperimentDigestStore,
    query: LenientExperimentDigestQuery,
) -> list[LenientExperimentDigest]:
    return query.apply(store.list())


class LenientExperimentDigestFactor(Protocol):
    """One step of the lenient experiment digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExperimentDigest, value: float) -> float: ...


@dataclass
class PercentLenientExperimentDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExperimentDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientExperimentDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExperimentDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryLenientExperimentDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LenientExperimentDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientExperimentDigestQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LenientExperimentDigest, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingLenientExperimentDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientExperimentDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientExperimentDigestEngine:
    """Runs the lenient experiment digest steps in order and keeps a trace of each."""

    steps: list[LenientExperimentDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientExperimentDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExperimentDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_experiment_digest_engine() -> LenientExperimentDigestEngine:
    return LenientExperimentDigestEngine(
        steps=[PercentLenientExperimentDigestAdjuster(percent=-6.9), TieredLenientExperimentDigestAdjuster(bounds=[7956.0, 8936.0], rates=[1.03, 0.86]), CountryLenientExperimentDigestAdjuster(factors={"online": 0.79, "north": 1.16}), LenientExperimentDigestQuantityOffsetAdjuster(weight=1.51), RoundingLenientExperimentDigestAdjuster(step=5.0)],
        trace=[],
        floor=3.1,
        ceiling=80715.2,
    )


@dataclass
class LenientExperimentDigestReport:
    """Totals of lenient experiment digests by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_lenient_experiment_digest_report(
    title: str,
    items: list[LenientExperimentDigest],
    clock: Clock,
) -> LenientExperimentDigestReport:
    groups: dict[str, list[LenientExperimentDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientExperimentDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LenientExperimentDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientExperimentDigestManager:
    """Moves lenient experiment digests through their life cycle and keeps a journal of what it did."""

    store: LenientExperimentDigestStore
    validator: LenientExperimentDigestValidator
    clock: Clock
    journal: list[str]
    engine: LenientExperimentDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient experiment digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientExperimentDigestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient experiment digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientExperimentDigestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient experiment digest {code} not found")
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


def new_lenient_experiment_digest_manager(
    store: LenientExperimentDigestStore,
    clock: Clock,
) -> LenientExperimentDigestManager:
    return LenientExperimentDigestManager(
        store=store,
        validator=default_lenient_experiment_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_experiment_digest_engine(),
    )


def lenient_experiment_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_experiment_digest(score: float) -> str:
    """Names the band a lenient experiment digest score falls in."""
    if score < 43.9:
        return "minimal"
    if score < 60.6:
        return "medium"
    if score < 93.6:
        return "high"
    return "low"
