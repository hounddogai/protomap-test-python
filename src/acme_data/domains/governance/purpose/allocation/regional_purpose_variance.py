"""Regional purpose variances: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RegionalPurposeVarianceStatus(StrEnum):
    """Where a regional purpose variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalPurposeVariance:
    """One regional purpose variance, with what the planners need to act on it."""

    code: str
    label: str
    sequence: int
    margin: float
    ratio: float
    amount: float
    external_ref: str
    maximum: float
    drift: float
    status: RegionalPurposeVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPurposeVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalPurposeVarianceStatus) -> bool:
        match self.status:
            case RegionalPurposeVarianceStatus.CREATED:
                match next_:
                    case RegionalPurposeVarianceStatus.VALIDATED | RegionalPurposeVarianceStatus.PUBLISHED:
                        return True
                return False
            case RegionalPurposeVarianceStatus.VALIDATED:
                return next_ == RegionalPurposeVarianceStatus.PUBLISHED
            case RegionalPurposeVarianceStatus.PUBLISHED:
                return next_ == RegionalPurposeVarianceStatus.RETIRED
        return False

    def move_to(self, next_: RegionalPurposeVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional purpose variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(self.maximum - self.ratio, 2)

    def copy(self) -> RegionalPurposeVariance:
        return RegionalPurposeVariance(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            margin=self.margin,
            ratio=self.ratio,
            amount=self.amount,
            external_ref=self.external_ref,
            maximum=self.maximum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_purpose_variance(code: str, label: str) -> RegionalPurposeVariance:
    """Starts a regional purpose variance in status created."""
    return RegionalPurposeVariance(
        code=code,
        label=label,
        sequence=0,
        margin=0.0,
        ratio=0.0,
        amount=0.0,
        external_ref="",
        maximum=0.0,
        drift=0.0,
        status=RegionalPurposeVarianceStatus.CREATED,
    )


class RegionalPurposeVarianceRule(Protocol):
    """A rule a regional purpose variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPurposeVariance) -> list[str]: ...


@dataclass
class RegionalPurposeVarianceCodePrefixRule:
    prefix: str

    def check(self, item: RegionalPurposeVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalPurposeVarianceAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalPurposeVariance) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RegionalPurposeVarianceRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalPurposeVariance) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalPurposeVarianceValidator:
    """Runs every rule of a regional purpose variance."""

    rules: list[RegionalPurposeVarianceRule]

    def validate(self, item: RegionalPurposeVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalPurposeVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPurposeVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_purpose_variance_validator() -> RegionalPurposeVarianceValidator:
    return RegionalPurposeVarianceValidator(
        rules=[RegionalPurposeVarianceCodePrefixRule(prefix="X"), RegionalPurposeVarianceAmountRangeRule(min=0.2, max=1006.7), RegionalPurposeVarianceRatioRangeRule(min=9.2, max=1828.2)],
    )


class RegionalPurposeVarianceStore(Protocol):
    """Keeps regional purpose variances by code."""

    def find(self, code: str) -> RegionalPurposeVariance | None: ...

    def save(self, item: RegionalPurposeVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPurposeVariance]: ...


@dataclass
class MemoryRegionalPurposeVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPurposeVariance]
    order: list[str]

    def find(self, code: str) -> RegionalPurposeVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPurposeVariance) -> None:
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

    def list(self) -> list[RegionalPurposeVariance]:
        out: list[RegionalPurposeVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_purpose_variance_store() -> RegionalPurposeVarianceStore:
    return MemoryRegionalPurposeVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalPurposeVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPurposeVarianceStore
    entries: dict[str, RegionalPurposeVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPurposeVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPurposeVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPurposeVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPurposeVariance]:
        return self.inner.list()


def new_cached_regional_purpose_variance_store(
    inner: MemoryRegionalPurposeVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalPurposeVarianceStore:
    return CachedRegionalPurposeVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPurposeVarianceQuery:
    """Selects regional purpose variances. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPurposeVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPurposeVariance]) -> list[RegionalPurposeVariance]:
        matched: list[RegionalPurposeVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_purpose_variances(
    store: RegionalPurposeVarianceStore,
    query: RegionalPurposeVarianceQuery,
) -> list[RegionalPurposeVariance]:
    return query.apply(store.list())


class RegionalPurposeVarianceAdjuster(Protocol):
    """One step of the regional purpose variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float: ...


@dataclass
class RegionalPurposeVarianceDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentRegionalPurposeVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalPurposeVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRegionalPurposeVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalPurposeVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalPurposeVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalPurposeVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalPurposeVarianceEngine:
    """Runs the regional purpose variance steps in order and keeps a trace of each."""

    steps: list[RegionalPurposeVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalPurposeVariance) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RegionalPurposeVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_purpose_variance_engine(flags: Registry) -> RegionalPurposeVarianceEngine:
    return RegionalPurposeVarianceEngine(
        steps=[RegionalPurposeVarianceDriftOffsetAdjuster(weight=0.55), PercentRegionalPurposeVarianceAdjuster(percent=-8.1), TieredRegionalPurposeVarianceAdjuster(bounds=[4399.0, 4692.0, 7380.0], rates=[0.92, 1.07, 0.9]), CapRegionalPurposeVarianceAdjuster(cap=4848.0), RoundingRegionalPurposeVarianceAdjuster(step=5.0), FlaggedRegionalPurposeVarianceAdjuster(flags=flags, flag="regional-purpose-variance-regional", percent=-4.0)],
        trace=[],
        floor=0.4,
        ceiling=85451.6,
    )


@dataclass
class RegionalPurposeVarianceService:
    """Moves regional purpose variances through their life cycle and keeps a journal of what it did."""

    store: RegionalPurposeVarianceStore
    validator: RegionalPurposeVarianceValidator
    clock: Clock
    journal: list[str]
    engine: RegionalPurposeVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional purpose variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalPurposeVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional purpose variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalPurposeVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional purpose variance {code} not found")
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


def new_regional_purpose_variance_service(
    store: RegionalPurposeVarianceStore,
    clock: Clock,
    flags: Registry,
) -> RegionalPurposeVarianceService:
    return RegionalPurposeVarianceService(
        store=store,
        validator=default_regional_purpose_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_purpose_variance_engine(flags),
    )


def normalize_regional_purpose_variance_code(code: str) -> str:
    """Puts a regional purpose variance code in its canonical RPV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPV-"):
        return clean
    return f"RPV-{clean.replace(' ', '-')}"


def regional_purpose_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
