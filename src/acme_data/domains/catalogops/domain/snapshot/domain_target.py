"""Domain targets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class DomainTargetStatus(StrEnum):
    """Where a domain target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DomainTarget:
    """One domain target, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    model_id: str
    duration_minutes: int
    sample_rate: float
    segment: str
    status: DomainTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DomainTargetStatus) -> bool:
        match self.status:
            case DomainTargetStatus.DRAFT:
                match next_:
                    case DomainTargetStatus.PENDING | DomainTargetStatus.ACTIVE:
                        return True
                return False
            case DomainTargetStatus.PENDING:
                match next_:
                    case DomainTargetStatus.ACTIVE:
                        return True
                return False
            case DomainTargetStatus.ACTIVE:
                match next_:
                    case DomainTargetStatus.SUSPENDED | DomainTargetStatus.CLOSED:
                        return True
                return False
            case DomainTargetStatus.SUSPENDED:
                return next_ == DomainTargetStatus.CLOSED
        return False

    def move_to(self, next_: DomainTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) * self.sample_rate, 2)

    def copy(self) -> DomainTarget:
        return DomainTarget(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_domain_target(code: str, label: str) -> DomainTarget:
    """Starts a domain target in status draft."""
    return DomainTarget(
        code=code,
        label=label,
        dataset_id="",
        model_id="",
        duration_minutes=0,
        sample_rate=0.0,
        segment="",
        status=DomainTargetStatus.DRAFT,
    )


class DomainTargetRule(Protocol):
    """A rule a domain target must pass. Check returns its problems, or none."""

    def check(self, item: DomainTarget) -> list[str]: ...


@dataclass
class DomainTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DomainTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class DomainTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: DomainTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainTargetDatasetIdLengthRule:
    max_length: int

    def check(self, item: DomainTarget) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainTargetSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DomainTarget) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class DomainTargetRequiredModelIdRule:
    message: str

    def check(self, item: DomainTarget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainTargetModelIdLengthRule:
    max_length: int

    def check(self, item: DomainTarget) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainTargetValidator:
    """Runs every rule of a domain target."""

    rules: list[DomainTargetRule]

    def validate(self, item: DomainTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_target_validator() -> DomainTargetValidator:
    return DomainTargetValidator(
        rules=[DomainTargetAllowedCodeRule(allowed=[]), DomainTargetRequiredDatasetIdRule(message="domain target needs a value"), DomainTargetDatasetIdLengthRule(max_length=16), DomainTargetSampleRateRangeRule(min=4.8, max=1712.7), DomainTargetRequiredModelIdRule(message="domain target needs this field"), DomainTargetModelIdLengthRule(max_length=64)],
    )


class DomainTargetStore(Protocol):
    """Keeps domain targets by code."""

    def find(self, code: str) -> DomainTarget | None: ...

    def save(self, item: DomainTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainTarget]: ...


@dataclass
class MemoryDomainTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainTarget]
    order: list[str]

    def find(self, code: str) -> DomainTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainTarget) -> None:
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

    def list(self) -> list[DomainTarget]:
        out: list[DomainTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_target_store() -> DomainTargetStore:
    return MemoryDomainTargetStore(items={}, order=[])


@dataclass
class CachedDomainTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainTargetStore
    entries: dict[str, DomainTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainTarget]:
        return self.inner.list()


def new_cached_domain_target_store(inner: MemoryDomainTargetStore, ttl: int, clock: Clock) -> DomainTargetStore:
    return CachedDomainTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainTargetQuery:
    """Selects domain targets. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainTarget]) -> list[DomainTarget]:
        matched: list[DomainTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_targets(store: DomainTargetStore, query: DomainTargetQuery) -> list[DomainTarget]:
    return query.apply(store.list())


class DomainTargetModifier(Protocol):
    """One step of the domain target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainTarget, value: float) -> float: ...


@dataclass
class MinimumDomainTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainTargetSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DomainTarget, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedDomainTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDomainTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainTargetEngine:
    """Runs the domain target steps in order and keeps a trace of each."""

    steps: list[DomainTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainTarget) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DomainTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_target_engine(flags: Registry) -> DomainTargetEngine:
    return DomainTargetEngine(
        steps=[MinimumDomainTargetAdjuster(minimum=17.9), DomainTargetSampleRateOffsetAdjuster(weight=0.6), FlaggedDomainTargetAdjuster(flags=flags, flag="domain-target-scheduled", percent=1.8), PercentDomainTargetAdjuster(percent=13.5)],
        trace=[],
        floor=2.5,
        ceiling=43274.5,
    )


@dataclass
class DomainTargetService:
    """Moves domain targets through their life cycle and keeps a journal of what it did."""

    store: DomainTargetStore
    validator: DomainTargetValidator
    clock: Clock
    journal: list[str]
    engine: DomainTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain target {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_domain_target_service(store: DomainTargetStore, clock: Clock, flags: Registry) -> DomainTargetService:
    return DomainTargetService(
        store=store,
        validator=default_domain_target_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_target_engine(flags),
    )


def domain_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29377.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29377.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_domain_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def domain_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
