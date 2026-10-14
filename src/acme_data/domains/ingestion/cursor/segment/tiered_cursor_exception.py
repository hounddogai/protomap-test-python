"""Tiered cursor exceptions: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.estimate.fallback_mapping_tier import classify_fallback_mapping_tier
from acme_data.domains.ingestion.mapping.estimate.global_mapping_estimate import GlobalMappingEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredCursorExceptionStatus(StrEnum):
    """Where a tiered cursor exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredCursorException:
    """A tiered cursor exception. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    window_days: int
    row_count: int
    schema_version: int
    amount: float
    pinned: bool
    country: str
    notes: str
    status: TieredCursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCursorExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredCursorExceptionStatus) -> bool:
        match self.status:
            case TieredCursorExceptionStatus.REQUESTED:
                match next_:
                    case TieredCursorExceptionStatus.REVOKED | TieredCursorExceptionStatus.EXPIRED:
                        return True
                return False
            case TieredCursorExceptionStatus.GRANTED:
                match next_:
                    case TieredCursorExceptionStatus.EXPIRED:
                        return True
                return False
            case TieredCursorExceptionStatus.REVOKED:
                return next_ == TieredCursorExceptionStatus.EXPIRED
        return False

    def move_to(self, next_: TieredCursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'tiered cursor exception'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.row_count) + float(self.window_days), 2)

    def copy(self) -> TieredCursorException:
        return TieredCursorException(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            window_days=self.window_days,
            row_count=self.row_count,
            schema_version=self.schema_version,
            amount=self.amount,
            pinned=self.pinned,
            country=self.country,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_cursor_exception(code: str, name: str) -> TieredCursorException:
    """Starts a tiered cursor exception in status requested."""
    return TieredCursorException(
        code=code,
        name=name,
        attempts=0,
        window_days=0,
        row_count=0,
        schema_version=0,
        amount=0.0,
        pinned=False,
        country="",
        notes="",
        status=TieredCursorExceptionStatus.REQUESTED,
    )


class TieredCursorExceptionRule(Protocol):
    """A rule a tiered cursor exception must pass. Check returns its problems, or none."""

    def check(self, item: TieredCursorException) -> list[str]: ...


@dataclass
class TieredCursorExceptionPinnedGuardRule:
    limit: int

    def check(self, item: TieredCursorException) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TieredCursorExceptionRequiredNotesRule:
    message: str

    def check(self, item: TieredCursorException) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCursorExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TieredCursorException) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TieredCursorExceptionAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TieredCursorException) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCursorExceptionValidator:
    """Runs every rule of a tiered cursor exception."""

    rules: list[TieredCursorExceptionRule]

    def validate(self, item: TieredCursorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredCursorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCursorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cursor_exception_validator() -> TieredCursorExceptionValidator:
    return TieredCursorExceptionValidator(
        rules=[TieredCursorExceptionPinnedGuardRule(limit=1000), TieredCursorExceptionRequiredNotesRule(message="tiered cursor exception needs a value"), TieredCursorExceptionRowCountRangeRule(min=16, max=32), TieredCursorExceptionAttemptsRangeRule(min=80, max=3600)],
    )


class TieredCursorExceptionStore(Protocol):
    """Keeps tiered cursor exceptions by code."""

    def find(self, code: str) -> TieredCursorException | None: ...

    def save(self, item: TieredCursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCursorException]: ...


@dataclass
class MemoryTieredCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCursorException]
    order: list[str]

    def find(self, code: str) -> TieredCursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCursorException) -> None:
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

    def list(self) -> list[TieredCursorException]:
        out: list[TieredCursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cursor_exception_store() -> TieredCursorExceptionStore:
    return MemoryTieredCursorExceptionStore(items={}, order=[])


@dataclass
class CachedTieredCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCursorExceptionStore
    entries: dict[str, TieredCursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCursorException]:
        return self.inner.list()


def new_cached_tiered_cursor_exception_store(
    inner: MemoryTieredCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredCursorExceptionStore:
    return CachedTieredCursorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCursorExceptionQuery:
    """Selects tiered cursor exceptions. Empty fields match all."""

    country: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCursorException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCursorException]) -> list[TieredCursorException]:
        matched: list[TieredCursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cursor_exceptions(
    store: TieredCursorExceptionStore,
    query: TieredCursorExceptionQuery,
) -> list[TieredCursorException]:
    return query.apply(store.list())


class TieredCursorExceptionStep(Protocol):
    """One step of the tiered cursor exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCursorException, value: float) -> float: ...


@dataclass
class MinimumTieredCursorExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredCursorException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredCursorExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCursorException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredCursorExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCursorException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryTieredCursorExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TieredCursorException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCursorExceptionAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: TieredCursorException, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class FlaggedTieredCursorExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCursorException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCursorExceptionEngine:
    """Runs the tiered cursor exception steps in order and keeps a trace of each."""

    steps: list[TieredCursorExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredCursorException) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCursorException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_cursor_exception_engine(flags: Registry) -> TieredCursorExceptionEngine:
    return TieredCursorExceptionEngine(
        steps=[MinimumTieredCursorExceptionAdjuster(minimum=6.8), CapTieredCursorExceptionAdjuster(cap=39979.0), PercentTieredCursorExceptionAdjuster(percent=-18.1), CountryTieredCursorExceptionAdjuster(factors={"central": 1.03, "south": 1.31, "online": 1.01}), TieredCursorExceptionAmountOffsetAdjuster(weight=1.68), FlaggedTieredCursorExceptionAdjuster(flags=flags, flag="tiered-cursor-exception-legacy", percent=-0.8)],
        trace=[],
        floor=1.0,
        ceiling=23444.6,
    )


@dataclass
class TieredCursorExceptionView:
    """How screens and exports show a tiered cursor exception."""

    code_text: str
    name_text: str
    attempts: str
    window_days: str
    row_count_text: str
    schema_version: str
    amount: str
    pinned: str
    country: str
    notes: str
    status_label: str


def to_tiered_cursor_exception_view(item: TieredCursorException) -> TieredCursorExceptionView:
    return TieredCursorExceptionView(
        code_text=item.code,
        name_text=item.name,
        attempts=str(item.attempts),
        window_days=str(item.window_days),
        row_count_text=str(item.row_count),
        schema_version=str(item.schema_version),
        amount=format(item.amount, ".2f"),
        pinned=f"{item.pinned}",
        country=truncate(item.country, 80),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cursor_exception_views(items: list[TieredCursorException]) -> list[TieredCursorExceptionView]:
    views: list[TieredCursorExceptionView] = []
    for item in items:
        views.append(to_tiered_cursor_exception_view(item))
    return views


def sum_tiered_cursor_exception_view(view: TieredCursorExceptionView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_window_days = int(view.window_days)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_attempts) + float(parsed_window_days) + float(parsed_row_count)


@dataclass
class TieredCursorExceptionReport:
    """Totals of tiered cursor exceptions by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_cursor_exception_report(
    title: str,
    items: list[TieredCursorException],
    clock: Clock,
) -> TieredCursorExceptionReport:
    groups: dict[str, list[TieredCursorException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredCursorException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return TieredCursorExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_cursor_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16733.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16733.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_cursor_exception_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_global_mapping_estimates_for_exception(items: list[GlobalMappingEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_tiered_cursor_exceptions_from_estimate(
    items: list[GlobalMappingEstimate],
) -> list[TieredCursorException]:
    out: list[TieredCursorException] = []
    for item in items:
        derived = new_tiered_cursor_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_tiered_cursor_exception(item: TieredCursorException) -> str:
    return classify_fallback_mapping_tier(item.net_exposure())
