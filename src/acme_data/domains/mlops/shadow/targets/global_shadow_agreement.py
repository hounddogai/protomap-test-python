"""Global shadow agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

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


class GlobalShadowAgreementStatus(StrEnum):
    """Where a global shadow agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalShadowAgreement:
    """A global shadow agreement as the shadow team keeps it."""

    code: str
    label: str
    name: str
    sample_rate: float
    batch_size: int
    status: GlobalShadowAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalShadowAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalShadowAgreementStatus) -> bool:
        match self.status:
            case GlobalShadowAgreementStatus.PLANNED:
                match next_:
                    case GlobalShadowAgreementStatus.IN_PROGRESS | GlobalShadowAgreementStatus.CANCELLED:
                        return True
                return False
            case GlobalShadowAgreementStatus.SCHEDULED:
                match next_:
                    case GlobalShadowAgreementStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalShadowAgreementStatus.IN_PROGRESS:
                return next_ == GlobalShadowAgreementStatus.CANCELLED
            case GlobalShadowAgreementStatus.COMPLETED:
                match next_:
                    case GlobalShadowAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalShadowAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global shadow agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) - self.sample_rate, 2)

    def copy(self) -> GlobalShadowAgreement:
        return GlobalShadowAgreement(
            code=self.code,
            label=self.label,
            name=self.name,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_shadow_agreement(code: str, label: str) -> GlobalShadowAgreement:
    """Starts a global shadow agreement in status planned."""
    return GlobalShadowAgreement(
        code=code,
        label=label,
        name="",
        sample_rate=0.0,
        batch_size=0,
        status=GlobalShadowAgreementStatus.PLANNED,
    )


class GlobalShadowAgreementRule(Protocol):
    """A rule a global shadow agreement must pass. Check returns its problems, or none."""

    def check(self, item: GlobalShadowAgreement) -> list[str]: ...


@dataclass
class GlobalShadowAgreementCodeLengthRule:
    max_length: int

    def check(self, item: GlobalShadowAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowAgreementNameLengthRule:
    max_length: int

    def check(self, item: GlobalShadowAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowAgreementSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalShadowAgreement) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class GlobalShadowAgreementValidator:
    """Runs every rule of a global shadow agreement."""

    rules: list[GlobalShadowAgreementRule]

    def validate(self, item: GlobalShadowAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalShadowAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalShadowAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_shadow_agreement_validator() -> GlobalShadowAgreementValidator:
    return GlobalShadowAgreementValidator(
        rules=[GlobalShadowAgreementCodeLengthRule(max_length=16), GlobalShadowAgreementNameLengthRule(max_length=255), GlobalShadowAgreementSampleRateRangeRule(min=1.8, max=2343.1)],
    )


class GlobalShadowAgreementStore(Protocol):
    """Keeps global shadow agreements by code."""

    def find(self, code: str) -> GlobalShadowAgreement | None: ...

    def save(self, item: GlobalShadowAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalShadowAgreement]: ...


@dataclass
class MemoryGlobalShadowAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalShadowAgreement]
    order: list[str]

    def find(self, code: str) -> GlobalShadowAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalShadowAgreement) -> None:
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

    def list(self) -> list[GlobalShadowAgreement]:
        out: list[GlobalShadowAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_shadow_agreement_store() -> GlobalShadowAgreementStore:
    return MemoryGlobalShadowAgreementStore(items={}, order=[])


@dataclass
class CachedGlobalShadowAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalShadowAgreementStore
    entries: dict[str, GlobalShadowAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalShadowAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalShadowAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalShadowAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalShadowAgreement]:
        return self.inner.list()


def new_cached_global_shadow_agreement_store(
    inner: MemoryGlobalShadowAgreementStore,
    ttl: int,
    clock: Clock,
) -> GlobalShadowAgreementStore:
    return CachedGlobalShadowAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalShadowAgreementQuery:
    """Selects global shadow agreements. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalShadowAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalShadowAgreement]) -> list[GlobalShadowAgreement]:
        matched: list[GlobalShadowAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_shadow_agreements(
    store: GlobalShadowAgreementStore,
    query: GlobalShadowAgreementQuery,
) -> list[GlobalShadowAgreement]:
    return query.apply(store.list())


class GlobalShadowAgreementAdjuster(Protocol):
    """One step of the global shadow agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalShadowAgreement, value: float) -> float: ...


@dataclass
class LabelGlobalShadowAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalShadowAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalShadowAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalShadowAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalShadowAgreementSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: GlobalShadowAgreement, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumGlobalShadowAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalShadowAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalShadowAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalShadowAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalShadowAgreementEngine:
    """Runs the global shadow agreement steps in order and keeps a trace of each."""

    steps: list[GlobalShadowAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalShadowAgreement) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[GlobalShadowAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_shadow_agreement_engine(flags: Registry) -> GlobalShadowAgreementEngine:
    return GlobalShadowAgreementEngine(
        steps=[LabelGlobalShadowAgreementAdjuster(factors={"east": 0.8, "south": 0.75}), FlaggedGlobalShadowAgreementAdjuster(flags=flags, flag="global-shadow-agreement-rolling", percent=-1.0), GlobalShadowAgreementSampleRateOffsetAdjuster(weight=1.99), MinimumGlobalShadowAgreementAdjuster(minimum=16.7), TieredGlobalShadowAgreementAdjuster(bounds=[823.0, 5498.0, 6775.0], rates=[0.86, 1.18, 1.02])],
        trace=[],
        floor=4.0,
        ceiling=79318.6,
    )


@dataclass
class GlobalShadowAgreementWorkflow:
    """Moves global shadow agreements through their life cycle and keeps a journal of what it did."""

    store: GlobalShadowAgreementStore
    validator: GlobalShadowAgreementValidator
    clock: Clock
    journal: list[str]
    engine: GlobalShadowAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global shadow agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalShadowAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global shadow agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalShadowAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global shadow agreement {code} not found")
        result = self.engine.price(item)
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


def new_global_shadow_agreement_workflow(
    store: GlobalShadowAgreementStore,
    clock: Clock,
    flags: Registry,
) -> GlobalShadowAgreementWorkflow:
    return GlobalShadowAgreementWorkflow(
        store=store,
        validator=default_global_shadow_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_global_shadow_agreement_engine(flags),
    )


def probe_global_shadow_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-shadow-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def global_shadow_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
