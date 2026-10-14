"""Legacy feature view notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyFeatureViewNoticeStatus(StrEnum):
    """Where a legacy feature view notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyFeatureViewNotice:
    """One legacy feature view notice, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    maximum: float
    row_count: int
    description: str
    country: str
    grace_days: int
    status: LegacyFeatureViewNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewNoticeStatus) -> bool:
        match self.status:
            case LegacyFeatureViewNoticeStatus.DRAFT:
                return next_ == LegacyFeatureViewNoticeStatus.ACTIVE
            case LegacyFeatureViewNoticeStatus.PENDING:
                match next_:
                    case LegacyFeatureViewNoticeStatus.ACTIVE | LegacyFeatureViewNoticeStatus.SUSPENDED:
                        return True
                return False
            case LegacyFeatureViewNoticeStatus.ACTIVE:
                match next_:
                    case LegacyFeatureViewNoticeStatus.SUSPENDED:
                        return True
                return False
            case LegacyFeatureViewNoticeStatus.SUSPENDED:
                return next_ == LegacyFeatureViewNoticeStatus.CLOSED
        return False

    def move_to(self, next_: LegacyFeatureViewNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy feature view notice'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum + float(self.grace_days), 2)

    def copy(self) -> LegacyFeatureViewNotice:
        return LegacyFeatureViewNotice(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            row_count=self.row_count,
            description=self.description,
            country=self.country,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_feature_view_notice(code: str, title: str) -> LegacyFeatureViewNotice:
    """Starts a legacy feature view notice in status draft."""
    return LegacyFeatureViewNotice(
        code=code,
        title=title,
        sample_rate=0.0,
        maximum=0.0,
        row_count=0,
        description="",
        country="",
        grace_days=0,
        status=LegacyFeatureViewNoticeStatus.DRAFT,
    )


class LegacyFeatureViewNoticeRule(Protocol):
    """A rule a legacy feature view notice must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewNotice) -> list[str]: ...


@dataclass
class LegacyFeatureViewNoticeGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyFeatureViewNotice) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class LegacyFeatureViewNoticeTitleLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewNoticeMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyFeatureViewNotice) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyFeatureViewNoticeCountryLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewNotice) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewNoticeCodeLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewNoticeValidator:
    """Runs every rule of a legacy feature view notice."""

    rules: list[LegacyFeatureViewNoticeRule]

    def validate(self, item: LegacyFeatureViewNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyFeatureViewNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_notice_validator() -> LegacyFeatureViewNoticeValidator:
    return LegacyFeatureViewNoticeValidator(
        rules=[LegacyFeatureViewNoticeGraceDaysRangeRule(min=1000, max=3600), LegacyFeatureViewNoticeTitleLengthRule(max_length=16), LegacyFeatureViewNoticeMaximumRangeRule(min=0.2, max=936.7), LegacyFeatureViewNoticeCountryLengthRule(max_length=120), LegacyFeatureViewNoticeCodeLengthRule(max_length=255)],
    )


class LegacyFeatureViewNoticeStore(Protocol):
    """Keeps legacy feature view notices by code."""

    def find(self, code: str) -> LegacyFeatureViewNotice | None: ...

    def save(self, item: LegacyFeatureViewNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyFeatureViewNotice]: ...


@dataclass
class MemoryLegacyFeatureViewNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyFeatureViewNotice]
    order: list[str]

    def find(self, code: str) -> LegacyFeatureViewNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyFeatureViewNotice) -> None:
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

    def list(self) -> list[LegacyFeatureViewNotice]:
        out: list[LegacyFeatureViewNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_feature_view_notice_store() -> LegacyFeatureViewNoticeStore:
    return MemoryLegacyFeatureViewNoticeStore(items={}, order=[])


@dataclass
class CachedLegacyFeatureViewNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyFeatureViewNoticeStore
    entries: dict[str, LegacyFeatureViewNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyFeatureViewNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyFeatureViewNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyFeatureViewNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyFeatureViewNotice]:
        return self.inner.list()


def new_cached_legacy_feature_view_notice_store(
    inner: MemoryLegacyFeatureViewNoticeStore,
    ttl: int,
    clock: Clock,
) -> LegacyFeatureViewNoticeStore:
    return CachedLegacyFeatureViewNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyFeatureViewNoticeQuery:
    """Selects legacy feature view notices. Empty fields match all."""

    country: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyFeatureViewNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyFeatureViewNotice]) -> list[LegacyFeatureViewNotice]:
        matched: list[LegacyFeatureViewNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_feature_view_notices(
    store: LegacyFeatureViewNoticeStore,
    query: LegacyFeatureViewNoticeQuery,
) -> list[LegacyFeatureViewNotice]:
    return query.apply(store.list())


class LegacyFeatureViewNoticeFactor(Protocol):
    """One step of the legacy feature view notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyFeatureViewNotice, value: float) -> float: ...


@dataclass
class MinimumLegacyFeatureViewNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyFeatureViewNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryLegacyFeatureViewNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LegacyFeatureViewNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyFeatureViewNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyFeatureViewNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyFeatureViewNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyFeatureViewNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyFeatureViewNoticeEngine:
    """Runs the legacy feature view notice steps in order and keeps a trace of each."""

    steps: list[LegacyFeatureViewNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyFeatureViewNotice) -> float:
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

    def evaluate_all(self, items: list[LegacyFeatureViewNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_feature_view_notice_engine() -> LegacyFeatureViewNoticeEngine:
    return LegacyFeatureViewNoticeEngine(
        steps=[MinimumLegacyFeatureViewNoticeAdjuster(minimum=46.0), CountryLegacyFeatureViewNoticeAdjuster(factors={"east": 1.0}), TieredLegacyFeatureViewNoticeAdjuster(bounds=[478.0, 1176.0, 4678.0, 5782.0], rates=[0.98, 0.8, 1.05, 1.12]), RoundingLegacyFeatureViewNoticeAdjuster(step=0.05)],
        trace=[],
        floor=2.2,
        ceiling=87067.9,
    )


@dataclass
class LegacyFeatureViewNoticeCoordinator:
    """Moves legacy feature view notices through their life cycle and keeps a journal of what it did."""

    store: LegacyFeatureViewNoticeStore
    validator: LegacyFeatureViewNoticeValidator
    clock: Clock
    journal: list[str]
    engine: LegacyFeatureViewNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyFeatureViewNoticeStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyFeatureViewNoticeStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view notice {code} not found")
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


def new_legacy_feature_view_notice_coordinator(
    store: LegacyFeatureViewNoticeStore,
    clock: Clock,
) -> LegacyFeatureViewNoticeCoordinator:
    return LegacyFeatureViewNoticeCoordinator(
        store=store,
        validator=default_legacy_feature_view_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_feature_view_notice_engine(),
    )


def legacy_feature_view_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def legacy_feature_view_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_legacy_feature_view_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-feature-view-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_feature_view_notice(score: float) -> str:
    """Names the band a legacy feature view notice score falls in."""
    if score < 37.3:
        return "critical"
    if score < 49.5:
        return "medium"
    return "high"
