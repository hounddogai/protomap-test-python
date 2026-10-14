"""Rolling masking rule forecasts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollingMaskingRuleForecastStatus(StrEnum):
    """Where a rolling masking rule forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingMaskingRuleForecast:
    """A rolling masking rule forecast as the masking rule team keeps it."""

    code: str
    title: str
    segment: str
    country: str
    attributes: dict[str, str]
    priority: int
    locale: str
    owner_id: str
    label: str
    freshness_hours: int
    notes: str
    status: RollingMaskingRuleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMaskingRuleForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingMaskingRuleForecastStatus) -> bool:
        match self.status:
            case RollingMaskingRuleForecastStatus.IDLE:
                return next_ == RollingMaskingRuleForecastStatus.DRAINING or next_ == RollingMaskingRuleForecastStatus.STOPPED
            case RollingMaskingRuleForecastStatus.WARMING:
                match next_:
                    case RollingMaskingRuleForecastStatus.READY | RollingMaskingRuleForecastStatus.STOPPED:
                        return True
                return False
            case RollingMaskingRuleForecastStatus.READY:
                match next_:
                    case RollingMaskingRuleForecastStatus.DRAINING | RollingMaskingRuleForecastStatus.STOPPED:
                        return True
                return False
            case RollingMaskingRuleForecastStatus.DRAINING:
                match next_:
                    case RollingMaskingRuleForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMaskingRuleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling masking rule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.priority), 2)

    def copy(self) -> RollingMaskingRuleForecast:
        return RollingMaskingRuleForecast(
            code=self.code,
            title=self.title,
            segment=self.segment,
            country=self.country,
            attributes=self.attributes,
            priority=self.priority,
            locale=self.locale,
            owner_id=self.owner_id,
            label=self.label,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_masking_rule_forecast(code: str, title: str) -> RollingMaskingRuleForecast:
    """Starts a rolling masking rule forecast in status idle."""
    return RollingMaskingRuleForecast(
        code=code,
        title=title,
        segment="",
        country="",
        attributes={},
        priority=0,
        locale="",
        owner_id="",
        label="",
        freshness_hours=0,
        notes="",
        status=RollingMaskingRuleForecastStatus.IDLE,
    )


class RollingMaskingRuleForecastRule(Protocol):
    """A rule a rolling masking rule forecast must pass. Check returns its problems, or none."""

    def check(self, item: RollingMaskingRuleForecast) -> list[str]: ...


@dataclass
class RollingMaskingRuleForecastFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RollingMaskingRuleForecast) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMaskingRuleForecastRequiredCodeRule:
    message: str

    def check(self, item: RollingMaskingRuleForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMaskingRuleForecastAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: RollingMaskingRuleForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is missing"]
        return []


@dataclass
class RollingMaskingRuleForecastCodeLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleForecastRequiredTitleRule:
    message: str

    def check(self, item: RollingMaskingRuleForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMaskingRuleForecastPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingMaskingRuleForecast) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class RollingMaskingRuleForecastValidator:
    """Runs every rule of a rolling masking rule forecast."""

    rules: list[RollingMaskingRuleForecastRule]

    def validate(self, item: RollingMaskingRuleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMaskingRuleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMaskingRuleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_masking_rule_forecast_validator() -> RollingMaskingRuleForecastValidator:
    return RollingMaskingRuleForecastValidator(
        rules=[RollingMaskingRuleForecastFreshnessHoursRangeRule(min=80, max=3600), RollingMaskingRuleForecastRequiredCodeRule(message="rolling masking rule forecast needs this field"), RollingMaskingRuleForecastAllowedOwnerIdRule(allowed=["global", "global", "adaptive"]), RollingMaskingRuleForecastCodeLengthRule(max_length=64), RollingMaskingRuleForecastRequiredTitleRule(message="rolling masking rule forecast needs an entry"), RollingMaskingRuleForecastPriorityRangeRule(min=255, max=3600)],
    )


class RollingMaskingRuleForecastStore(Protocol):
    """Keeps rolling masking rule forecasts by code."""

    def find(self, code: str) -> RollingMaskingRuleForecast | None: ...

    def save(self, item: RollingMaskingRuleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMaskingRuleForecast]: ...


@dataclass
class MemoryRollingMaskingRuleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMaskingRuleForecast]
    order: list[str]

    def find(self, code: str) -> RollingMaskingRuleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMaskingRuleForecast) -> None:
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

    def list(self) -> list[RollingMaskingRuleForecast]:
        out: list[RollingMaskingRuleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_masking_rule_forecast_store() -> RollingMaskingRuleForecastStore:
    return MemoryRollingMaskingRuleForecastStore(items={}, order=[])


@dataclass
class CachedRollingMaskingRuleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMaskingRuleForecastStore
    entries: dict[str, RollingMaskingRuleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMaskingRuleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMaskingRuleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMaskingRuleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMaskingRuleForecast]:
        return self.inner.list()


def new_cached_rolling_masking_rule_forecast_store(
    inner: MemoryRollingMaskingRuleForecastStore,
    ttl: int,
    clock: Clock,
) -> RollingMaskingRuleForecastStore:
    return CachedRollingMaskingRuleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMaskingRuleForecastQuery:
    """Selects rolling masking rule forecasts. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMaskingRuleForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMaskingRuleForecast]) -> list[RollingMaskingRuleForecast]:
        matched: list[RollingMaskingRuleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_masking_rule_forecasts(
    store: RollingMaskingRuleForecastStore,
    query: RollingMaskingRuleForecastQuery,
) -> list[RollingMaskingRuleForecast]:
    return query.apply(store.list())


class RollingMaskingRuleForecastAdjuster(Protocol):
    """One step of the rolling masking rule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float: ...


@dataclass
class PercentRollingMaskingRuleForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingMaskingRuleForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingMaskingRuleForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentRollingMaskingRuleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingMaskingRuleForecastFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredRollingMaskingRuleForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingMaskingRuleForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingMaskingRuleForecastEngine:
    """Runs the rolling masking rule forecast steps in order and keeps a trace of each."""

    steps: list[RollingMaskingRuleForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingMaskingRuleForecast) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingMaskingRuleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_masking_rule_forecast_engine(flags: Registry) -> RollingMaskingRuleForecastEngine:
    return RollingMaskingRuleForecastEngine(
        steps=[PercentRollingMaskingRuleForecastAdjuster(percent=-4.8), FlaggedRollingMaskingRuleForecastAdjuster(flags=flags, flag="rolling-masking-rule-forecast-global", percent=-0.6), CapRollingMaskingRuleForecastAdjuster(cap=15889.0), SegmentRollingMaskingRuleForecastAdjuster(factors={"south": 0.84}), RollingMaskingRuleForecastFreshnessHoursOffsetAdjuster(weight=0.85), TieredRollingMaskingRuleForecastAdjuster(bounds=[2460.0, 6826.0], rates=[0.97, 0.81])],
        trace=[],
        floor=1.6,
        ceiling=80801.7,
    )


@dataclass
class RollingMaskingRuleForecastView:
    """How screens and exports show a rolling masking rule forecast."""

    code_text: str
    title_text: str
    segment: str
    country: str
    priority_text: str
    locale_text: str
    owner_id: str
    label_text: str
    freshness_hours: str
    notes_text: str
    status_label: str


def to_rolling_masking_rule_forecast_view(item: RollingMaskingRuleForecast) -> RollingMaskingRuleForecastView:
    return RollingMaskingRuleForecastView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        segment=truncate(item.segment, 80),
        country=item.country,
        priority_text=str(item.priority),
        locale_text=item.locale,
        owner_id=item.owner_id,
        label_text=item.label,
        freshness_hours=str(item.freshness_hours),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_masking_rule_forecast_views(
    items: list[RollingMaskingRuleForecast],
) -> list[RollingMaskingRuleForecastView]:
    views: list[RollingMaskingRuleForecastView] = []
    for item in items:
        views.append(to_rolling_masking_rule_forecast_view(item))
    return views


def sum_rolling_masking_rule_forecast_view(view: RollingMaskingRuleForecastView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_priority) + float(parsed_freshness_hours)


def rolling_masking_rule_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_rolling_masking_rule_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_masking_rule_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
