"""Primary domain estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryDomainEstimateStatus(StrEnum):
    """Where a primary domain estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryDomainEstimate:
    """A primary domain estimate as the domain team keeps it."""

    code: str
    title: str
    sample_rate: float
    capacity: int
    revision: int
    freshness_hours: int
    tags: list[str]
    status: PrimaryDomainEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDomainEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDomainEstimateStatus) -> bool:
        match self.status:
            case PrimaryDomainEstimateStatus.REQUESTED:
                match next_:
                    case PrimaryDomainEstimateStatus.REVOKED | PrimaryDomainEstimateStatus.EXPIRED:
                        return True
                return False
            case PrimaryDomainEstimateStatus.GRANTED:
                return next_ == PrimaryDomainEstimateStatus.REVOKED or next_ == PrimaryDomainEstimateStatus.EXPIRED
            case PrimaryDomainEstimateStatus.REVOKED:
                match next_:
                    case PrimaryDomainEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDomainEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary domain estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.revision) * float(self.capacity), 2)

    def copy(self) -> PrimaryDomainEstimate:
        return PrimaryDomainEstimate(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            capacity=self.capacity,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_domain_estimate(code: str, title: str) -> PrimaryDomainEstimate:
    """Starts a primary domain estimate in status requested."""
    return PrimaryDomainEstimate(
        code=code,
        title=title,
        sample_rate=0.0,
        capacity=0,
        revision=0,
        freshness_hours=0,
        tags=[],
        status=PrimaryDomainEstimateStatus.REQUESTED,
    )


class PrimaryDomainEstimateRule(Protocol):
    """A rule a primary domain estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDomainEstimate) -> list[str]: ...


@dataclass
class PrimaryDomainEstimateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryDomainEstimate) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PrimaryDomainEstimateTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryDomainEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDomainEstimateTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryDomainEstimate) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryDomainEstimateValidator:
    """Runs every rule of a primary domain estimate."""

    rules: list[PrimaryDomainEstimateRule]

    def validate(self, item: PrimaryDomainEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDomainEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDomainEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_domain_estimate_validator() -> PrimaryDomainEstimateValidator:
    return PrimaryDomainEstimateValidator(
        rules=[PrimaryDomainEstimateFreshnessHoursRangeRule(min=64, max=86400), PrimaryDomainEstimateTitleLengthRule(max_length=64), PrimaryDomainEstimateTagsLimitRule(max_count=80, banned=["manual", "weighted", "tiered"])],
    )


class PrimaryDomainEstimateStore(Protocol):
    """Keeps primary domain estimates by code."""

    def find(self, code: str) -> PrimaryDomainEstimate | None: ...

    def save(self, item: PrimaryDomainEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDomainEstimate]: ...


@dataclass
class MemoryPrimaryDomainEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDomainEstimate]
    order: list[str]

    def find(self, code: str) -> PrimaryDomainEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDomainEstimate) -> None:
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

    def list(self) -> list[PrimaryDomainEstimate]:
        out: list[PrimaryDomainEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_domain_estimate_store() -> PrimaryDomainEstimateStore:
    return MemoryPrimaryDomainEstimateStore(items={}, order=[])


@dataclass
class CachedPrimaryDomainEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDomainEstimateStore
    entries: dict[str, PrimaryDomainEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDomainEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDomainEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDomainEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDomainEstimate]:
        return self.inner.list()


def new_cached_primary_domain_estimate_store(
    inner: MemoryPrimaryDomainEstimateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDomainEstimateStore:
    return CachedPrimaryDomainEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDomainEstimateQuery:
    """Selects primary domain estimates. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDomainEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDomainEstimate]) -> list[PrimaryDomainEstimate]:
        matched: list[PrimaryDomainEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_domain_estimates(
    store: PrimaryDomainEstimateStore,
    query: PrimaryDomainEstimateQuery,
) -> list[PrimaryDomainEstimate]:
    return query.apply(store.list())


class PrimaryDomainEstimateFactor(Protocol):
    """One step of the primary domain estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float: ...


@dataclass
class TieredPrimaryDomainEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitlePrimaryDomainEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryDomainEstimateFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentPrimaryDomainEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryDomainEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryDomainEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDomainEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryDomainEstimateEngine:
    """Runs the primary domain estimate steps in order and keeps a trace of each."""

    steps: list[PrimaryDomainEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryDomainEstimate) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PrimaryDomainEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_domain_estimate_engine(flags: Registry) -> PrimaryDomainEstimateEngine:
    return PrimaryDomainEstimateEngine(
        steps=[TieredPrimaryDomainEstimateAdjuster(bounds=[650.0, 3701.0, 4835.0], rates=[0.95, 1.06, 1.04]), TitlePrimaryDomainEstimateAdjuster(factors={"east": 1.04, "west": 1.3, "central": 1.22}), PrimaryDomainEstimateFreshnessHoursOffsetAdjuster(weight=1.83), PercentPrimaryDomainEstimateAdjuster(percent=1.3), FlaggedPrimaryDomainEstimateAdjuster(flags=flags, flag="primary-domain-estimate-rolling", percent=-3.8), CapPrimaryDomainEstimateAdjuster(cap=41745.0)],
        trace=[],
        floor=4.9,
        ceiling=5717.4,
    )


@dataclass
class PrimaryDomainEstimateCoordinator:
    """Moves primary domain estimates through their life cycle and keeps a journal of what it did."""

    store: PrimaryDomainEstimateStore
    validator: PrimaryDomainEstimateValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryDomainEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDomainEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDomainEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary domain estimate {code} not found")
        result = self.engine.run(item)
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


def new_primary_domain_estimate_coordinator(
    store: PrimaryDomainEstimateStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryDomainEstimateCoordinator:
    return PrimaryDomainEstimateCoordinator(
        store=store,
        validator=default_primary_domain_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_domain_estimate_engine(flags),
    )


def primary_domain_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def primary_domain_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_domain_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-domain-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_domain_estimate_code(code: str) -> str:
    """Puts a primary domain estimate code in its canonical PDE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDE-"):
        return clean
    return f"PDE-{clean.replace(' ', '-')}"
