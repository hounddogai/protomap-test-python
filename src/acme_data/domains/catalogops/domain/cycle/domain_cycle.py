"""Domain cycles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DomainCycleStatus(StrEnum):
    """Where a domain cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainCycle:
    """The record of a domain cycle and its current status."""

    code: str
    title: str
    threshold: float
    external_ref: str
    feature_name: str
    schema_version: int
    label: str
    description: str
    status: DomainCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainCycleStatus) -> bool:
        match self.status:
            case DomainCycleStatus.PLANNED:
                return next_ == DomainCycleStatus.COMPLETED or next_ == DomainCycleStatus.CANCELLED
            case DomainCycleStatus.SCHEDULED:
                return next_ == DomainCycleStatus.CANCELLED
            case DomainCycleStatus.IN_PROGRESS:
                return next_ == DomainCycleStatus.COMPLETED
            case DomainCycleStatus.COMPLETED:
                return next_ == DomainCycleStatus.CANCELLED
        return False

    def move_to(self, next_: DomainCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.schema_version) + self.threshold, 2)

    def copy(self) -> DomainCycle:
        return DomainCycle(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            schema_version=self.schema_version,
            label=self.label,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_domain_cycle(code: str, title: str) -> DomainCycle:
    """Starts a domain cycle in status planned."""
    return DomainCycle(
        code=code,
        title=title,
        threshold=0.0,
        external_ref="",
        feature_name="",
        schema_version=0,
        label="",
        description="",
        status=DomainCycleStatus.PLANNED,
    )


class DomainCycleRule(Protocol):
    """A rule a domain cycle must pass. Check returns its problems, or none."""

    def check(self, item: DomainCycle) -> list[str]: ...


@dataclass
class DomainCycleRequiredExternalRefRule:
    message: str

    def check(self, item: DomainCycle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainCycleTitleLengthRule:
    max_length: int

    def check(self, item: DomainCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainCycleCodePrefixRule:
    prefix: str

    def check(self, item: DomainCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainCycleValidator:
    """Runs every rule of a domain cycle."""

    rules: list[DomainCycleRule]

    def validate(self, item: DomainCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_cycle_validator() -> DomainCycleValidator:
    return DomainCycleValidator(
        rules=[DomainCycleRequiredExternalRefRule(message="domain cycle needs an entry"), DomainCycleTitleLengthRule(max_length=255), DomainCycleCodePrefixRule(prefix="X")],
    )


class DomainCycleStore(Protocol):
    """Keeps domain cycles by code."""

    def find(self, code: str) -> DomainCycle | None: ...

    def save(self, item: DomainCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainCycle]: ...


@dataclass
class MemoryDomainCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainCycle]
    order: list[str]

    def find(self, code: str) -> DomainCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainCycle) -> None:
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

    def list(self) -> list[DomainCycle]:
        out: list[DomainCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_cycle_store() -> DomainCycleStore:
    return MemoryDomainCycleStore(items={}, order=[])


@dataclass
class CachedDomainCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainCycleStore
    entries: dict[str, DomainCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainCycle]:
        return self.inner.list()


def new_cached_domain_cycle_store(inner: MemoryDomainCycleStore, ttl: int, clock: Clock) -> DomainCycleStore:
    return CachedDomainCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainCycleQuery:
    """Selects domain cycles. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainCycle]) -> list[DomainCycle]:
        matched: list[DomainCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_cycles(store: DomainCycleStore, query: DomainCycleQuery) -> list[DomainCycle]:
    return query.apply(store.list())


class DomainCycleAdjuster(Protocol):
    """One step of the domain cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainCycle, value: float) -> float: ...


@dataclass
class PercentDomainCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDomainCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDomainCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDomainCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DomainCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDomainCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDomainCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainCycleEngine:
    """Runs the domain cycle steps in order and keeps a trace of each."""

    steps: list[DomainCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainCycle) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[DomainCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_cycle_engine(flags: Registry) -> DomainCycleEngine:
    return DomainCycleEngine(
        steps=[PercentDomainCycleAdjuster(percent=-2.6), RoundingDomainCycleAdjuster(step=0.1), FlaggedDomainCycleAdjuster(flags=flags, flag="domain-cycle-strict", percent=-9.9), TitleDomainCycleAdjuster(factors={"south": 1.0}), MinimumDomainCycleAdjuster(minimum=18.7), TieredDomainCycleAdjuster(bounds=[3587.0, 5645.0], rates=[0.94, 0.82])],
        trace=[],
        floor=3.4,
        ceiling=73468.4,
    )


@dataclass
class DomainCycleView:
    """How screens and exports show a domain cycle."""

    code: str
    title: str
    threshold_text: str
    external_ref_text: str
    feature_name: str
    schema_version: str
    label_text: str
    description: str
    status_label: str


def to_domain_cycle_view(item: DomainCycle) -> DomainCycleView:
    return DomainCycleView(
        code=item.code,
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        external_ref_text=item.external_ref,
        feature_name=truncate(item.feature_name, 40),
        schema_version=str(item.schema_version),
        label_text=item.label,
        description=truncate(item.description, 120),
        status_label=f"{item.status}".upper(),
    )


def to_domain_cycle_views(items: list[DomainCycle]) -> list[DomainCycleView]:
    views: list[DomainCycleView] = []
    for item in items:
        views.append(to_domain_cycle_view(item))
    return views


def sum_domain_cycle_view(view: DomainCycleView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_threshold + float(parsed_schema_version)


def normalize_domain_cycle_code(code: str) -> str:
    """Puts a domain cycle code in its canonical DC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DC-"):
        return clean
    return f"DC-{clean.replace(' ', '-')}"


def domain_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_domain_cycle(score: float) -> str:
    """Names the band a domain cycle score falls in."""
    if score < 19.2:
        return "watch"
    if score < 37.1:
        return "low"
    if score < 55.3:
        return "high"
    if score < 68.7:
        return "elevated"
    return "critical"


def probe_domain_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
