"""Backfill bundles: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillBundleStatus(StrEnum):
    """Where a backfill bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BackfillBundle:
    """A backfill bundle. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    name: str
    phone: str
    rate: float
    partition: str
    unit: str
    revision: int
    status: BackfillBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillBundleStatus) -> bool:
        match self.status:
            case BackfillBundleStatus.REQUESTED:
                match next_:
                    case BackfillBundleStatus.REVOKED | BackfillBundleStatus.EXPIRED:
                        return True
                return False
            case BackfillBundleStatus.GRANTED:
                return next_ == BackfillBundleStatus.REVOKED or next_ == BackfillBundleStatus.EXPIRED
            case BackfillBundleStatus.REVOKED:
                match next_:
                    case BackfillBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'backfill bundle'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) + self.rate, 2)

    def copy(self) -> BackfillBundle:
        return BackfillBundle(
            code=self.code,
            title=self.title,
            description=self.description,
            name=self.name,
            phone=self.phone,
            rate=self.rate,
            partition=self.partition,
            unit=self.unit,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_backfill_bundle(code: str, title: str) -> BackfillBundle:
    """Starts a backfill bundle in status requested."""
    return BackfillBundle(
        code=code,
        title=title,
        description="",
        name="",
        phone="",
        rate=0.0,
        partition="",
        unit="",
        revision=0,
        status=BackfillBundleStatus.REQUESTED,
    )


class BackfillBundleRule(Protocol):
    """A rule a backfill bundle must pass. Check returns its problems, or none."""

    def check(self, item: BackfillBundle) -> list[str]: ...


@dataclass
class BackfillBundleTitleLengthRule:
    max_length: int

    def check(self, item: BackfillBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillBundleRequiredTitleRule:
    message: str

    def check(self, item: BackfillBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillBundleRequiredCodeRule:
    message: str

    def check(self, item: BackfillBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillBundleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BackfillBundle) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class BackfillBundleNameLengthRule:
    max_length: int

    def check(self, item: BackfillBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillBundleValidator:
    """Runs every rule of a backfill bundle."""

    rules: list[BackfillBundleRule]

    def validate(self, item: BackfillBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_bundle_validator() -> BackfillBundleValidator:
    return BackfillBundleValidator(
        rules=[BackfillBundleTitleLengthRule(max_length=80), BackfillBundleRequiredTitleRule(message="backfill bundle needs this field"), BackfillBundleRequiredCodeRule(message="backfill bundle needs an entry"), BackfillBundleRevisionRangeRule(min=32, max=80), BackfillBundleNameLengthRule(max_length=16)],
    )


class BackfillBundleStore(Protocol):
    """Keeps backfill bundles by code."""

    def find(self, code: str) -> BackfillBundle | None: ...

    def save(self, item: BackfillBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillBundle]: ...


@dataclass
class MemoryBackfillBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillBundle]
    order: list[str]

    def find(self, code: str) -> BackfillBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillBundle) -> None:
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

    def list(self) -> list[BackfillBundle]:
        out: list[BackfillBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_bundle_store() -> BackfillBundleStore:
    return MemoryBackfillBundleStore(items={}, order=[])


@dataclass
class CachedBackfillBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillBundleStore
    entries: dict[str, BackfillBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillBundle]:
        return self.inner.list()


def new_cached_backfill_bundle_store(
    inner: MemoryBackfillBundleStore,
    ttl: int,
    clock: Clock,
) -> BackfillBundleStore:
    return CachedBackfillBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillBundleQuery:
    """Selects backfill bundles. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillBundle]) -> list[BackfillBundle]:
        matched: list[BackfillBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_bundles(store: BackfillBundleStore, query: BackfillBundleQuery) -> list[BackfillBundle]:
    return query.apply(store.list())


class BackfillBundleModifier(Protocol):
    """One step of the backfill bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillBundle, value: float) -> float: ...


@dataclass
class FlaggedBackfillBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBackfillBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBackfillBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitBackfillBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BackfillBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBackfillBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillBundleEngine:
    """Runs the backfill bundle steps in order and keeps a trace of each."""

    steps: list[BackfillBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillBundle) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_bundle_engine(flags: Registry) -> BackfillBundleEngine:
    return BackfillBundleEngine(
        steps=[FlaggedBackfillBundleAdjuster(flags=flags, flag="backfill-bundle-manual", percent=-3.8), PercentBackfillBundleAdjuster(percent=22.8), MinimumBackfillBundleAdjuster(minimum=8.7), UnitBackfillBundleAdjuster(factors={"north": 0.98, "east": 1.19, "retail": 0.83}), CapBackfillBundleAdjuster(cap=30638.0)],
        trace=[],
        floor=2.0,
        ceiling=84242.6,
    )


@dataclass
class BackfillBundleReport:
    """Totals of backfill bundles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_backfill_bundle_report(title: str, items: list[BackfillBundle], clock: Clock) -> BackfillBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BackfillBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillBundleService:
    """Moves backfill bundles through their life cycle and keeps a journal of what it did."""

    store: BackfillBundleStore
    validator: BackfillBundleValidator
    clock: Clock
    journal: list[str]
    engine: BackfillBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_backfill_bundle_service(store: BackfillBundleStore, clock: Clock, flags: Registry) -> BackfillBundleService:
    return BackfillBundleService(
        store=store,
        validator=default_backfill_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_bundle_engine(flags),
    )


def classify_backfill_bundle(score: float) -> str:
    """Names the band a backfill bundle score falls in."""
    if score < 3.1:
        return "medium"
    if score < 11.5:
        return "elevated"
    if score < 38.8:
        return "critical"
    if score < 96.3:
        return "minimal"
    return "high"


def backfill_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_backfill_bundle_code(code: str) -> str:
    """Puts a backfill bundle code in its canonical BB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BB-"):
        return clean
    return f"BB-{clean.replace(' ', '-')}"


def backfill_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99862.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99862.0:
            break
        spent += amount
        accepted += 1
    return accepted
