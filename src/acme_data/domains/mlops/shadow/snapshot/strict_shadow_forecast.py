"""Strict shadow forecasts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictShadowForecastStatus(StrEnum):
    """Where a strict shadow forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictShadowForecast:
    """A strict shadow forecast as the shadow team keeps it."""

    code: str
    label: str
    job_id: str
    weight: float
    checksum: str
    currency: str
    ends_at: int
    window_days: int
    null_ratio: float
    archived: bool
    status: StrictShadowForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictShadowForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictShadowForecastStatus) -> bool:
        match self.status:
            case StrictShadowForecastStatus.CREATED:
                return next_ == StrictShadowForecastStatus.RETIRED
            case StrictShadowForecastStatus.VALIDATED:
                match next_:
                    case StrictShadowForecastStatus.PUBLISHED:
                        return True
                return False
            case StrictShadowForecastStatus.PUBLISHED:
                return next_ == StrictShadowForecastStatus.RETIRED
        return False

    def move_to(self, next_: StrictShadowForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict shadow forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'strict shadow forecast'} {self.code}"

    def effective_load(self) -> float:
        return round(self.weight + float(self.window_days), 2)

    def copy(self) -> StrictShadowForecast:
        return StrictShadowForecast(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            weight=self.weight,
            checksum=self.checksum,
            currency=self.currency,
            ends_at=self.ends_at,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_shadow_forecast(code: str, label: str) -> StrictShadowForecast:
    """Starts a strict shadow forecast in status created."""
    return StrictShadowForecast(
        code=code,
        label=label,
        job_id="",
        weight=0.0,
        checksum="",
        currency="",
        ends_at=0,
        window_days=0,
        null_ratio=0.0,
        archived=False,
        status=StrictShadowForecastStatus.CREATED,
    )


class StrictShadowForecastRule(Protocol):
    """A rule a strict shadow forecast must pass. Check returns its problems, or none."""

    def check(self, item: StrictShadowForecast) -> list[str]: ...


@dataclass
class StrictShadowForecastEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictShadowForecast) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class StrictShadowForecastAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: StrictShadowForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is blocked"]
        return []


@dataclass
class StrictShadowForecastCodePrefixRule:
    prefix: str

    def check(self, item: StrictShadowForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictShadowForecastLabelLengthRule:
    max_length: int

    def check(self, item: StrictShadowForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictShadowForecastValidator:
    """Runs every rule of a strict shadow forecast."""

    rules: list[StrictShadowForecastRule]

    def validate(self, item: StrictShadowForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictShadowForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictShadowForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_shadow_forecast_validator() -> StrictShadowForecastValidator:
    return StrictShadowForecastValidator(
        rules=[StrictShadowForecastEndsAtRangeRule(min=32, max=255), StrictShadowForecastAllowedJobIdRule(allowed=["capped", "pending", "fallback"]), StrictShadowForecastCodePrefixRule(prefix="X"), StrictShadowForecastLabelLengthRule(max_length=255)],
    )


class StrictShadowForecastStore(Protocol):
    """Keeps strict shadow forecasts by code."""

    def find(self, code: str) -> StrictShadowForecast | None: ...

    def save(self, item: StrictShadowForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictShadowForecast]: ...


@dataclass
class MemoryStrictShadowForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictShadowForecast]
    order: list[str]

    def find(self, code: str) -> StrictShadowForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictShadowForecast) -> None:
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

    def list(self) -> list[StrictShadowForecast]:
        out: list[StrictShadowForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_shadow_forecast_store() -> StrictShadowForecastStore:
    return MemoryStrictShadowForecastStore(items={}, order=[])


@dataclass
class CachedStrictShadowForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictShadowForecastStore
    entries: dict[str, StrictShadowForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictShadowForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictShadowForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictShadowForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictShadowForecast]:
        return self.inner.list()


def new_cached_strict_shadow_forecast_store(
    inner: MemoryStrictShadowForecastStore,
    ttl: int,
    clock: Clock,
) -> StrictShadowForecastStore:
    return CachedStrictShadowForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictShadowForecastQuery:
    """Selects strict shadow forecasts. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictShadowForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictShadowForecast]) -> list[StrictShadowForecast]:
        matched: list[StrictShadowForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_shadow_forecasts(
    store: StrictShadowForecastStore,
    query: StrictShadowForecastQuery,
) -> list[StrictShadowForecast]:
    return query.apply(store.list())


@dataclass
class StrictShadowForecastReport:
    """Totals of strict shadow forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_strict_shadow_forecast_report(
    title: str,
    items: list[StrictShadowForecast],
    clock: Clock,
) -> StrictShadowForecastReport:
    groups: dict[str, list[StrictShadowForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictShadowForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return StrictShadowForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictShadowForecastManager:
    """Moves strict shadow forecasts through their life cycle and keeps a journal of what it did."""

    store: StrictShadowForecastStore
    validator: StrictShadowForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict shadow forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictShadowForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict shadow forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictShadowForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_shadow_forecast_manager(
    store: StrictShadowForecastStore,
    clock: Clock,
) -> StrictShadowForecastManager:
    return StrictShadowForecastManager(
        store=store,
        validator=default_strict_shadow_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_strict_shadow_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_shadow_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
