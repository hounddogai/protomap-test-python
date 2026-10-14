"""Manual domain forecasts: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualDomainForecastStatus(StrEnum):
    """Where a manual domain forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualDomainForecast:
    """A manual domain forecast. Its code is unique within a tenant."""

    code: str
    name: str
    sample_rate: float
    row_count: int
    title: str
    active: bool
    visible: bool
    ends_at: int
    model_id: str
    notes: str
    status: ManualDomainForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDomainForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualDomainForecastStatus) -> bool:
        match self.status:
            case ManualDomainForecastStatus.NEW:
                match next_:
                    case ManualDomainForecastStatus.QUEUED | ManualDomainForecastStatus.RUNNING:
                        return True
                return False
            case ManualDomainForecastStatus.QUEUED:
                return next_ == ManualDomainForecastStatus.RUNNING or next_ == ManualDomainForecastStatus.DONE
            case ManualDomainForecastStatus.RUNNING:
                match next_:
                    case ManualDomainForecastStatus.DONE | ManualDomainForecastStatus.FAILED:
                        return True
                return False
            case ManualDomainForecastStatus.DONE:
                return next_ == ManualDomainForecastStatus.FAILED
        return False

    def move_to(self, next_: ManualDomainForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual domain forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(float(self.ends_at) * float(self.row_count), 2)

    def copy(self) -> ManualDomainForecast:
        return ManualDomainForecast(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            title=self.title,
            active=self.active,
            visible=self.visible,
            ends_at=self.ends_at,
            model_id=self.model_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_domain_forecast(code: str, name: str) -> ManualDomainForecast:
    """Starts a manual domain forecast in status new."""
    return ManualDomainForecast(
        code=code,
        name=name,
        sample_rate=0.0,
        row_count=0,
        title="",
        active=False,
        visible=False,
        ends_at=0,
        model_id="",
        notes="",
        status=ManualDomainForecastStatus.NEW,
    )


class ManualDomainForecastRule(Protocol):
    """A rule a manual domain forecast must pass. Check returns its problems, or none."""

    def check(self, item: ManualDomainForecast) -> list[str]: ...


@dataclass
class ManualDomainForecastModelIdLengthRule:
    max_length: int

    def check(self, item: ManualDomainForecast) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDomainForecastRequiredNameRule:
    message: str

    def check(self, item: ManualDomainForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDomainForecastCodePrefixRule:
    prefix: str

    def check(self, item: ManualDomainForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDomainForecastCodeLengthRule:
    max_length: int

    def check(self, item: ManualDomainForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDomainForecastValidator:
    """Runs every rule of a manual domain forecast."""

    rules: list[ManualDomainForecastRule]

    def validate(self, item: ManualDomainForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualDomainForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDomainForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_domain_forecast_validator() -> ManualDomainForecastValidator:
    return ManualDomainForecastValidator(
        rules=[ManualDomainForecastModelIdLengthRule(max_length=120), ManualDomainForecastRequiredNameRule(message="manual domain forecast needs this field"), ManualDomainForecastCodePrefixRule(prefix="ACM"), ManualDomainForecastCodeLengthRule(max_length=32)],
    )


class ManualDomainForecastStore(Protocol):
    """Keeps manual domain forecasts by code."""

    def find(self, code: str) -> ManualDomainForecast | None: ...

    def save(self, item: ManualDomainForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDomainForecast]: ...


@dataclass
class MemoryManualDomainForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDomainForecast]
    order: list[str]

    def find(self, code: str) -> ManualDomainForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDomainForecast) -> None:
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

    def list(self) -> list[ManualDomainForecast]:
        out: list[ManualDomainForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_domain_forecast_store() -> ManualDomainForecastStore:
    return MemoryManualDomainForecastStore(items={}, order=[])


@dataclass
class CachedManualDomainForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDomainForecastStore
    entries: dict[str, ManualDomainForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDomainForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDomainForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDomainForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDomainForecast]:
        return self.inner.list()


def new_cached_manual_domain_forecast_store(
    inner: MemoryManualDomainForecastStore,
    ttl: int,
    clock: Clock,
) -> ManualDomainForecastStore:
    return CachedManualDomainForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDomainForecastQuery:
    """Selects manual domain forecasts. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDomainForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDomainForecast]) -> list[ManualDomainForecast]:
        matched: list[ManualDomainForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_domain_forecasts(
    store: ManualDomainForecastStore,
    query: ManualDomainForecastQuery,
) -> list[ManualDomainForecast]:
    return query.apply(store.list())


class ManualDomainForecastStep(Protocol):
    """One step of the manual domain forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDomainForecast, value: float) -> float: ...


@dataclass
class MinimumManualDomainForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDomainForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualDomainForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDomainForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualDomainForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualDomainForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameManualDomainForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualDomainForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualDomainForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDomainForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualDomainForecastEngine:
    """Runs the manual domain forecast steps in order and keeps a trace of each."""

    steps: list[ManualDomainForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualDomainForecast) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDomainForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_domain_forecast_engine(flags: Registry) -> ManualDomainForecastEngine:
    return ManualDomainForecastEngine(
        steps=[MinimumManualDomainForecastAdjuster(minimum=10.6), CapManualDomainForecastAdjuster(cap=30681.0), FlaggedManualDomainForecastAdjuster(flags=flags, flag="manual-domain-forecast-rolling", percent=-5.2), NameManualDomainForecastAdjuster(factors={"south": 0.94}), RoundingManualDomainForecastAdjuster(step=0.5)],
        trace=[],
        floor=4.4,
        ceiling=12705.0,
    )


def probe_manual_domain_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-domain-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_domain_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def manual_domain_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_manual_domain_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
