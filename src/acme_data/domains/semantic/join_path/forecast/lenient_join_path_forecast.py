"""Lenient join path forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientJoinPathForecastStatus(StrEnum):
    """Where a lenient join path forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientJoinPathForecast:
    """A lenient join path forecast as the join path team keeps it."""

    code: str
    title: str
    archived: bool
    external_ref: str
    ceiling: float
    status: LenientJoinPathForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientJoinPathForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientJoinPathForecastStatus) -> bool:
        match self.status:
            case LenientJoinPathForecastStatus.REQUESTED:
                match next_:
                    case LenientJoinPathForecastStatus.EXPIRED:
                        return True
                return False
            case LenientJoinPathForecastStatus.GRANTED:
                match next_:
                    case LenientJoinPathForecastStatus.REVOKED:
                        return True
                return False
            case LenientJoinPathForecastStatus.REVOKED:
                match next_:
                    case LenientJoinPathForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientJoinPathForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient join path forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> LenientJoinPathForecast:
        return LenientJoinPathForecast(
            code=self.code,
            title=self.title,
            archived=self.archived,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_join_path_forecast(code: str, title: str) -> LenientJoinPathForecast:
    """Starts a lenient join path forecast in status requested."""
    return LenientJoinPathForecast(
        code=code,
        title=title,
        archived=False,
        external_ref="",
        ceiling=0.0,
        status=LenientJoinPathForecastStatus.REQUESTED,
    )


class LenientJoinPathForecastRule(Protocol):
    """A rule a lenient join path forecast must pass. Check returns its problems, or none."""

    def check(self, item: LenientJoinPathForecast) -> list[str]: ...


@dataclass
class LenientJoinPathForecastExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientJoinPathForecast) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientJoinPathForecastRequiredCodeRule:
    message: str

    def check(self, item: LenientJoinPathForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientJoinPathForecastCodePrefixRule:
    prefix: str

    def check(self, item: LenientJoinPathForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientJoinPathForecastTitleLengthRule:
    max_length: int

    def check(self, item: LenientJoinPathForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientJoinPathForecastCodeLengthRule:
    max_length: int

    def check(self, item: LenientJoinPathForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientJoinPathForecastRequiredTitleRule:
    message: str

    def check(self, item: LenientJoinPathForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientJoinPathForecastValidator:
    """Runs every rule of a lenient join path forecast."""

    rules: list[LenientJoinPathForecastRule]

    def validate(self, item: LenientJoinPathForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientJoinPathForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientJoinPathForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_join_path_forecast_validator() -> LenientJoinPathForecastValidator:
    return LenientJoinPathForecastValidator(
        rules=[LenientJoinPathForecastExternalRefLengthRule(max_length=86400), LenientJoinPathForecastRequiredCodeRule(message="lenient join path forecast needs a value"), LenientJoinPathForecastCodePrefixRule(prefix="ACM"), LenientJoinPathForecastTitleLengthRule(max_length=3600), LenientJoinPathForecastCodeLengthRule(max_length=86400), LenientJoinPathForecastRequiredTitleRule(message="lenient join path forecast needs a value")],
    )


class LenientJoinPathForecastStore(Protocol):
    """Keeps lenient join path forecasts by code."""

    def find(self, code: str) -> LenientJoinPathForecast | None: ...

    def save(self, item: LenientJoinPathForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientJoinPathForecast]: ...


@dataclass
class MemoryLenientJoinPathForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientJoinPathForecast]
    order: list[str]

    def find(self, code: str) -> LenientJoinPathForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientJoinPathForecast) -> None:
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

    def list(self) -> list[LenientJoinPathForecast]:
        out: list[LenientJoinPathForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_join_path_forecast_store() -> LenientJoinPathForecastStore:
    return MemoryLenientJoinPathForecastStore(items={}, order=[])


@dataclass
class CachedLenientJoinPathForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientJoinPathForecastStore
    entries: dict[str, LenientJoinPathForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientJoinPathForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientJoinPathForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientJoinPathForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientJoinPathForecast]:
        return self.inner.list()


def new_cached_lenient_join_path_forecast_store(
    inner: MemoryLenientJoinPathForecastStore,
    ttl: int,
    clock: Clock,
) -> LenientJoinPathForecastStore:
    return CachedLenientJoinPathForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientJoinPathForecastQuery:
    """Selects lenient join path forecasts. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientJoinPathForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientJoinPathForecast]) -> list[LenientJoinPathForecast]:
        matched: list[LenientJoinPathForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_join_path_forecasts(
    store: LenientJoinPathForecastStore,
    query: LenientJoinPathForecastQuery,
) -> list[LenientJoinPathForecast]:
    return query.apply(store.list())


class LenientJoinPathForecastAdjuster(Protocol):
    """One step of the lenient join path forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float: ...


@dataclass
class FlaggedLenientJoinPathForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientJoinPathForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientJoinPathForecastCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TitleLenientJoinPathForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientJoinPathForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientJoinPathForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientJoinPathForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientJoinPathForecastEngine:
    """Runs the lenient join path forecast steps in order and keeps a trace of each."""

    steps: list[LenientJoinPathForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientJoinPathForecast) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LenientJoinPathForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_join_path_forecast_engine(flags: Registry) -> LenientJoinPathForecastEngine:
    return LenientJoinPathForecastEngine(
        steps=[FlaggedLenientJoinPathForecastAdjuster(flags=flags, flag="lenient-join-path-forecast-default", percent=4.7), PercentLenientJoinPathForecastAdjuster(percent=20.0), LenientJoinPathForecastCeilingOffsetAdjuster(weight=1.8), TitleLenientJoinPathForecastAdjuster(factors={"retail": 0.75, "online": 0.71}), TieredLenientJoinPathForecastAdjuster(bounds=[7634.0, 9228.0, 9875.0], rates=[1.09, 1.03, 0.98]), MinimumLenientJoinPathForecastAdjuster(minimum=21.1)],
        trace=[],
        floor=4.9,
        ceiling=38592.9,
    )


@dataclass
class LenientJoinPathForecastView:
    """How screens and exports show a lenient join path forecast."""

    code: str
    title_text: str
    archived: str
    external_ref: str
    ceiling: str
    status_label: str


def to_lenient_join_path_forecast_view(item: LenientJoinPathForecast) -> LenientJoinPathForecastView:
    return LenientJoinPathForecastView(
        code=item.code,
        title_text=item.title,
        archived=f"{item.archived}",
        external_ref=item.external_ref,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_join_path_forecast_views(items: list[LenientJoinPathForecast]) -> list[LenientJoinPathForecastView]:
    views: list[LenientJoinPathForecastView] = []
    for item in items:
        views.append(to_lenient_join_path_forecast_view(item))
    return views


def sum_lenient_join_path_forecast_view(view: LenientJoinPathForecastView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class LenientJoinPathForecastManager:
    """Moves lenient join path forecasts through their life cycle and keeps a journal of what it did."""

    store: LenientJoinPathForecastStore
    validator: LenientJoinPathForecastValidator
    clock: Clock
    journal: list[str]
    engine: LenientJoinPathForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient join path forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientJoinPathForecastStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient join path forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientJoinPathForecastStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient join path forecast {code} not found")
        result = self.engine.price(item)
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


def new_lenient_join_path_forecast_manager(
    store: LenientJoinPathForecastStore,
    clock: Clock,
    flags: Registry,
) -> LenientJoinPathForecastManager:
    return LenientJoinPathForecastManager(
        store=store,
        validator=default_lenient_join_path_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_join_path_forecast_engine(flags),
    )


def merge_lenient_join_path_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_join_path_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
