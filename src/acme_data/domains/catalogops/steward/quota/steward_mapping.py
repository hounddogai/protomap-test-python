"""Steward mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StewardMappingStatus(StrEnum):
    """Where a steward mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StewardMapping:
    """A steward mapping. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    pinned: bool
    rate: float
    job_id: str
    attributes: dict[str, str]
    source: str
    threshold: float
    status: StewardMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StewardMappingStatus) -> bool:
        match self.status:
            case StewardMappingStatus.NEW:
                match next_:
                    case StewardMappingStatus.FAILED:
                        return True
                return False
            case StewardMappingStatus.QUEUED:
                return next_ == StewardMappingStatus.RUNNING
            case StewardMappingStatus.RUNNING:
                match next_:
                    case StewardMappingStatus.DONE | StewardMappingStatus.FAILED:
                        return True
                return False
            case StewardMappingStatus.DONE:
                match next_:
                    case StewardMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward mapping'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(self.threshold - self.rate, 2)

    def copy(self) -> StewardMapping:
        return StewardMapping(
            code=self.code,
            name=self.name,
            weight=self.weight,
            pinned=self.pinned,
            rate=self.rate,
            job_id=self.job_id,
            attributes=self.attributes,
            source=self.source,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_steward_mapping(code: str, name: str) -> StewardMapping:
    """Starts a steward mapping in status new."""
    return StewardMapping(
        code=code,
        name=name,
        weight=0.0,
        pinned=False,
        rate=0.0,
        job_id="",
        attributes={},
        source="",
        threshold=0.0,
        status=StewardMappingStatus.NEW,
    )


class StewardMappingRule(Protocol):
    """A rule a steward mapping must pass. Check returns its problems, or none."""

    def check(self, item: StewardMapping) -> list[str]: ...


@dataclass
class StewardMappingCodePrefixRule:
    prefix: str

    def check(self, item: StewardMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardMappingRequiredSourceRule:
    message: str

    def check(self, item: StewardMapping) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardMappingRequiredNameRule:
    message: str

    def check(self, item: StewardMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardMappingRateRangeRule:
    min: float
    max: float

    def check(self, item: StewardMapping) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class StewardMappingValidator:
    """Runs every rule of a steward mapping."""

    rules: list[StewardMappingRule]

    def validate(self, item: StewardMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_mapping_validator() -> StewardMappingValidator:
    return StewardMappingValidator(
        rules=[StewardMappingCodePrefixRule(prefix="X"), StewardMappingRequiredSourceRule(message="steward mapping needs this field"), StewardMappingRequiredNameRule(message="steward mapping needs an entry"), StewardMappingRateRangeRule(min=2.5, max=1014.5)],
    )


class StewardMappingStore(Protocol):
    """Keeps steward mappings by code."""

    def find(self, code: str) -> StewardMapping | None: ...

    def save(self, item: StewardMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardMapping]: ...


@dataclass
class MemoryStewardMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardMapping]
    order: list[str]

    def find(self, code: str) -> StewardMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardMapping) -> None:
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

    def list(self) -> list[StewardMapping]:
        out: list[StewardMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_mapping_store() -> StewardMappingStore:
    return MemoryStewardMappingStore(items={}, order=[])


@dataclass
class CachedStewardMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardMappingStore
    entries: dict[str, StewardMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardMapping]:
        return self.inner.list()


def new_cached_steward_mapping_store(
    inner: MemoryStewardMappingStore,
    ttl: int,
    clock: Clock,
) -> StewardMappingStore:
    return CachedStewardMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardMappingQuery:
    """Selects steward mappings. Empty fields match all."""

    source: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardMapping]) -> list[StewardMapping]:
        matched: list[StewardMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_mappings(store: StewardMappingStore, query: StewardMappingQuery) -> list[StewardMapping]:
    return query.apply(store.list())


class StewardMappingAdjuster(Protocol):
    """One step of the steward mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardMapping, value: float) -> float: ...


@dataclass
class FlaggedStewardMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStewardMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStewardMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardMappingWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: StewardMapping, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class StewardMappingEngine:
    """Runs the steward mapping steps in order and keeps a trace of each."""

    steps: list[StewardMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardMapping) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[StewardMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_mapping_engine(flags: Registry) -> StewardMappingEngine:
    return StewardMappingEngine(
        steps=[FlaggedStewardMappingAdjuster(flags=flags, flag="steward-mapping-rolling", percent=9.1), CapStewardMappingAdjuster(cap=42210.0), MinimumStewardMappingAdjuster(minimum=27.3), StewardMappingWeightOffsetAdjuster(weight=1.13)],
        trace=[],
        floor=0.4,
        ceiling=10428.6,
    )


@dataclass
class StewardMappingView:
    """How screens and exports show a steward mapping."""

    code: str
    name: str
    weight: str
    pinned: str
    rate: str
    job_id: str
    source: str
    threshold: str
    status_label: str


def to_steward_mapping_view(item: StewardMapping) -> StewardMappingView:
    return StewardMappingView(
        code=item.code,
        name=item.name,
        weight=format(item.weight, ".2f"),
        pinned=f"{item.pinned}",
        rate=format(item.rate, ".2f"),
        job_id=item.job_id,
        source=truncate(item.source, 120),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_mapping_views(items: list[StewardMapping]) -> list[StewardMappingView]:
    views: list[StewardMappingView] = []
    for item in items:
        views.append(to_steward_mapping_view(item))
    return views


def sum_steward_mapping_view(view: StewardMappingView) -> float:
    parsed_weight = float(view.weight)
    parsed_rate = float(view.rate)
    parsed_threshold = float(view.threshold)
    return parsed_weight + parsed_rate + parsed_threshold


@dataclass
class StewardMappingReport:
    """Totals of steward mappings by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_steward_mapping_report(title: str, items: list[StewardMapping], clock: Clock) -> StewardMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return StewardMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardMappingService:
    """Moves steward mappings through their life cycle and keeps a journal of what it did."""

    store: StewardMappingStore
    validator: StewardMappingValidator
    clock: Clock
    journal: list[str]
    engine: StewardMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward mapping {code} not found")
        result = self.engine.run(item)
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


def new_steward_mapping_service(store: StewardMappingStore, clock: Clock, flags: Registry) -> StewardMappingService:
    return StewardMappingService(
        store=store,
        validator=default_steward_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_mapping_engine(flags),
    )


def probe_steward_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def steward_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89675.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89675.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_steward_mapping_code(code: str) -> str:
    """Puts a steward mapping code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"
