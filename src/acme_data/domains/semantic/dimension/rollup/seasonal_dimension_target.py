"""Seasonal dimension targets: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalDimensionTargetStatus(StrEnum):
    """Where a seasonal dimension target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalDimensionTarget:
    """A seasonal dimension target. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    currency: str
    ceiling: float
    grace_days: int
    country: str
    budget: float
    model_id: str
    maximum: float
    status: SeasonalDimensionTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDimensionTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDimensionTargetStatus) -> bool:
        match self.status:
            case SeasonalDimensionTargetStatus.REQUESTED:
                return next_ == SeasonalDimensionTargetStatus.REVOKED or next_ == SeasonalDimensionTargetStatus.EXPIRED
            case SeasonalDimensionTargetStatus.GRANTED:
                match next_:
                    case SeasonalDimensionTargetStatus.REVOKED:
                        return True
                return False
            case SeasonalDimensionTargetStatus.REVOKED:
                return next_ == SeasonalDimensionTargetStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalDimensionTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal dimension target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) * self.budget, 2)

    def copy(self) -> SeasonalDimensionTarget:
        return SeasonalDimensionTarget(
            code=self.code,
            name=self.name,
            phone=self.phone,
            currency=self.currency,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            country=self.country,
            budget=self.budget,
            model_id=self.model_id,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_dimension_target(code: str, name: str) -> SeasonalDimensionTarget:
    """Starts a seasonal dimension target in status requested."""
    return SeasonalDimensionTarget(
        code=code,
        name=name,
        phone="",
        currency="",
        ceiling=0.0,
        grace_days=0,
        country="",
        budget=0.0,
        model_id="",
        maximum=0.0,
        status=SeasonalDimensionTargetStatus.REQUESTED,
    )


class SeasonalDimensionTargetRule(Protocol):
    """A rule a seasonal dimension target must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDimensionTarget) -> list[str]: ...


@dataclass
class SeasonalDimensionTargetRequiredPhoneRule:
    message: str

    def check(self, item: SeasonalDimensionTarget) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDimensionTargetPhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalDimensionTarget) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDimensionTargetMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDimensionTarget) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDimensionTargetValidator:
    """Runs every rule of a seasonal dimension target."""

    rules: list[SeasonalDimensionTargetRule]

    def validate(self, item: SeasonalDimensionTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDimensionTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDimensionTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_dimension_target_validator() -> SeasonalDimensionTargetValidator:
    return SeasonalDimensionTargetValidator(
        rules=[SeasonalDimensionTargetRequiredPhoneRule(message="seasonal dimension target needs this field"), SeasonalDimensionTargetPhoneLengthRule(max_length=86400), SeasonalDimensionTargetMaximumRangeRule(min=1.0, max=3801.7)],
    )


class SeasonalDimensionTargetStore(Protocol):
    """Keeps seasonal dimension targets by code."""

    def find(self, code: str) -> SeasonalDimensionTarget | None: ...

    def save(self, item: SeasonalDimensionTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDimensionTarget]: ...


@dataclass
class MemorySeasonalDimensionTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDimensionTarget]
    order: list[str]

    def find(self, code: str) -> SeasonalDimensionTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDimensionTarget) -> None:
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

    def list(self) -> list[SeasonalDimensionTarget]:
        out: list[SeasonalDimensionTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_dimension_target_store() -> SeasonalDimensionTargetStore:
    return MemorySeasonalDimensionTargetStore(items={}, order=[])


@dataclass
class CachedSeasonalDimensionTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDimensionTargetStore
    entries: dict[str, SeasonalDimensionTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDimensionTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDimensionTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDimensionTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDimensionTarget]:
        return self.inner.list()


def new_cached_seasonal_dimension_target_store(
    inner: MemorySeasonalDimensionTargetStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDimensionTargetStore:
    return CachedSeasonalDimensionTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDimensionTargetQuery:
    """Selects seasonal dimension targets. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDimensionTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDimensionTarget]) -> list[SeasonalDimensionTarget]:
        matched: list[SeasonalDimensionTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_dimension_targets(
    store: SeasonalDimensionTargetStore,
    query: SeasonalDimensionTargetQuery,
) -> list[SeasonalDimensionTarget]:
    return query.apply(store.list())


class SeasonalDimensionTargetFactor(Protocol):
    """One step of the seasonal dimension target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDimensionTarget, value: float) -> float: ...


@dataclass
class PercentSeasonalDimensionTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalDimensionTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalDimensionTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDimensionTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalDimensionTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDimensionTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalDimensionTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalDimensionTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalDimensionTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDimensionTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalDimensionTargetEngine:
    """Runs the seasonal dimension target steps in order and keeps a trace of each."""

    steps: list[SeasonalDimensionTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalDimensionTarget) -> float:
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

    def evaluate_all(self, items: list[SeasonalDimensionTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_dimension_target_engine(flags: Registry) -> SeasonalDimensionTargetEngine:
    return SeasonalDimensionTargetEngine(
        steps=[PercentSeasonalDimensionTargetAdjuster(percent=24.7), FlaggedSeasonalDimensionTargetAdjuster(flags=flags, flag="seasonal-dimension-target-tiered", percent=7.2), MinimumSeasonalDimensionTargetAdjuster(minimum=14.0), RoundingSeasonalDimensionTargetAdjuster(step=0.05), TieredSeasonalDimensionTargetAdjuster(bounds=[400.0, 9925.0], rates=[0.84, 0.86])],
        trace=[],
        floor=1.5,
        ceiling=83985.8,
    )


@dataclass
class SeasonalDimensionTargetReport:
    """Totals of seasonal dimension targets by country."""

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


def build_seasonal_dimension_target_report(
    title: str,
    items: list[SeasonalDimensionTarget],
    clock: Clock,
) -> SeasonalDimensionTargetReport:
    groups: dict[str, list[SeasonalDimensionTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalDimensionTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return SeasonalDimensionTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalDimensionTargetManager:
    """Moves seasonal dimension targets through their life cycle and keeps a journal of what it did."""

    store: SeasonalDimensionTargetStore
    validator: SeasonalDimensionTargetValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalDimensionTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension target {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDimensionTargetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDimensionTargetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal dimension target {code} not found")
        result = self.engine.price(item)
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


def new_seasonal_dimension_target_manager(
    store: SeasonalDimensionTargetStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalDimensionTargetManager:
    return SeasonalDimensionTargetManager(
        store=store,
        validator=default_seasonal_dimension_target_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_dimension_target_engine(flags),
    )


def classify_seasonal_dimension_target(score: float) -> str:
    """Names the band a seasonal dimension target score falls in."""
    if score < 32.0:
        return "minimal"
    if score < 63.6:
        return "elevated"
    if score < 89.9:
        return "low"
    return "ok"


def seasonal_dimension_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_seasonal_dimension_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
