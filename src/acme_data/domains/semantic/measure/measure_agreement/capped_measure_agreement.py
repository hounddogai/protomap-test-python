"""Capped measure agreements: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedMeasureAgreementStatus(StrEnum):
    """Where a capped measure agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedMeasureAgreement:
    """The record of a capped measure agreement and its current status."""

    code: str
    title: str
    freshness_hours: int
    ceiling: float
    grace_days: int
    duration_minutes: int
    rate: float
    discount: float
    country: str
    timezone: str
    limit: int
    status: CappedMeasureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMeasureAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedMeasureAgreementStatus) -> bool:
        match self.status:
            case CappedMeasureAgreementStatus.IDLE:
                match next_:
                    case CappedMeasureAgreementStatus.READY:
                        return True
                return False
            case CappedMeasureAgreementStatus.WARMING:
                match next_:
                    case CappedMeasureAgreementStatus.READY | CappedMeasureAgreementStatus.STOPPED:
                        return True
                return False
            case CappedMeasureAgreementStatus.READY:
                match next_:
                    case CappedMeasureAgreementStatus.DRAINING:
                        return True
                return False
            case CappedMeasureAgreementStatus.DRAINING:
                return next_ == CappedMeasureAgreementStatus.STOPPED
        return False

    def move_to(self, next_: CappedMeasureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped measure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped measure agreement'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.limit) + self.ceiling, 2)

    def copy(self) -> CappedMeasureAgreement:
        return CappedMeasureAgreement(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            discount=self.discount,
            country=self.country,
            timezone=self.timezone,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_measure_agreement(code: str, title: str) -> CappedMeasureAgreement:
    """Starts a capped measure agreement in status idle."""
    return CappedMeasureAgreement(
        code=code,
        title=title,
        freshness_hours=0,
        ceiling=0.0,
        grace_days=0,
        duration_minutes=0,
        rate=0.0,
        discount=0.0,
        country="",
        timezone="",
        limit=0,
        status=CappedMeasureAgreementStatus.IDLE,
    )


class CappedMeasureAgreementRule(Protocol):
    """A rule a capped measure agreement must pass. Check returns its problems, or none."""

    def check(self, item: CappedMeasureAgreement) -> list[str]: ...


@dataclass
class CappedMeasureAgreementCountryLengthRule:
    max_length: int

    def check(self, item: CappedMeasureAgreement) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMeasureAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedMeasureAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class CappedMeasureAgreementTitleLengthRule:
    max_length: int

    def check(self, item: CappedMeasureAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMeasureAgreementValidator:
    """Runs every rule of a capped measure agreement."""

    rules: list[CappedMeasureAgreementRule]

    def validate(self, item: CappedMeasureAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMeasureAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMeasureAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_measure_agreement_validator() -> CappedMeasureAgreementValidator:
    return CappedMeasureAgreementValidator(
        rules=[CappedMeasureAgreementCountryLengthRule(max_length=16), CappedMeasureAgreementAllowedCodeRule(allowed=[]), CappedMeasureAgreementTitleLengthRule(max_length=120)],
    )


class CappedMeasureAgreementStore(Protocol):
    """Keeps capped measure agreements by code."""

    def find(self, code: str) -> CappedMeasureAgreement | None: ...

    def save(self, item: CappedMeasureAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMeasureAgreement]: ...


@dataclass
class MemoryCappedMeasureAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMeasureAgreement]
    order: list[str]

    def find(self, code: str) -> CappedMeasureAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMeasureAgreement) -> None:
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

    def list(self) -> list[CappedMeasureAgreement]:
        out: list[CappedMeasureAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_measure_agreement_store() -> CappedMeasureAgreementStore:
    return MemoryCappedMeasureAgreementStore(items={}, order=[])


@dataclass
class CachedCappedMeasureAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMeasureAgreementStore
    entries: dict[str, CappedMeasureAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMeasureAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMeasureAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMeasureAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMeasureAgreement]:
        return self.inner.list()


def new_cached_capped_measure_agreement_store(
    inner: MemoryCappedMeasureAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedMeasureAgreementStore:
    return CachedCappedMeasureAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMeasureAgreementQuery:
    """Selects capped measure agreements. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMeasureAgreement) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMeasureAgreement]) -> list[CappedMeasureAgreement]:
        matched: list[CappedMeasureAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_measure_agreements(
    store: CappedMeasureAgreementStore,
    query: CappedMeasureAgreementQuery,
) -> list[CappedMeasureAgreement]:
    return query.apply(store.list())


class CappedMeasureAgreementStep(Protocol):
    """One step of the capped measure agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMeasureAgreement, value: float) -> float: ...


@dataclass
class FlaggedCappedMeasureAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedMeasureAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedMeasureAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedMeasureAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryCappedMeasureAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CappedMeasureAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedMeasureAgreementEngine:
    """Runs the capped measure agreement steps in order and keeps a trace of each."""

    steps: list[CappedMeasureAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedMeasureAgreement) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CappedMeasureAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_measure_agreement_engine(flags: Registry) -> CappedMeasureAgreementEngine:
    return CappedMeasureAgreementEngine(
        steps=[FlaggedCappedMeasureAgreementAdjuster(flags=flags, flag="capped-measure-agreement-strict", percent=6.2), TieredCappedMeasureAgreementAdjuster(bounds=[2264.0, 4334.0], rates=[1.12, 1.16]), CountryCappedMeasureAgreementAdjuster(factors={"retail": 1.14, "north": 0.99, "east": 0.78})],
        trace=[],
        floor=2.6,
        ceiling=74609.1,
    )


@dataclass
class CappedMeasureAgreementView:
    """How screens and exports show a capped measure agreement."""

    code: str
    title: str
    freshness_hours: str
    ceiling: str
    grace_days_text: str
    duration_minutes_text: str
    rate: str
    discount: str
    country: str
    timezone: str
    limit: str
    status_label: str


def to_capped_measure_agreement_view(item: CappedMeasureAgreement) -> CappedMeasureAgreementView:
    return CappedMeasureAgreementView(
        code=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        ceiling=format(item.ceiling, ".2f"),
        grace_days_text=str(item.grace_days),
        duration_minutes_text=str(item.duration_minutes),
        rate=format(item.rate, ".2f"),
        discount=format(item.discount, ".2f"),
        country=item.country,
        timezone=item.timezone,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_capped_measure_agreement_views(items: list[CappedMeasureAgreement]) -> list[CappedMeasureAgreementView]:
    views: list[CappedMeasureAgreementView] = []
    for item in items:
        views.append(to_capped_measure_agreement_view(item))
    return views


def sum_capped_measure_agreement_view(view: CappedMeasureAgreementView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_ceiling = float(view.ceiling)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_freshness_hours) + parsed_ceiling + float(parsed_grace_days)


@dataclass
class CappedMeasureAgreementService:
    """Moves capped measure agreements through their life cycle and keeps a journal of what it did."""

    store: CappedMeasureAgreementStore
    validator: CappedMeasureAgreementValidator
    clock: Clock
    journal: list[str]
    engine: CappedMeasureAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped measure agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedMeasureAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped measure agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedMeasureAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped measure agreement {code} not found")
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


def new_capped_measure_agreement_service(
    store: CappedMeasureAgreementStore,
    clock: Clock,
    flags: Registry,
) -> CappedMeasureAgreementService:
    return CappedMeasureAgreementService(
        store=store,
        validator=default_capped_measure_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_measure_agreement_engine(flags),
    )


def probe_capped_measure_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-measure-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_measure_agreement(score: float) -> str:
    """Names the band a capped measure agreement score falls in."""
    if score < 29.0:
        return "high"
    if score < 43.9:
        return "medium"
    return "watch"


def merge_capped_measure_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
