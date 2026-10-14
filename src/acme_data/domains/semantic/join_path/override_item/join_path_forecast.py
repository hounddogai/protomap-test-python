"""Join path forecasts: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class JoinPathForecastStatus(StrEnum):
    """Where a join path forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class JoinPathForecast:
    """A join path forecast. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    external_ref: str
    discount: float
    drift: float
    unit: str
    version: int
    segment: str
    weight: float
    status: JoinPathForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: JoinPathForecastStatus) -> bool:
        match self.status:
            case JoinPathForecastStatus.OPEN:
                return next_ == JoinPathForecastStatus.ARCHIVED
            case JoinPathForecastStatus.IN_REVIEW:
                match next_:
                    case JoinPathForecastStatus.RESOLVED:
                        return True
                return False
            case JoinPathForecastStatus.RESOLVED:
                match next_:
                    case JoinPathForecastStatus.REOPENED:
                        return True
                return False
            case JoinPathForecastStatus.REOPENED:
                return next_ == JoinPathForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: JoinPathForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.version) - self.discount, 2)

    def copy(self) -> JoinPathForecast:
        return JoinPathForecast(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            discount=self.discount,
            drift=self.drift,
            unit=self.unit,
            version=self.version,
            segment=self.segment,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_forecast(code: str, title: str) -> JoinPathForecast:
    """Starts a join path forecast in status open."""
    return JoinPathForecast(
        code=code,
        title=title,
        reviewer="",
        external_ref="",
        discount=0.0,
        drift=0.0,
        unit="",
        version=0,
        segment="",
        weight=0.0,
        status=JoinPathForecastStatus.OPEN,
    )


class JoinPathForecastRule(Protocol):
    """A rule a join path forecast must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathForecast) -> list[str]: ...


@dataclass
class JoinPathForecastVersionRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathForecast) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class JoinPathForecastRequiredCodeRule:
    message: str

    def check(self, item: JoinPathForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathForecastRequiredExternalRefRule:
    message: str

    def check(self, item: JoinPathForecast) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathForecastReviewerLengthRule:
    max_length: int

    def check(self, item: JoinPathForecast) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathForecastAllowedCodeRule:
    allowed: list[str]

    def check(self, item: JoinPathForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class JoinPathForecastDriftRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathForecast) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class JoinPathForecastValidator:
    """Runs every rule of a join path forecast."""

    rules: list[JoinPathForecastRule]

    def validate(self, item: JoinPathForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_forecast_validator() -> JoinPathForecastValidator:
    return JoinPathForecastValidator(
        rules=[JoinPathForecastVersionRangeRule(min=80, max=86400), JoinPathForecastRequiredCodeRule(message="join path forecast needs an entry"), JoinPathForecastRequiredExternalRefRule(message="join path forecast needs a value"), JoinPathForecastReviewerLengthRule(max_length=80), JoinPathForecastAllowedCodeRule(allowed=["strict", "global", "tiered"]), JoinPathForecastDriftRangeRule(min=5.7, max=2598.0)],
    )


class JoinPathForecastStore(Protocol):
    """Keeps join path forecasts by code."""

    def find(self, code: str) -> JoinPathForecast | None: ...

    def save(self, item: JoinPathForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathForecast]: ...


@dataclass
class MemoryJoinPathForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathForecast]
    order: list[str]

    def find(self, code: str) -> JoinPathForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathForecast) -> None:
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

    def list(self) -> list[JoinPathForecast]:
        out: list[JoinPathForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_forecast_store() -> JoinPathForecastStore:
    return MemoryJoinPathForecastStore(items={}, order=[])


@dataclass
class CachedJoinPathForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathForecastStore
    entries: dict[str, JoinPathForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathForecast]:
        return self.inner.list()


def new_cached_join_path_forecast_store(
    inner: MemoryJoinPathForecastStore,
    ttl: int,
    clock: Clock,
) -> JoinPathForecastStore:
    return CachedJoinPathForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathForecastQuery:
    """Selects join path forecasts. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathForecast]) -> list[JoinPathForecast]:
        matched: list[JoinPathForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_forecasts(store: JoinPathForecastStore, query: JoinPathForecastQuery) -> list[JoinPathForecast]:
    return query.apply(store.list())


@dataclass
class JoinPathForecastService:
    """Moves join path forecasts through their life cycle and keeps a journal of what it did."""

    store: JoinPathForecastStore
    validator: JoinPathForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathForecastStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathForecastStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_join_path_forecast_service(store: JoinPathForecastStore, clock: Clock) -> JoinPathForecastService:
    return JoinPathForecastService(
        store=store,
        validator=default_join_path_forecast_validator(),
        clock=clock,
        journal=[],
    )


def normalize_join_path_forecast_code(code: str) -> str:
    """Puts a join path forecast code in its canonical JPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPF-"):
        return clean
    return f"JPF-{clean.replace(' ', '-')}"


def join_path_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def join_path_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_join_path_forecast(score: float) -> str:
    """Names the band a join path forecast score falls in."""
    if score < 3.2:
        return "critical"
    if score < 80.9:
        return "medium"
    if score < 99.6:
        return "ok"
    return "elevated"
