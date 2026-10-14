"""Cursor forecasts: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.score.capped_sync_run_draft import classify_capped_sync_run_draft
from acme_data.domains.ingestion.sync_run.score.sync_run_checkpoint import SyncRunCheckpoint
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorForecastStatus(StrEnum):
    """Where a cursor forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CursorForecast:
    """A cursor forecast as the cursor team keeps it."""

    code: str
    label: str
    floor_value: float
    pinned: bool
    active: bool
    title: str
    accuracy: float
    status: CursorForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CursorForecastStatus) -> bool:
        match self.status:
            case CursorForecastStatus.IDLE:
                return next_ == CursorForecastStatus.STOPPED
            case CursorForecastStatus.WARMING:
                match next_:
                    case CursorForecastStatus.STOPPED:
                        return True
                return False
            case CursorForecastStatus.READY:
                match next_:
                    case CursorForecastStatus.DRAINING:
                        return True
                return False
            case CursorForecastStatus.DRAINING:
                return next_ == CursorForecastStatus.STOPPED
        return False

    def move_to(self, next_: CursorForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.accuracy + self.floor_value, 2)

    def copy(self) -> CursorForecast:
        return CursorForecast(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            pinned=self.pinned,
            active=self.active,
            title=self.title,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cursor_forecast(code: str, label: str) -> CursorForecast:
    """Starts a cursor forecast in status idle."""
    return CursorForecast(
        code=code,
        label=label,
        floor_value=0.0,
        pinned=False,
        active=False,
        title="",
        accuracy=0.0,
        status=CursorForecastStatus.IDLE,
    )


class CursorForecastRule(Protocol):
    """A rule a cursor forecast must pass. Check returns its problems, or none."""

    def check(self, item: CursorForecast) -> list[str]: ...


@dataclass
class CursorForecastCodePrefixRule:
    prefix: str

    def check(self, item: CursorForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorForecastCodeLengthRule:
    max_length: int

    def check(self, item: CursorForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorForecastRequiredTitleRule:
    message: str

    def check(self, item: CursorForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorForecastAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CursorForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class CursorForecastLabelLengthRule:
    max_length: int

    def check(self, item: CursorForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorForecastValidator:
    """Runs every rule of a cursor forecast."""

    rules: list[CursorForecastRule]

    def validate(self, item: CursorForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_forecast_validator() -> CursorForecastValidator:
    return CursorForecastValidator(
        rules=[CursorForecastCodePrefixRule(prefix="X"), CursorForecastCodeLengthRule(max_length=255), CursorForecastRequiredTitleRule(message="cursor forecast needs an entry"), CursorForecastAllowedLabelRule(allowed=["primary", "strict", "global"]), CursorForecastLabelLengthRule(max_length=3600)],
    )


class CursorForecastStore(Protocol):
    """Keeps cursor forecasts by code."""

    def find(self, code: str) -> CursorForecast | None: ...

    def save(self, item: CursorForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorForecast]: ...


@dataclass
class MemoryCursorForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorForecast]
    order: list[str]

    def find(self, code: str) -> CursorForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorForecast) -> None:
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

    def list(self) -> list[CursorForecast]:
        out: list[CursorForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_forecast_store() -> CursorForecastStore:
    return MemoryCursorForecastStore(items={}, order=[])


@dataclass
class CachedCursorForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorForecastStore
    entries: dict[str, CursorForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorForecast]:
        return self.inner.list()


def new_cached_cursor_forecast_store(
    inner: MemoryCursorForecastStore,
    ttl: int,
    clock: Clock,
) -> CursorForecastStore:
    return CachedCursorForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorForecastQuery:
    """Selects cursor forecasts. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorForecast]) -> list[CursorForecast]:
        matched: list[CursorForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_forecasts(store: CursorForecastStore, query: CursorForecastQuery) -> list[CursorForecast]:
    return query.apply(store.list())


@dataclass
class CursorForecastView:
    """How screens and exports show a cursor forecast."""

    code_text: str
    label: str
    floor_value: str
    pinned_text: str
    active: str
    title: str
    accuracy: str
    status_label: str


def to_cursor_forecast_view(item: CursorForecast) -> CursorForecastView:
    return CursorForecastView(
        code_text=item.code,
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        pinned_text=f"{item.pinned}",
        active=f"{item.active}",
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_forecast_views(items: list[CursorForecast]) -> list[CursorForecastView]:
    views: list[CursorForecastView] = []
    for item in items:
        views.append(to_cursor_forecast_view(item))
    return views


def sum_cursor_forecast_view(view: CursorForecastView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_accuracy = float(view.accuracy)
    return parsed_floor_value + parsed_accuracy


@dataclass
class CursorForecastReport:
    """Totals of cursor forecasts by label."""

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


def build_cursor_forecast_report(title: str, items: list[CursorForecast], clock: Clock) -> CursorForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return CursorForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorForecastCoordinator:
    """Moves cursor forecasts through their life cycle and keeps a journal of what it did."""

    store: CursorForecastStore
    validator: CursorForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_cursor_forecast_coordinator(store: CursorForecastStore, clock: Clock) -> CursorForecastCoordinator:
    return CursorForecastCoordinator(
        store=store,
        validator=default_cursor_forecast_validator(),
        clock=clock,
        journal=[],
    )


def cursor_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_cursor_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_sync_run_checkpoints_for_forecast(items: list[SyncRunCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_cursor_forecasts_from_checkpoint(items: list[SyncRunCheckpoint]) -> list[CursorForecast]:
    out: list[CursorForecast] = []
    for item in items:
        derived = new_cursor_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_cursor_forecast(item: CursorForecast) -> str:
    return classify_capped_sync_run_draft(item.projected_volume())
