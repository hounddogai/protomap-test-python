"""Adaptive domain profiles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveDomainProfileStatus(StrEnum):
    """Where a adaptive domain profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveDomainProfile:
    """The record of a adaptive domain profile and its current status."""

    code: str
    title: str
    sample_rate: float
    attempts: int
    expires_at: int
    duration_minutes: int
    feature_name: str
    grace_days: int
    notes: str
    status: AdaptiveDomainProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainProfileStatus) -> bool:
        match self.status:
            case AdaptiveDomainProfileStatus.PLANNED:
                return next_ == AdaptiveDomainProfileStatus.SCHEDULED or next_ == AdaptiveDomainProfileStatus.IN_PROGRESS
            case AdaptiveDomainProfileStatus.SCHEDULED:
                match next_:
                    case AdaptiveDomainProfileStatus.IN_PROGRESS | AdaptiveDomainProfileStatus.CANCELLED:
                        return True
                return False
            case AdaptiveDomainProfileStatus.IN_PROGRESS:
                return next_ == AdaptiveDomainProfileStatus.CANCELLED
            case AdaptiveDomainProfileStatus.COMPLETED:
                match next_:
                    case AdaptiveDomainProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveDomainProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.sample_rate * float(self.duration_minutes), 2)

    def copy(self) -> AdaptiveDomainProfile:
        return AdaptiveDomainProfile(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            expires_at=self.expires_at,
            duration_minutes=self.duration_minutes,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_domain_profile(code: str, title: str) -> AdaptiveDomainProfile:
    """Starts a adaptive domain profile in status planned."""
    return AdaptiveDomainProfile(
        code=code,
        title=title,
        sample_rate=0.0,
        attempts=0,
        expires_at=0,
        duration_minutes=0,
        feature_name="",
        grace_days=0,
        notes="",
        status=AdaptiveDomainProfileStatus.PLANNED,
    )


class AdaptiveDomainProfileRule(Protocol):
    """A rule a adaptive domain profile must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainProfile) -> list[str]: ...


@dataclass
class AdaptiveDomainProfileAllowedNotesRule:
    allowed: list[str]

    def check(self, item: AdaptiveDomainProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is blocked"]
        return []


@dataclass
class AdaptiveDomainProfileTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainProfileRequiredFeatureNameRule:
    message: str

    def check(self, item: AdaptiveDomainProfile) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainProfileFeatureNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainProfile) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainProfileRequiredNotesRule:
    message: str

    def check(self, item: AdaptiveDomainProfile) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainProfileExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainProfile) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDomainProfileValidator:
    """Runs every rule of a adaptive domain profile."""

    rules: list[AdaptiveDomainProfileRule]

    def validate(self, item: AdaptiveDomainProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDomainProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_profile_validator() -> AdaptiveDomainProfileValidator:
    return AdaptiveDomainProfileValidator(
        rules=[AdaptiveDomainProfileAllowedNotesRule(allowed=["legacy", "legacy", "seasonal"]), AdaptiveDomainProfileTitleLengthRule(max_length=120), AdaptiveDomainProfileRequiredFeatureNameRule(message="adaptive domain profile needs this field"), AdaptiveDomainProfileFeatureNameLengthRule(max_length=3600), AdaptiveDomainProfileRequiredNotesRule(message="adaptive domain profile needs a value"), AdaptiveDomainProfileExpiresAtRangeRule(min=16, max=120)],
    )


class AdaptiveDomainProfileStore(Protocol):
    """Keeps adaptive domain profiles by code."""

    def find(self, code: str) -> AdaptiveDomainProfile | None: ...

    def save(self, item: AdaptiveDomainProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDomainProfile]: ...


@dataclass
class MemoryAdaptiveDomainProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDomainProfile]
    order: list[str]

    def find(self, code: str) -> AdaptiveDomainProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDomainProfile) -> None:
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

    def list(self) -> list[AdaptiveDomainProfile]:
        out: list[AdaptiveDomainProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_domain_profile_store() -> AdaptiveDomainProfileStore:
    return MemoryAdaptiveDomainProfileStore(items={}, order=[])


@dataclass
class CachedAdaptiveDomainProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDomainProfileStore
    entries: dict[str, AdaptiveDomainProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDomainProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDomainProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDomainProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDomainProfile]:
        return self.inner.list()


def new_cached_adaptive_domain_profile_store(
    inner: MemoryAdaptiveDomainProfileStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDomainProfileStore:
    return CachedAdaptiveDomainProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDomainProfileQuery:
    """Selects adaptive domain profiles. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDomainProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDomainProfile]) -> list[AdaptiveDomainProfile]:
        matched: list[AdaptiveDomainProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_domain_profiles(
    store: AdaptiveDomainProfileStore,
    query: AdaptiveDomainProfileQuery,
) -> list[AdaptiveDomainProfile]:
    return query.apply(store.list())


class AdaptiveDomainProfileStep(Protocol):
    """One step of the adaptive domain profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainProfile, value: float) -> float: ...


@dataclass
class TieredAdaptiveDomainProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDomainProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveDomainProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDomainProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveDomainProfileAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: AdaptiveDomainProfile, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PercentAdaptiveDomainProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDomainProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleAdaptiveDomainProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveDomainProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveDomainProfileEngine:
    """Runs the adaptive domain profile steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveDomainProfile) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDomainProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_domain_profile_engine() -> AdaptiveDomainProfileEngine:
    return AdaptiveDomainProfileEngine(
        steps=[TieredAdaptiveDomainProfileAdjuster(bounds=[2482.0, 3682.0, 9877.0], rates=[0.84, 1.08, 0.89]), MinimumAdaptiveDomainProfileAdjuster(minimum=22.0), AdaptiveDomainProfileAttemptsOffsetAdjuster(weight=1.36), PercentAdaptiveDomainProfileAdjuster(percent=-2.1), TitleAdaptiveDomainProfileAdjuster(factors={"east": 1.37, "west": 0.7})],
        trace=[],
        floor=1.9,
        ceiling=47974.0,
    )


@dataclass
class AdaptiveDomainProfileView:
    """How screens and exports show a adaptive domain profile."""

    code_text: str
    title: str
    sample_rate: str
    attempts: str
    expires_at_text: str
    duration_minutes: str
    feature_name: str
    grace_days: str
    notes: str
    status_label: str


def to_adaptive_domain_profile_view(item: AdaptiveDomainProfile) -> AdaptiveDomainProfileView:
    return AdaptiveDomainProfileView(
        code_text=truncate(item.code, 80),
        title=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        attempts=str(item.attempts),
        expires_at_text=str(item.expires_at),
        duration_minutes=str(item.duration_minutes),
        feature_name=truncate(item.feature_name, 80),
        grace_days=str(item.grace_days),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_domain_profile_views(items: list[AdaptiveDomainProfile]) -> list[AdaptiveDomainProfileView]:
    views: list[AdaptiveDomainProfileView] = []
    for item in items:
        views.append(to_adaptive_domain_profile_view(item))
    return views


def sum_adaptive_domain_profile_view(view: AdaptiveDomainProfileView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_attempts = int(view.attempts)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_sample_rate + float(parsed_attempts) + float(parsed_expires_at)


@dataclass
class AdaptiveDomainProfileReport:
    """Totals of adaptive domain profiles by title."""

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


def build_adaptive_domain_profile_report(
    title: str,
    items: list[AdaptiveDomainProfile],
    clock: Clock,
) -> AdaptiveDomainProfileReport:
    groups: dict[str, list[AdaptiveDomainProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveDomainProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return AdaptiveDomainProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveDomainProfileWorkflow:
    """Moves adaptive domain profiles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDomainProfileStore
    validator: AdaptiveDomainProfileValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDomainProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive domain profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDomainProfileStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive domain profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDomainProfileStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive domain profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_domain_profile_workflow(
    store: AdaptiveDomainProfileStore,
    clock: Clock,
) -> AdaptiveDomainProfileWorkflow:
    return AdaptiveDomainProfileWorkflow(
        store=store,
        validator=default_adaptive_domain_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_domain_profile_engine(),
    )


def adaptive_domain_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_domain_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def adaptive_domain_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81531.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81531.0:
            break
        spent += amount
        accepted += 1
    return accepted
