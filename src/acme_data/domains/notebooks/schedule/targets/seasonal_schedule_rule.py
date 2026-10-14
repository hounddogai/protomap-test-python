"""Seasonal schedule rules: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.snapshot.lenient_notebook_snapshot import LenientNotebookSnapshot
from acme_data.domains.notebooks.notebook.snapshot.scheduled_notebook_checkpoint import (
    scheduled_notebook_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalScheduleRuleStatus(StrEnum):
    """Where a seasonal schedule rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalScheduleRule:
    """The record of a seasonal schedule rule and its current status."""

    code: str
    title: str
    starts_at: int
    drift: float
    country: str
    status: SeasonalScheduleRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalScheduleRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalScheduleRuleStatus) -> bool:
        match self.status:
            case SeasonalScheduleRuleStatus.OPEN:
                return next_ == SeasonalScheduleRuleStatus.ARCHIVED
            case SeasonalScheduleRuleStatus.IN_REVIEW:
                return next_ == SeasonalScheduleRuleStatus.RESOLVED or next_ == SeasonalScheduleRuleStatus.REOPENED
            case SeasonalScheduleRuleStatus.RESOLVED:
                match next_:
                    case SeasonalScheduleRuleStatus.REOPENED | SeasonalScheduleRuleStatus.ARCHIVED:
                        return True
                return False
            case SeasonalScheduleRuleStatus.REOPENED:
                match next_:
                    case SeasonalScheduleRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalScheduleRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal schedule rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal schedule rule'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.starts_at) + self.drift, 2)

    def copy(self) -> SeasonalScheduleRule:
        return SeasonalScheduleRule(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            drift=self.drift,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_schedule_rule(code: str, title: str) -> SeasonalScheduleRule:
    """Starts a seasonal schedule rule in status open."""
    return SeasonalScheduleRule(
        code=code,
        title=title,
        starts_at=0,
        drift=0.0,
        country="",
        status=SeasonalScheduleRuleStatus.OPEN,
    )


class SeasonalScheduleRuleRule(Protocol):
    """A rule a seasonal schedule rule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalScheduleRule) -> list[str]: ...


@dataclass
class SeasonalScheduleRuleRequiredCountryRule:
    message: str

    def check(self, item: SeasonalScheduleRule) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalScheduleRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalScheduleRule) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalScheduleRuleRequiredTitleRule:
    message: str

    def check(self, item: SeasonalScheduleRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalScheduleRuleDriftRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalScheduleRule) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class SeasonalScheduleRuleValidator:
    """Runs every rule of a seasonal schedule rule."""

    rules: list[SeasonalScheduleRuleRule]

    def validate(self, item: SeasonalScheduleRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalScheduleRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalScheduleRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_schedule_rule_validator() -> SeasonalScheduleRuleValidator:
    return SeasonalScheduleRuleValidator(
        rules=[SeasonalScheduleRuleRequiredCountryRule(message="seasonal schedule rule needs a value"), SeasonalScheduleRuleStartsAtRangeRule(min=80, max=80), SeasonalScheduleRuleRequiredTitleRule(message="seasonal schedule rule needs this field"), SeasonalScheduleRuleDriftRangeRule(min=2.3, max=3932.8)],
    )


class SeasonalScheduleRuleStore(Protocol):
    """Keeps seasonal schedule rules by code."""

    def find(self, code: str) -> SeasonalScheduleRule | None: ...

    def save(self, item: SeasonalScheduleRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalScheduleRule]: ...


@dataclass
class MemorySeasonalScheduleRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalScheduleRule]
    order: list[str]

    def find(self, code: str) -> SeasonalScheduleRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalScheduleRule) -> None:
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

    def list(self) -> list[SeasonalScheduleRule]:
        out: list[SeasonalScheduleRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_schedule_rule_store() -> SeasonalScheduleRuleStore:
    return MemorySeasonalScheduleRuleStore(items={}, order=[])


@dataclass
class CachedSeasonalScheduleRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalScheduleRuleStore
    entries: dict[str, SeasonalScheduleRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalScheduleRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalScheduleRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalScheduleRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalScheduleRule]:
        return self.inner.list()


def new_cached_seasonal_schedule_rule_store(
    inner: MemorySeasonalScheduleRuleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalScheduleRuleStore:
    return CachedSeasonalScheduleRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalScheduleRuleQuery:
    """Selects seasonal schedule rules. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalScheduleRule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalScheduleRule]) -> list[SeasonalScheduleRule]:
        matched: list[SeasonalScheduleRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_schedule_rules(
    store: SeasonalScheduleRuleStore,
    query: SeasonalScheduleRuleQuery,
) -> list[SeasonalScheduleRule]:
    return query.apply(store.list())


class SeasonalScheduleRuleAdjuster(Protocol):
    """One step of the seasonal schedule rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalScheduleRule, value: float) -> float: ...


@dataclass
class CapSeasonalScheduleRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalScheduleRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountrySeasonalScheduleRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SeasonalScheduleRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalScheduleRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalScheduleRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalScheduleRuleEngine:
    """Runs the seasonal schedule rule steps in order and keeps a trace of each."""

    steps: list[SeasonalScheduleRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalScheduleRule) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalScheduleRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_schedule_rule_engine(flags: Registry) -> SeasonalScheduleRuleEngine:
    return SeasonalScheduleRuleEngine(
        steps=[CapSeasonalScheduleRuleAdjuster(cap=6706.0), CountrySeasonalScheduleRuleAdjuster(factors={"east": 0.86, "west": 0.73, "south": 1.39}), FlaggedSeasonalScheduleRuleAdjuster(flags=flags, flag="seasonal-schedule-rule-legacy", percent=-1.2)],
        trace=[],
        floor=0.6,
        ceiling=50435.3,
    )


@dataclass
class SeasonalScheduleRuleView:
    """How screens and exports show a seasonal schedule rule."""

    code: str
    title: str
    starts_at: str
    drift_text: str
    country: str
    status_label: str


def to_seasonal_schedule_rule_view(item: SeasonalScheduleRule) -> SeasonalScheduleRuleView:
    return SeasonalScheduleRuleView(
        code=item.code,
        title=item.title,
        starts_at=str(item.starts_at),
        drift_text=format(item.drift, ".2f"),
        country=truncate(item.country, 40),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_schedule_rule_views(items: list[SeasonalScheduleRule]) -> list[SeasonalScheduleRuleView]:
    views: list[SeasonalScheduleRuleView] = []
    for item in items:
        views.append(to_seasonal_schedule_rule_view(item))
    return views


def sum_seasonal_schedule_rule_view(view: SeasonalScheduleRuleView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_drift = float(view.drift_text)
    return float(parsed_starts_at) + parsed_drift


@dataclass
class SeasonalScheduleRuleManager:
    """Moves seasonal schedule rules through their life cycle and keeps a journal of what it did."""

    store: SeasonalScheduleRuleStore
    validator: SeasonalScheduleRuleValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalScheduleRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schedule rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalScheduleRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schedule rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalScheduleRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal schedule rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_schedule_rule_manager(
    store: SeasonalScheduleRuleStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalScheduleRuleManager:
    return SeasonalScheduleRuleManager(
        store=store,
        validator=default_seasonal_schedule_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_schedule_rule_engine(flags),
    )


def merge_seasonal_schedule_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_schedule_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def seasonal_schedule_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def seasonal_schedule_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_notebook_snapshots_for_rule(items: list[LenientNotebookSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_seasonal_schedule_rules_from_snapshot(
    items: list[LenientNotebookSnapshot],
) -> list[SeasonalScheduleRule]:
    out: list[SeasonalScheduleRule] = []
    for item in items:
        derived = new_seasonal_schedule_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_seasonal_schedule_rule(item: SeasonalScheduleRule) -> str:
    return scheduled_notebook_checkpoint_bucket(item.projected_value())
