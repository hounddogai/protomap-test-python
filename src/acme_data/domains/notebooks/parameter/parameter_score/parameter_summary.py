"""Parameter summaries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ParameterSummaryStatus(StrEnum):
    """Where a parameter summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ParameterSummary:
    """One parameter summary, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    version: int
    drift: float
    contact_email: str
    active: bool
    owner_id: str
    quantity: int
    segment: str
    pinned: bool
    status: ParameterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ParameterSummaryStatus) -> bool:
        match self.status:
            case ParameterSummaryStatus.IDLE:
                return next_ == ParameterSummaryStatus.DRAINING
            case ParameterSummaryStatus.WARMING:
                return next_ == ParameterSummaryStatus.DRAINING or next_ == ParameterSummaryStatus.STOPPED
            case ParameterSummaryStatus.READY:
                return next_ == ParameterSummaryStatus.DRAINING
            case ParameterSummaryStatus.DRAINING:
                match next_:
                    case ParameterSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) + float(self.version), 2)

    def copy(self) -> ParameterSummary:
        return ParameterSummary(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            version=self.version,
            drift=self.drift,
            contact_email=self.contact_email,
            active=self.active,
            owner_id=self.owner_id,
            quantity=self.quantity,
            segment=self.segment,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_parameter_summary(code: str, title: str) -> ParameterSummary:
    """Starts a parameter summary in status idle."""
    return ParameterSummary(
        code=code,
        title=title,
        job_id="",
        version=0,
        drift=0.0,
        contact_email="",
        active=False,
        owner_id="",
        quantity=0,
        segment="",
        pinned=False,
        status=ParameterSummaryStatus.IDLE,
    )


class ParameterSummaryRule(Protocol):
    """A rule a parameter summary must pass. Check returns its problems, or none."""

    def check(self, item: ParameterSummary) -> list[str]: ...


@dataclass
class ParameterSummaryVersionRangeRule:
    min: int
    max: int

    def check(self, item: ParameterSummary) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ParameterSummaryAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: ParameterSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is below minimum"]
        return []


@dataclass
class ParameterSummaryRequiredJobIdRule:
    message: str

    def check(self, item: ParameterSummary) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterSummaryRequiredCodeRule:
    message: str

    def check(self, item: ParameterSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterSummaryValidator:
    """Runs every rule of a parameter summary."""

    rules: list[ParameterSummaryRule]

    def validate(self, item: ParameterSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_summary_validator() -> ParameterSummaryValidator:
    return ParameterSummaryValidator(
        rules=[ParameterSummaryVersionRangeRule(min=3600, max=86400), ParameterSummaryAllowedSegmentRule(allowed=["global", "global"]), ParameterSummaryRequiredJobIdRule(message="parameter summary needs a value"), ParameterSummaryRequiredCodeRule(message="parameter summary needs a value")],
    )


class ParameterSummaryStore(Protocol):
    """Keeps parameter summaries by code."""

    def find(self, code: str) -> ParameterSummary | None: ...

    def save(self, item: ParameterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterSummary]: ...


@dataclass
class MemoryParameterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterSummary]
    order: list[str]

    def find(self, code: str) -> ParameterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterSummary) -> None:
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

    def list(self) -> list[ParameterSummary]:
        out: list[ParameterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_summary_store() -> ParameterSummaryStore:
    return MemoryParameterSummaryStore(items={}, order=[])


@dataclass
class CachedParameterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterSummaryStore
    entries: dict[str, ParameterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterSummary]:
        return self.inner.list()


def new_cached_parameter_summary_store(
    inner: MemoryParameterSummaryStore,
    ttl: int,
    clock: Clock,
) -> ParameterSummaryStore:
    return CachedParameterSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterSummaryQuery:
    """Selects parameter summaries. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterSummary) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterSummary]) -> list[ParameterSummary]:
        matched: list[ParameterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_summaries(store: ParameterSummaryStore, query: ParameterSummaryQuery) -> list[ParameterSummary]:
    return query.apply(store.list())


class ParameterSummaryStep(Protocol):
    """One step of the parameter summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterSummary, value: float) -> float: ...


@dataclass
class TieredParameterSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentParameterSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ParameterSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentParameterSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterSummaryEngine:
    """Runs the parameter summary steps in order and keeps a trace of each."""

    steps: list[ParameterSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterSummary) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ParameterSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_summary_engine() -> ParameterSummaryEngine:
    return ParameterSummaryEngine(
        steps=[TieredParameterSummaryAdjuster(bounds=[1571.0, 7757.0], rates=[0.83, 0.97]), SegmentParameterSummaryAdjuster(factors={"south": 1.01}), PercentParameterSummaryAdjuster(percent=-2.5)],
        trace=[],
        floor=2.8,
        ceiling=87525.4,
    )


@dataclass
class ParameterSummaryService:
    """Moves parameter summaries through their life cycle and keeps a journal of what it did."""

    store: ParameterSummaryStore
    validator: ParameterSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ParameterSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter summary {code} not found")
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


def new_parameter_summary_service(store: ParameterSummaryStore, clock: Clock) -> ParameterSummaryService:
    return ParameterSummaryService(
        store=store,
        validator=default_parameter_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_summary_engine(),
    )


def normalize_parameter_summary_code(code: str) -> str:
    """Puts a parameter summary code in its canonical PS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PS-"):
        return clean
    return f"PS-{clean.replace(' ', '-')}"


def parameter_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def parameter_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
