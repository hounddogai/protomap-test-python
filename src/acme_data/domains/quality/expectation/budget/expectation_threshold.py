"""Expectation thresholds: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.item.adaptive_profile_rollup import AdaptiveProfileRollup
from acme_data.domains.quality.profile.item.profile_exception import classify_profile_exception
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationThresholdStatus(StrEnum):
    """Where a expectation threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExpectationThreshold:
    """A expectation threshold as the expectation team keeps it."""

    code: str
    name: str
    locale: str
    sample_rate: float
    retries: int
    country: str
    schema_version: int
    status: ExpectationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExpectationThresholdStatus) -> bool:
        match self.status:
            case ExpectationThresholdStatus.PLANNED:
                return next_ == ExpectationThresholdStatus.SCHEDULED or next_ == ExpectationThresholdStatus.IN_PROGRESS
            case ExpectationThresholdStatus.SCHEDULED:
                return next_ == ExpectationThresholdStatus.COMPLETED
            case ExpectationThresholdStatus.IN_PROGRESS:
                match next_:
                    case ExpectationThresholdStatus.COMPLETED:
                        return True
                return False
            case ExpectationThresholdStatus.COMPLETED:
                return next_ == ExpectationThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: ExpectationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.retries) - float(self.schema_version), 2)

    def copy(self) -> ExpectationThreshold:
        return ExpectationThreshold(
            code=self.code,
            name=self.name,
            locale=self.locale,
            sample_rate=self.sample_rate,
            retries=self.retries,
            country=self.country,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_expectation_threshold(code: str, name: str) -> ExpectationThreshold:
    """Starts a expectation threshold in status planned."""
    return ExpectationThreshold(
        code=code,
        name=name,
        locale="",
        sample_rate=0.0,
        retries=0,
        country="",
        schema_version=0,
        status=ExpectationThresholdStatus.PLANNED,
    )


class ExpectationThresholdRule(Protocol):
    """A rule a expectation threshold must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationThreshold) -> list[str]: ...


@dataclass
class ExpectationThresholdCountryLengthRule:
    max_length: int

    def check(self, item: ExpectationThreshold) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationThresholdRequiredCountryRule:
    message: str

    def check(self, item: ExpectationThreshold) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationThresholdAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: ExpectationThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is inconsistent"]
        return []


@dataclass
class ExpectationThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationThresholdValidator:
    """Runs every rule of a expectation threshold."""

    rules: list[ExpectationThresholdRule]

    def validate(self, item: ExpectationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_threshold_validator() -> ExpectationThresholdValidator:
    return ExpectationThresholdValidator(
        rules=[ExpectationThresholdCountryLengthRule(max_length=255), ExpectationThresholdRequiredCountryRule(message="expectation threshold needs a value"), ExpectationThresholdAllowedLocaleRule(allowed=["default", "rolling"]), ExpectationThresholdCodeLengthRule(max_length=64)],
    )


class ExpectationThresholdStore(Protocol):
    """Keeps expectation thresholds by code."""

    def find(self, code: str) -> ExpectationThreshold | None: ...

    def save(self, item: ExpectationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationThreshold]: ...


@dataclass
class MemoryExpectationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationThreshold]
    order: list[str]

    def find(self, code: str) -> ExpectationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationThreshold) -> None:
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

    def list(self) -> list[ExpectationThreshold]:
        out: list[ExpectationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_threshold_store() -> ExpectationThresholdStore:
    return MemoryExpectationThresholdStore(items={}, order=[])


@dataclass
class CachedExpectationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationThresholdStore
    entries: dict[str, ExpectationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationThreshold]:
        return self.inner.list()


def new_cached_expectation_threshold_store(
    inner: MemoryExpectationThresholdStore,
    ttl: int,
    clock: Clock,
) -> ExpectationThresholdStore:
    return CachedExpectationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationThresholdQuery:
    """Selects expectation thresholds. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationThreshold]) -> list[ExpectationThreshold]:
        matched: list[ExpectationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_thresholds(
    store: ExpectationThresholdStore,
    query: ExpectationThresholdQuery,
) -> list[ExpectationThreshold]:
    return query.apply(store.list())


class ExpectationThresholdStep(Protocol):
    """One step of the expectation threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationThreshold, value: float) -> float: ...


@dataclass
class PercentExpectationThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExpectationThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationThresholdRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ExpectationThreshold, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredExpectationThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleExpectationThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ExpectationThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapExpectationThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationThresholdEngine:
    """Runs the expectation threshold steps in order and keeps a trace of each."""

    steps: list[ExpectationThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExpectationThreshold) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_expectation_threshold_engine(flags: Registry) -> ExpectationThresholdEngine:
    return ExpectationThresholdEngine(
        steps=[PercentExpectationThresholdAdjuster(percent=-20.3), FlaggedExpectationThresholdAdjuster(flags=flags, flag="expectation-threshold-primary", percent=-9.8), ExpectationThresholdRetriesOffsetAdjuster(weight=0.25), TieredExpectationThresholdAdjuster(bounds=[985.0, 6016.0, 9218.0], rates=[0.85, 1.13, 1.06]), LocaleExpectationThresholdAdjuster(factors={"west": 0.97}), CapExpectationThresholdAdjuster(cap=27364.0)],
        trace=[],
        floor=1.0,
        ceiling=24697.7,
    )


@dataclass
class ExpectationThresholdReport:
    """Totals of expectation thresholds by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_expectation_threshold_report(
    title: str,
    items: list[ExpectationThreshold],
    clock: Clock,
) -> ExpectationThresholdReport:
    groups: dict[str, list[ExpectationThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ExpectationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_expectation_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def expectation_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_adaptive_profile_rollups_for_threshold(items: list[AdaptiveProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_expectation_thresholds_from_rollup(items: list[AdaptiveProfileRollup]) -> list[ExpectationThreshold]:
    out: list[ExpectationThreshold] = []
    for item in items:
        derived = new_expectation_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_expectation_threshold(item: ExpectationThreshold) -> str:
    return classify_profile_exception(item.net_value())
