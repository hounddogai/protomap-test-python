"""Tag policy forecasts: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.profile.scheduled_tag_policy_notice import (
    ScheduledTagPolicyNotice,
    scheduled_tag_policy_notice_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TagPolicyForecastStatus(StrEnum):
    """Where a tag policy forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicyForecast:
    """One tag policy forecast, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    priority: int
    column: str
    null_ratio: float
    retries: int
    active: bool
    revision: int
    summary: str
    status: TagPolicyForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyForecastStatus) -> bool:
        match self.status:
            case TagPolicyForecastStatus.PLANNED:
                match next_:
                    case TagPolicyForecastStatus.CANCELLED:
                        return True
                return False
            case TagPolicyForecastStatus.SCHEDULED:
                match next_:
                    case TagPolicyForecastStatus.CANCELLED:
                        return True
                return False
            case TagPolicyForecastStatus.IN_PROGRESS:
                match next_:
                    case TagPolicyForecastStatus.CANCELLED:
                        return True
                return False
            case TagPolicyForecastStatus.COMPLETED:
                return next_ == TagPolicyForecastStatus.CANCELLED
        return False

    def move_to(self, next_: TagPolicyForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(self.null_ratio * float(self.revision), 2)

    def copy(self) -> TagPolicyForecast:
        return TagPolicyForecast(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            priority=self.priority,
            column=self.column,
            null_ratio=self.null_ratio,
            retries=self.retries,
            active=self.active,
            revision=self.revision,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_forecast(code: str, title: str) -> TagPolicyForecast:
    """Starts a tag policy forecast in status planned."""
    return TagPolicyForecast(
        code=code,
        title=title,
        model_id="",
        priority=0,
        column="",
        null_ratio=0.0,
        retries=0,
        active=False,
        revision=0,
        summary="",
        status=TagPolicyForecastStatus.PLANNED,
    )


class TagPolicyForecastRule(Protocol):
    """A rule a tag policy forecast must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyForecast) -> list[str]: ...


@dataclass
class TagPolicyForecastRevisionRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyForecast) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyForecastRequiredTitleRule:
    message: str

    def check(self, item: TagPolicyForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyForecastTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyForecast) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyForecastRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyForecastRequiredColumnRule:
    message: str

    def check(self, item: TagPolicyForecast) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyForecastValidator:
    """Runs every rule of a tag policy forecast."""

    rules: list[TagPolicyForecastRule]

    def validate(self, item: TagPolicyForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_forecast_validator() -> TagPolicyForecastValidator:
    return TagPolicyForecastValidator(
        rules=[TagPolicyForecastRevisionRangeRule(min=32, max=86400), TagPolicyForecastRequiredTitleRule(message="tag policy forecast needs this field"), TagPolicyForecastTitleLengthRule(max_length=16), TagPolicyForecastRetriesRangeRule(min=120, max=120), TagPolicyForecastRequiredCodeRule(message="tag policy forecast needs this field"), TagPolicyForecastRequiredColumnRule(message="tag policy forecast needs an entry")],
    )


class TagPolicyForecastStore(Protocol):
    """Keeps tag policy forecasts by code."""

    def find(self, code: str) -> TagPolicyForecast | None: ...

    def save(self, item: TagPolicyForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyForecast]: ...


@dataclass
class MemoryTagPolicyForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyForecast]
    order: list[str]

    def find(self, code: str) -> TagPolicyForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyForecast) -> None:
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

    def list(self) -> list[TagPolicyForecast]:
        out: list[TagPolicyForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_forecast_store() -> TagPolicyForecastStore:
    return MemoryTagPolicyForecastStore(items={}, order=[])


@dataclass
class CachedTagPolicyForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyForecastStore
    entries: dict[str, TagPolicyForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyForecast]:
        return self.inner.list()


def new_cached_tag_policy_forecast_store(
    inner: MemoryTagPolicyForecastStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyForecastStore:
    return CachedTagPolicyForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyForecastQuery:
    """Selects tag policy forecasts. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyForecast]) -> list[TagPolicyForecast]:
        matched: list[TagPolicyForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_forecasts(
    store: TagPolicyForecastStore,
    query: TagPolicyForecastQuery,
) -> list[TagPolicyForecast]:
    return query.apply(store.list())


class TagPolicyForecastAdjuster(Protocol):
    """One step of the tag policy forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyForecast, value: float) -> float: ...


@dataclass
class FlaggedTagPolicyForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTagPolicyForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTagPolicyForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTagPolicyForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TagPolicyForecastEngine:
    """Runs the tag policy forecast steps in order and keeps a trace of each."""

    steps: list[TagPolicyForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyForecast) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[TagPolicyForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_forecast_engine(flags: Registry) -> TagPolicyForecastEngine:
    return TagPolicyForecastEngine(
        steps=[FlaggedTagPolicyForecastAdjuster(flags=flags, flag="tag-policy-forecast-default", percent=3.9), TieredTagPolicyForecastAdjuster(bounds=[83.0, 2657.0, 8694.0], rates=[1.08, 0.84, 1.06]), PercentTagPolicyForecastAdjuster(percent=-6.8), CapTagPolicyForecastAdjuster(cap=22170.0)],
        trace=[],
        floor=2.1,
        ceiling=97709.9,
    )


@dataclass
class TagPolicyForecastView:
    """How screens and exports show a tag policy forecast."""

    code: str
    title_text: str
    model_id_text: str
    priority_text: str
    column_text: str
    null_ratio: str
    retries: str
    active: str
    revision: str
    summary: str
    status_label: str


def to_tag_policy_forecast_view(item: TagPolicyForecast) -> TagPolicyForecastView:
    return TagPolicyForecastView(
        code=item.code,
        title_text=item.title,
        model_id_text=item.model_id,
        priority_text=str(item.priority),
        column_text=item.column,
        null_ratio=format(item.null_ratio, ".2f"),
        retries=str(item.retries),
        active=f"{item.active}",
        revision=str(item.revision),
        summary=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_forecast_views(items: list[TagPolicyForecast]) -> list[TagPolicyForecastView]:
    views: list[TagPolicyForecastView] = []
    for item in items:
        views.append(to_tag_policy_forecast_view(item))
    return views


def sum_tag_policy_forecast_view(view: TagPolicyForecastView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_retries = int(view.retries)
    return float(parsed_priority) + parsed_null_ratio + float(parsed_retries)


@dataclass
class TagPolicyForecastManager:
    """Moves tag policy forecasts through their life cycle and keeps a journal of what it did."""

    store: TagPolicyForecastStore
    validator: TagPolicyForecastValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_tag_policy_forecast_manager(
    store: TagPolicyForecastStore,
    clock: Clock,
    flags: Registry,
) -> TagPolicyForecastManager:
    return TagPolicyForecastManager(
        store=store,
        validator=default_tag_policy_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_forecast_engine(flags),
    )


def tag_policy_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_tag_policy_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tag_policy_forecast_code(code: str) -> str:
    """Puts a tag policy forecast code in its canonical TPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPF-"):
        return clean
    return f"TPF-{clean.replace(' ', '-')}"


def summarize_scheduled_tag_policy_notices_for_forecast(items: list[ScheduledTagPolicyNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_tag_policy_forecasts_from_notice(items: list[ScheduledTagPolicyNotice]) -> list[TagPolicyForecast]:
    out: list[TagPolicyForecast] = []
    for item in items:
        derived = new_tag_policy_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_tag_policy_forecast(item: TagPolicyForecast) -> float:
    return scheduled_tag_policy_notice_weight(7, True)
