"""Expectation preferences: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.mapping.check_run_mapping import classify_check_run_mapping
from acme_data.domains.quality.check_run.mapping.legacy_check_run_mapping import LegacyCheckRunMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExpectationPreferenceStatus(StrEnum):
    """Where a expectation preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationPreference:
    """The record of a expectation preference and its current status."""

    code: str
    name: str
    checksum: str
    owner_team: str
    title: str
    ceiling: float
    ratio: float
    status: ExpectationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationPreferenceStatus) -> bool:
        match self.status:
            case ExpectationPreferenceStatus.PROPOSED:
                match next_:
                    case ExpectationPreferenceStatus.REJECTED | ExpectationPreferenceStatus.WITHDRAWN:
                        return True
                return False
            case ExpectationPreferenceStatus.APPROVED:
                return next_ == ExpectationPreferenceStatus.REJECTED or next_ == ExpectationPreferenceStatus.WITHDRAWN
            case ExpectationPreferenceStatus.REJECTED:
                match next_:
                    case ExpectationPreferenceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation preference'} {self.code}"

    def effective_value(self) -> float:
        return round(self.ceiling * self.ratio, 2)

    def copy(self) -> ExpectationPreference:
        return ExpectationPreference(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            owner_team=self.owner_team,
            title=self.title,
            ceiling=self.ceiling,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_expectation_preference(code: str, name: str) -> ExpectationPreference:
    """Starts a expectation preference in status proposed."""
    return ExpectationPreference(
        code=code,
        name=name,
        checksum="",
        owner_team="",
        title="",
        ceiling=0.0,
        ratio=0.0,
        status=ExpectationPreferenceStatus.PROPOSED,
    )


class ExpectationPreferenceStore(Protocol):
    """Keeps expectation preferences by code."""

    def find(self, code: str) -> ExpectationPreference | None: ...

    def save(self, item: ExpectationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationPreference]: ...


@dataclass
class MemoryExpectationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationPreference]
    order: list[str]

    def find(self, code: str) -> ExpectationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationPreference) -> None:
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

    def list(self) -> list[ExpectationPreference]:
        out: list[ExpectationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_preference_store() -> ExpectationPreferenceStore:
    return MemoryExpectationPreferenceStore(items={}, order=[])


@dataclass
class CachedExpectationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationPreferenceStore
    entries: dict[str, ExpectationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationPreference]:
        return self.inner.list()


def new_cached_expectation_preference_store(
    inner: MemoryExpectationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ExpectationPreferenceStore:
    return CachedExpectationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationPreferenceQuery:
    """Selects expectation preferences. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationPreference]) -> list[ExpectationPreference]:
        matched: list[ExpectationPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_preferences(
    store: ExpectationPreferenceStore,
    query: ExpectationPreferenceQuery,
) -> list[ExpectationPreference]:
    return query.apply(store.list())


class ExpectationPreferenceStep(Protocol):
    """One step of the expectation preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationPreference, value: float) -> float: ...


@dataclass
class CapExpectationPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationPreferenceRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ExpectationPreference, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentExpectationPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedExpectationPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExpectationPreferenceEngine:
    """Runs the expectation preference steps in order and keeps a trace of each."""

    steps: list[ExpectationPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExpectationPreference) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_expectation_preference_engine(flags: Registry) -> ExpectationPreferenceEngine:
    return ExpectationPreferenceEngine(
        steps=[CapExpectationPreferenceAdjuster(cap=28773.0), ExpectationPreferenceRatioOffsetAdjuster(weight=1.55), PercentExpectationPreferenceAdjuster(percent=-8.6), FlaggedExpectationPreferenceAdjuster(flags=flags, flag="expectation-preference-seasonal", percent=2.6), MinimumExpectationPreferenceAdjuster(minimum=46.8)],
        trace=[],
        floor=2.9,
        ceiling=92003.3,
    )


@dataclass
class ExpectationPreferenceView:
    """How screens and exports show a expectation preference."""

    code: str
    name: str
    checksum_text: str
    owner_team: str
    title_text: str
    ceiling: str
    ratio: str
    status_label: str


def to_expectation_preference_view(item: ExpectationPreference) -> ExpectationPreferenceView:
    return ExpectationPreferenceView(
        code=truncate(item.code, 64),
        name=item.name,
        checksum_text=item.checksum,
        owner_team=truncate(item.owner_team, 120),
        title_text=item.title,
        ceiling=format(item.ceiling, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_preference_views(items: list[ExpectationPreference]) -> list[ExpectationPreferenceView]:
    views: list[ExpectationPreferenceView] = []
    for item in items:
        views.append(to_expectation_preference_view(item))
    return views


def sum_expectation_preference_view(view: ExpectationPreferenceView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_ratio = float(view.ratio)
    return parsed_ceiling + parsed_ratio


@dataclass
class ExpectationPreferenceReport:
    """Totals of expectation preferences by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_expectation_preference_report(
    title: str,
    items: list[ExpectationPreference],
    clock: Clock,
) -> ExpectationPreferenceReport:
    groups: dict[str, list[ExpectationPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ExpectationPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def expectation_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def expectation_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_check_run_mappings_for_preference(items: list[LegacyCheckRunMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_expectation_preferences_from_mapping(items: list[LegacyCheckRunMapping]) -> list[ExpectationPreference]:
    out: list[ExpectationPreference] = []
    for item in items:
        derived = new_expectation_preference(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_expectation_preference(item: ExpectationPreference) -> str:
    return classify_check_run_mapping(item.effective_value())
