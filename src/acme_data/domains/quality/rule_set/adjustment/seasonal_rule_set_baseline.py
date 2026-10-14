"""Seasonal rule set baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalRuleSetBaselineStatus(StrEnum):
    """Where a seasonal rule set baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalRuleSetBaseline:
    """A seasonal rule set baseline as the rule set team keeps it."""

    code: str
    title: str
    notes: str
    name: str
    checksum: str
    ends_at: int
    status: SeasonalRuleSetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalRuleSetBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalRuleSetBaselineStatus) -> bool:
        match self.status:
            case SeasonalRuleSetBaselineStatus.REQUESTED:
                match next_:
                    case SeasonalRuleSetBaselineStatus.REVOKED:
                        return True
                return False
            case SeasonalRuleSetBaselineStatus.GRANTED:
                return next_ == SeasonalRuleSetBaselineStatus.REVOKED or next_ == SeasonalRuleSetBaselineStatus.EXPIRED
            case SeasonalRuleSetBaselineStatus.REVOKED:
                match next_:
                    case SeasonalRuleSetBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalRuleSetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal rule set baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> SeasonalRuleSetBaseline:
        return SeasonalRuleSetBaseline(
            code=self.code,
            title=self.title,
            notes=self.notes,
            name=self.name,
            checksum=self.checksum,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_rule_set_baseline(code: str, title: str) -> SeasonalRuleSetBaseline:
    """Starts a seasonal rule set baseline in status requested."""
    return SeasonalRuleSetBaseline(
        code=code,
        title=title,
        notes="",
        name="",
        checksum="",
        ends_at=0,
        status=SeasonalRuleSetBaselineStatus.REQUESTED,
    )


class SeasonalRuleSetBaselineRule(Protocol):
    """A rule a seasonal rule set baseline must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalRuleSetBaseline) -> list[str]: ...


@dataclass
class SeasonalRuleSetBaselineNameLengthRule:
    max_length: int

    def check(self, item: SeasonalRuleSetBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalRuleSetBaselineRequiredNotesRule:
    message: str

    def check(self, item: SeasonalRuleSetBaseline) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalRuleSetBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalRuleSetBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class SeasonalRuleSetBaselineEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalRuleSetBaseline) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalRuleSetBaselineValidator:
    """Runs every rule of a seasonal rule set baseline."""

    rules: list[SeasonalRuleSetBaselineRule]

    def validate(self, item: SeasonalRuleSetBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalRuleSetBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalRuleSetBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_rule_set_baseline_validator() -> SeasonalRuleSetBaselineValidator:
    return SeasonalRuleSetBaselineValidator(
        rules=[SeasonalRuleSetBaselineNameLengthRule(max_length=64), SeasonalRuleSetBaselineRequiredNotesRule(message="seasonal rule set baseline needs a value"), SeasonalRuleSetBaselineAllowedNameRule(allowed=["manual"]), SeasonalRuleSetBaselineEndsAtRangeRule(min=64, max=120)],
    )


class SeasonalRuleSetBaselineStore(Protocol):
    """Keeps seasonal rule set baselines by code."""

    def find(self, code: str) -> SeasonalRuleSetBaseline | None: ...

    def save(self, item: SeasonalRuleSetBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalRuleSetBaseline]: ...


@dataclass
class MemorySeasonalRuleSetBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalRuleSetBaseline]
    order: list[str]

    def find(self, code: str) -> SeasonalRuleSetBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalRuleSetBaseline) -> None:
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

    def list(self) -> list[SeasonalRuleSetBaseline]:
        out: list[SeasonalRuleSetBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_rule_set_baseline_store() -> SeasonalRuleSetBaselineStore:
    return MemorySeasonalRuleSetBaselineStore(items={}, order=[])


@dataclass
class CachedSeasonalRuleSetBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalRuleSetBaselineStore
    entries: dict[str, SeasonalRuleSetBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalRuleSetBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalRuleSetBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalRuleSetBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalRuleSetBaseline]:
        return self.inner.list()


def new_cached_seasonal_rule_set_baseline_store(
    inner: MemorySeasonalRuleSetBaselineStore,
    ttl: int,
    clock: Clock,
) -> SeasonalRuleSetBaselineStore:
    return CachedSeasonalRuleSetBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalRuleSetBaselineQuery:
    """Selects seasonal rule set baselines. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalRuleSetBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalRuleSetBaseline]) -> list[SeasonalRuleSetBaseline]:
        matched: list[SeasonalRuleSetBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_rule_set_baselines(
    store: SeasonalRuleSetBaselineStore,
    query: SeasonalRuleSetBaselineQuery,
) -> list[SeasonalRuleSetBaseline]:
    return query.apply(store.list())


class SeasonalRuleSetBaselineModifier(Protocol):
    """One step of the seasonal rule set baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalRuleSetBaseline, value: float) -> float: ...


@dataclass
class FlaggedSeasonalRuleSetBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalRuleSetBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalRuleSetBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalRuleSetBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalRuleSetBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalRuleSetBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalRuleSetBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalRuleSetBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalRuleSetBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalRuleSetBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalRuleSetBaselineEngine:
    """Runs the seasonal rule set baseline steps in order and keeps a trace of each."""

    steps: list[SeasonalRuleSetBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalRuleSetBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalRuleSetBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_rule_set_baseline_engine(flags: Registry) -> SeasonalRuleSetBaselineEngine:
    return SeasonalRuleSetBaselineEngine(
        steps=[FlaggedSeasonalRuleSetBaselineAdjuster(flags=flags, flag="seasonal-rule-set-baseline-lenient", percent=-5.4), RoundingSeasonalRuleSetBaselineAdjuster(step=0.1), TieredSeasonalRuleSetBaselineAdjuster(bounds=[386.0, 3726.0, 8150.0, 9996.0], rates=[1.08, 0.98, 1.02, 0.92]), MinimumSeasonalRuleSetBaselineAdjuster(minimum=22.6), CapSeasonalRuleSetBaselineAdjuster(cap=31964.0)],
        trace=[],
        floor=0.4,
        ceiling=82195.4,
    )


@dataclass
class SeasonalRuleSetBaselineView:
    """How screens and exports show a seasonal rule set baseline."""

    code_text: str
    title_text: str
    notes: str
    name: str
    checksum_text: str
    ends_at: str
    status_label: str


def to_seasonal_rule_set_baseline_view(item: SeasonalRuleSetBaseline) -> SeasonalRuleSetBaselineView:
    return SeasonalRuleSetBaselineView(
        code_text=truncate(item.code, 40),
        title_text=truncate(item.title, 64),
        notes=item.notes,
        name=item.name,
        checksum_text=truncate(item.checksum, 64),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_rule_set_baseline_views(items: list[SeasonalRuleSetBaseline]) -> list[SeasonalRuleSetBaselineView]:
    views: list[SeasonalRuleSetBaselineView] = []
    for item in items:
        views.append(to_seasonal_rule_set_baseline_view(item))
    return views


def sum_seasonal_rule_set_baseline_view(view: SeasonalRuleSetBaselineView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class SeasonalRuleSetBaselineReport:
    """Totals of seasonal rule set baselines by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_seasonal_rule_set_baseline_report(
    title: str,
    items: list[SeasonalRuleSetBaseline],
    clock: Clock,
) -> SeasonalRuleSetBaselineReport:
    groups: dict[str, list[SeasonalRuleSetBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalRuleSetBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalRuleSetBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalRuleSetBaselineService:
    """Moves seasonal rule set baselines through their life cycle and keeps a journal of what it did."""

    store: SeasonalRuleSetBaselineStore
    validator: SeasonalRuleSetBaselineValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalRuleSetBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalRuleSetBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalRuleSetBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal rule set baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_rule_set_baseline_service(
    store: SeasonalRuleSetBaselineStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalRuleSetBaselineService:
    return SeasonalRuleSetBaselineService(
        store=store,
        validator=default_seasonal_rule_set_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_rule_set_baseline_engine(flags),
    )


def merge_seasonal_rule_set_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_rule_set_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_rule_set_baseline(score: float) -> str:
    """Names the band a seasonal rule set baseline score falls in."""
    if score < 64.6:
        return "ok"
    if score < 66.2:
        return "medium"
    return "low"


def seasonal_rule_set_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
