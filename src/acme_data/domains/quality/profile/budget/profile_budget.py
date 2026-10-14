"""Profile budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileBudgetStatus(StrEnum):
    """Where a profile budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileBudget:
    """The record of a profile budget and its current status."""

    code: str
    name: str
    timezone: str
    contact_email: str
    maximum: float
    duration_minutes: int
    limit: int
    ends_at: int
    rate: float
    ratio: float
    status: ProfileBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileBudgetStatus) -> bool:
        match self.status:
            case ProfileBudgetStatus.NEW:
                match next_:
                    case ProfileBudgetStatus.QUEUED:
                        return True
                return False
            case ProfileBudgetStatus.QUEUED:
                return next_ == ProfileBudgetStatus.DONE or next_ == ProfileBudgetStatus.FAILED
            case ProfileBudgetStatus.RUNNING:
                match next_:
                    case ProfileBudgetStatus.DONE | ProfileBudgetStatus.FAILED:
                        return True
                return False
            case ProfileBudgetStatus.DONE:
                return next_ == ProfileBudgetStatus.FAILED
        return False

    def move_to(self, next_: ProfileBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_value(self) -> float:
        return round(self.ratio - float(self.duration_minutes), 2)

    def copy(self) -> ProfileBudget:
        return ProfileBudget(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            contact_email=self.contact_email,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            limit=self.limit,
            ends_at=self.ends_at,
            rate=self.rate,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_profile_budget(code: str, name: str) -> ProfileBudget:
    """Starts a profile budget in status new."""
    return ProfileBudget(
        code=code,
        name=name,
        timezone="",
        contact_email="",
        maximum=0.0,
        duration_minutes=0,
        limit=0,
        ends_at=0,
        rate=0.0,
        ratio=0.0,
        status=ProfileBudgetStatus.NEW,
    )


class ProfileBudgetRule(Protocol):
    """A rule a profile budget must pass. Check returns its problems, or none."""

    def check(self, item: ProfileBudget) -> list[str]: ...


@dataclass
class ProfileBudgetLimitRangeRule:
    min: int
    max: int

    def check(self, item: ProfileBudget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileBudgetRequiredContactEmailRule:
    message: str

    def check(self, item: ProfileBudget) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileBudgetRequiredNameRule:
    message: str

    def check(self, item: ProfileBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ProfileBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileBudgetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ProfileBudget) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileBudgetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ProfileBudget) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ProfileBudgetValidator:
    """Runs every rule of a profile budget."""

    rules: list[ProfileBudgetRule]

    def validate(self, item: ProfileBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_budget_validator() -> ProfileBudgetValidator:
    return ProfileBudgetValidator(
        rules=[ProfileBudgetLimitRangeRule(min=64, max=255), ProfileBudgetRequiredContactEmailRule(message="profile budget needs an entry"), ProfileBudgetRequiredNameRule(message="profile budget needs an entry"), ProfileBudgetCodePrefixRule(prefix="ACM"), ProfileBudgetDurationMinutesRangeRule(min=120, max=1000), ProfileBudgetEndsAtRangeRule(min=64, max=255)],
    )


class ProfileBudgetStore(Protocol):
    """Keeps profile budgets by code."""

    def find(self, code: str) -> ProfileBudget | None: ...

    def save(self, item: ProfileBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileBudget]: ...


@dataclass
class MemoryProfileBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileBudget]
    order: list[str]

    def find(self, code: str) -> ProfileBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileBudget) -> None:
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

    def list(self) -> list[ProfileBudget]:
        out: list[ProfileBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_budget_store() -> ProfileBudgetStore:
    return MemoryProfileBudgetStore(items={}, order=[])


@dataclass
class CachedProfileBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileBudgetStore
    entries: dict[str, ProfileBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileBudget]:
        return self.inner.list()


def new_cached_profile_budget_store(inner: MemoryProfileBudgetStore, ttl: int, clock: Clock) -> ProfileBudgetStore:
    return CachedProfileBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileBudgetQuery:
    """Selects profile budgets. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileBudget]) -> list[ProfileBudget]:
        matched: list[ProfileBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_budgets(store: ProfileBudgetStore, query: ProfileBudgetQuery) -> list[ProfileBudget]:
    return query.apply(store.list())


class ProfileBudgetFactor(Protocol):
    """One step of the profile budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileBudget, value: float) -> float: ...


@dataclass
class CapProfileBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameProfileBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ProfileBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingProfileBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedProfileBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumProfileBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ProfileBudgetEngine:
    """Runs the profile budget steps in order and keeps a trace of each."""

    steps: list[ProfileBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ProfileBudget) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ProfileBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_profile_budget_engine(flags: Registry) -> ProfileBudgetEngine:
    return ProfileBudgetEngine(
        steps=[CapProfileBudgetAdjuster(cap=42180.0), NameProfileBudgetAdjuster(factors={"north": 1.08}), RoundingProfileBudgetAdjuster(step=0.5), FlaggedProfileBudgetAdjuster(flags=flags, flag="profile-budget-regional", percent=-7.2), MinimumProfileBudgetAdjuster(minimum=35.6)],
        trace=[],
        floor=4.0,
        ceiling=43429.7,
    )


@dataclass
class ProfileBudgetView:
    """How screens and exports show a profile budget."""

    code: str
    name_text: str
    timezone: str
    contact_email: str
    maximum: str
    duration_minutes: str
    limit: str
    ends_at_text: str
    rate_text: str
    ratio: str
    status_label: str


def to_profile_budget_view(item: ProfileBudget) -> ProfileBudgetView:
    return ProfileBudgetView(
        code=item.code,
        name_text=item.name,
        timezone=item.timezone,
        contact_email=item.contact_email,
        maximum=format(item.maximum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        limit=str(item.limit),
        ends_at_text=str(item.ends_at),
        rate_text=format(item.rate, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_profile_budget_views(items: list[ProfileBudget]) -> list[ProfileBudgetView]:
    views: list[ProfileBudgetView] = []
    for item in items:
        views.append(to_profile_budget_view(item))
    return views


def sum_profile_budget_view(view: ProfileBudgetView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_limit = int(view.limit)
    return parsed_maximum + float(parsed_duration_minutes) + float(parsed_limit)


@dataclass
class ProfileBudgetReport:
    """Totals of profile budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_profile_budget_report(title: str, items: list[ProfileBudget], clock: Clock) -> ProfileBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ProfileBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileBudgetDesk:
    """Moves profile budgets through their life cycle and keeps a journal of what it did."""

    store: ProfileBudgetStore
    validator: ProfileBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ProfileBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile budget {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_profile_budget_desk(store: ProfileBudgetStore, clock: Clock, flags: Registry) -> ProfileBudgetDesk:
    return ProfileBudgetDesk(
        store=store,
        validator=default_profile_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_budget_engine(flags),
    )


def classify_profile_budget(score: float) -> str:
    """Names the band a profile budget score falls in."""
    if score < 18.4:
        return "minimal"
    if score < 41.7:
        return "low"
    return "elevated"


def merge_profile_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
