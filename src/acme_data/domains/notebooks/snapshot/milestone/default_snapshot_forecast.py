"""Default snapshot forecasts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultSnapshotForecastStatus(StrEnum):
    """Where a default snapshot forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultSnapshotForecast:
    """A default snapshot forecast as the snapshot team keeps it."""

    code: str
    title: str
    segment: str
    summary: str
    starts_at: int
    name: str
    limit: int
    tags: list[str]
    drift: float
    owner_id: str
    status: DefaultSnapshotForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSnapshotForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultSnapshotForecastStatus) -> bool:
        match self.status:
            case DefaultSnapshotForecastStatus.NEW:
                return next_ == DefaultSnapshotForecastStatus.QUEUED or next_ == DefaultSnapshotForecastStatus.DONE
            case DefaultSnapshotForecastStatus.QUEUED:
                match next_:
                    case DefaultSnapshotForecastStatus.DONE:
                        return True
                return False
            case DefaultSnapshotForecastStatus.RUNNING:
                return next_ == DefaultSnapshotForecastStatus.DONE or next_ == DefaultSnapshotForecastStatus.FAILED
            case DefaultSnapshotForecastStatus.DONE:
                match next_:
                    case DefaultSnapshotForecastStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSnapshotForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default snapshot forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'default snapshot forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.starts_at) * float(self.limit), 2)

    def copy(self) -> DefaultSnapshotForecast:
        return DefaultSnapshotForecast(
            code=self.code,
            title=self.title,
            segment=self.segment,
            summary=self.summary,
            starts_at=self.starts_at,
            name=self.name,
            limit=self.limit,
            tags=self.tags,
            drift=self.drift,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_snapshot_forecast(code: str, title: str) -> DefaultSnapshotForecast:
    """Starts a default snapshot forecast in status new."""
    return DefaultSnapshotForecast(
        code=code,
        title=title,
        segment="",
        summary="",
        starts_at=0,
        name="",
        limit=0,
        tags=[],
        drift=0.0,
        owner_id="",
        status=DefaultSnapshotForecastStatus.NEW,
    )


class DefaultSnapshotForecastRule(Protocol):
    """A rule a default snapshot forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSnapshotForecast) -> list[str]: ...


@dataclass
class DefaultSnapshotForecastSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotForecast) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotForecastTitleLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotForecastCodePrefixRule:
    prefix: str

    def check(self, item: DefaultSnapshotForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultSnapshotForecastStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSnapshotForecast) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSnapshotForecastValidator:
    """Runs every rule of a default snapshot forecast."""

    rules: list[DefaultSnapshotForecastRule]

    def validate(self, item: DefaultSnapshotForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultSnapshotForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSnapshotForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_snapshot_forecast_validator() -> DefaultSnapshotForecastValidator:
    return DefaultSnapshotForecastValidator(
        rules=[DefaultSnapshotForecastSummaryLengthRule(max_length=1000), DefaultSnapshotForecastTitleLengthRule(max_length=16), DefaultSnapshotForecastCodePrefixRule(prefix="Q"), DefaultSnapshotForecastStartsAtRangeRule(min=16, max=3600)],
    )


class DefaultSnapshotForecastStore(Protocol):
    """Keeps default snapshot forecasts by code."""

    def find(self, code: str) -> DefaultSnapshotForecast | None: ...

    def save(self, item: DefaultSnapshotForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSnapshotForecast]: ...


@dataclass
class MemoryDefaultSnapshotForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSnapshotForecast]
    order: list[str]

    def find(self, code: str) -> DefaultSnapshotForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSnapshotForecast) -> None:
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

    def list(self) -> list[DefaultSnapshotForecast]:
        out: list[DefaultSnapshotForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_snapshot_forecast_store() -> DefaultSnapshotForecastStore:
    return MemoryDefaultSnapshotForecastStore(items={}, order=[])


@dataclass
class CachedDefaultSnapshotForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSnapshotForecastStore
    entries: dict[str, DefaultSnapshotForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSnapshotForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSnapshotForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSnapshotForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSnapshotForecast]:
        return self.inner.list()


def new_cached_default_snapshot_forecast_store(
    inner: MemoryDefaultSnapshotForecastStore,
    ttl: int,
    clock: Clock,
) -> DefaultSnapshotForecastStore:
    return CachedDefaultSnapshotForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSnapshotForecastQuery:
    """Selects default snapshot forecasts. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSnapshotForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSnapshotForecast]) -> list[DefaultSnapshotForecast]:
        matched: list[DefaultSnapshotForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_snapshot_forecasts(
    store: DefaultSnapshotForecastStore,
    query: DefaultSnapshotForecastQuery,
) -> list[DefaultSnapshotForecast]:
    return query.apply(store.list())


@dataclass
class DefaultSnapshotForecastView:
    """How screens and exports show a default snapshot forecast."""

    code: str
    title: str
    segment: str
    summary: str
    starts_at: str
    name: str
    limit_text: str
    drift: str
    owner_id: str
    status_label: str


def to_default_snapshot_forecast_view(item: DefaultSnapshotForecast) -> DefaultSnapshotForecastView:
    return DefaultSnapshotForecastView(
        code=truncate(item.code, 120),
        title=item.title,
        segment=item.segment,
        summary=truncate(item.summary, 120),
        starts_at=str(item.starts_at),
        name=truncate(item.name, 40),
        limit_text=str(item.limit),
        drift=format(item.drift, ".2f"),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_default_snapshot_forecast_views(items: list[DefaultSnapshotForecast]) -> list[DefaultSnapshotForecastView]:
    views: list[DefaultSnapshotForecastView] = []
    for item in items:
        views.append(to_default_snapshot_forecast_view(item))
    return views


def sum_default_snapshot_forecast_view(view: DefaultSnapshotForecastView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_limit = int(view.limit_text)
    parsed_drift = float(view.drift)
    return float(parsed_starts_at) + float(parsed_limit) + parsed_drift


@dataclass
class DefaultSnapshotForecastManager:
    """Moves default snapshot forecasts through their life cycle and keeps a journal of what it did."""

    store: DefaultSnapshotForecastStore
    validator: DefaultSnapshotForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSnapshotForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSnapshotForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_snapshot_forecast_manager(
    store: DefaultSnapshotForecastStore,
    clock: Clock,
) -> DefaultSnapshotForecastManager:
    return DefaultSnapshotForecastManager(
        store=store,
        validator=default_default_snapshot_forecast_validator(),
        clock=clock,
        journal=[],
    )


def merge_default_snapshot_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_snapshot_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
