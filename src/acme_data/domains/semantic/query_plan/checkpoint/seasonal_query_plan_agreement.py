"""Seasonal query plan agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class SeasonalQueryPlanAgreementStatus(StrEnum):
    """Where a seasonal query plan agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalQueryPlanAgreement:
    """The record of a seasonal query plan agreement and its current status."""

    code: str
    title: str
    ceiling: float
    unit: str
    owner_team: str
    capacity: int
    segment: str
    null_ratio: float
    label: str
    rate: float
    status: SeasonalQueryPlanAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryPlanAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryPlanAgreementStatus) -> bool:
        match self.status:
            case SeasonalQueryPlanAgreementStatus.OPEN:
                match next_:
                    case SeasonalQueryPlanAgreementStatus.RESOLVED | SeasonalQueryPlanAgreementStatus.ARCHIVED:
                        return True
                return False
            case SeasonalQueryPlanAgreementStatus.IN_REVIEW:
                match next_:
                    case SeasonalQueryPlanAgreementStatus.REOPENED:
                        return True
                return False
            case SeasonalQueryPlanAgreementStatus.RESOLVED:
                return next_ == SeasonalQueryPlanAgreementStatus.ARCHIVED
            case SeasonalQueryPlanAgreementStatus.REOPENED:
                return next_ == SeasonalQueryPlanAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalQueryPlanAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query plan agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal query plan agreement'} {self.code}"

    def net_total(self) -> float:
        return round(self.ceiling - self.null_ratio, 2)

    def copy(self) -> SeasonalQueryPlanAgreement:
        return SeasonalQueryPlanAgreement(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            unit=self.unit,
            owner_team=self.owner_team,
            capacity=self.capacity,
            segment=self.segment,
            null_ratio=self.null_ratio,
            label=self.label,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_query_plan_agreement(code: str, title: str) -> SeasonalQueryPlanAgreement:
    """Starts a seasonal query plan agreement in status open."""
    return SeasonalQueryPlanAgreement(
        code=code,
        title=title,
        ceiling=0.0,
        unit="",
        owner_team="",
        capacity=0,
        segment="",
        null_ratio=0.0,
        label="",
        rate=0.0,
        status=SeasonalQueryPlanAgreementStatus.OPEN,
    )


class SeasonalQueryPlanAgreementRule(Protocol):
    """A rule a seasonal query plan agreement must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryPlanAgreement) -> list[str]: ...


@dataclass
class SeasonalQueryPlanAgreementRequiredOwnerTeamRule:
    message: str

    def check(self, item: SeasonalQueryPlanAgreement) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryPlanAgreementNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQueryPlanAgreement) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQueryPlanAgreementUnitLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryPlanAgreement) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryPlanAgreementOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryPlanAgreement) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryPlanAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQueryPlanAgreement) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQueryPlanAgreementValidator:
    """Runs every rule of a seasonal query plan agreement."""

    rules: list[SeasonalQueryPlanAgreementRule]

    def validate(self, item: SeasonalQueryPlanAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQueryPlanAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryPlanAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_plan_agreement_validator() -> SeasonalQueryPlanAgreementValidator:
    return SeasonalQueryPlanAgreementValidator(
        rules=[SeasonalQueryPlanAgreementRequiredOwnerTeamRule(message="seasonal query plan agreement needs this field"), SeasonalQueryPlanAgreementNullRatioRangeRule(min=5.8, max=1034.1), SeasonalQueryPlanAgreementUnitLengthRule(max_length=64), SeasonalQueryPlanAgreementOwnerTeamLengthRule(max_length=80), SeasonalQueryPlanAgreementCeilingRangeRule(min=7.9, max=3487.6)],
    )


class SeasonalQueryPlanAgreementStore(Protocol):
    """Keeps seasonal query plan agreements by code."""

    def find(self, code: str) -> SeasonalQueryPlanAgreement | None: ...

    def save(self, item: SeasonalQueryPlanAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryPlanAgreement]: ...


@dataclass
class MemorySeasonalQueryPlanAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryPlanAgreement]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryPlanAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryPlanAgreement) -> None:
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

    def list(self) -> list[SeasonalQueryPlanAgreement]:
        out: list[SeasonalQueryPlanAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_plan_agreement_store() -> SeasonalQueryPlanAgreementStore:
    return MemorySeasonalQueryPlanAgreementStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryPlanAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryPlanAgreementStore
    entries: dict[str, SeasonalQueryPlanAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryPlanAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryPlanAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryPlanAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryPlanAgreement]:
        return self.inner.list()


def new_cached_seasonal_query_plan_agreement_store(
    inner: MemorySeasonalQueryPlanAgreementStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryPlanAgreementStore:
    return CachedSeasonalQueryPlanAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryPlanAgreementQuery:
    """Selects seasonal query plan agreements. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryPlanAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryPlanAgreement]) -> list[SeasonalQueryPlanAgreement]:
        matched: list[SeasonalQueryPlanAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_plan_agreements(
    store: SeasonalQueryPlanAgreementStore,
    query: SeasonalQueryPlanAgreementQuery,
) -> list[SeasonalQueryPlanAgreement]:
    return query.apply(store.list())


class SeasonalQueryPlanAgreementStep(Protocol):
    """One step of the seasonal query plan agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float: ...


@dataclass
class PercentSeasonalQueryPlanAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalQueryPlanAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitSeasonalQueryPlanAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalQueryPlanAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalQueryPlanAgreementRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class CapSeasonalQueryPlanAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalQueryPlanAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalQueryPlanAgreementEngine:
    """Runs the seasonal query plan agreement steps in order and keeps a trace of each."""

    steps: list[SeasonalQueryPlanAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalQueryPlanAgreement) -> float:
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

    def evaluate_all(self, items: list[SeasonalQueryPlanAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_query_plan_agreement_engine(flags: Registry) -> SeasonalQueryPlanAgreementEngine:
    return SeasonalQueryPlanAgreementEngine(
        steps=[PercentSeasonalQueryPlanAgreementAdjuster(percent=14.6), FlaggedSeasonalQueryPlanAgreementAdjuster(flags=flags, flag="seasonal-query-plan-agreement-capped", percent=-4.3), UnitSeasonalQueryPlanAgreementAdjuster(factors={"south": 0.99, "west": 0.77, "online": 0.99}), TieredSeasonalQueryPlanAgreementAdjuster(bounds=[2316.0, 3710.0, 3898.0, 6260.0], rates=[0.98, 0.97, 0.89, 1.18]), SeasonalQueryPlanAgreementRateOffsetAdjuster(weight=0.46), CapSeasonalQueryPlanAgreementAdjuster(cap=17433.0)],
        trace=[],
        floor=1.1,
        ceiling=35468.0,
    )


@dataclass
class SeasonalQueryPlanAgreementDesk:
    """Moves seasonal query plan agreements through their life cycle and keeps a journal of what it did."""

    store: SeasonalQueryPlanAgreementStore
    validator: SeasonalQueryPlanAgreementValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalQueryPlanAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalQueryPlanAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalQueryPlanAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan agreement {code} not found")
        result = self.engine.run(item)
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


def new_seasonal_query_plan_agreement_desk(
    store: SeasonalQueryPlanAgreementStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalQueryPlanAgreementDesk:
    return SeasonalQueryPlanAgreementDesk(
        store=store,
        validator=default_seasonal_query_plan_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_query_plan_agreement_engine(flags),
    )


def seasonal_query_plan_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48561.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48561.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_query_plan_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
