"""Strict profile preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictProfilePreferenceStatus(StrEnum):
    """Where a strict profile preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictProfilePreference:
    """A strict profile preference as the profile team keeps it."""

    code: str
    name: str
    attempts: int
    ratio: float
    amount: float
    title: str
    version: int
    status: StrictProfilePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictProfilePreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictProfilePreferenceStatus) -> bool:
        match self.status:
            case StrictProfilePreferenceStatus.CREATED:
                match next_:
                    case StrictProfilePreferenceStatus.RETIRED:
                        return True
                return False
            case StrictProfilePreferenceStatus.VALIDATED:
                return next_ == StrictProfilePreferenceStatus.PUBLISHED or next_ == StrictProfilePreferenceStatus.RETIRED
            case StrictProfilePreferenceStatus.PUBLISHED:
                return next_ == StrictProfilePreferenceStatus.RETIRED
        return False

    def move_to(self, next_: StrictProfilePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict profile preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.attempts) - self.amount, 2)

    def copy(self) -> StrictProfilePreference:
        return StrictProfilePreference(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            ratio=self.ratio,
            amount=self.amount,
            title=self.title,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_profile_preference(code: str, name: str) -> StrictProfilePreference:
    """Starts a strict profile preference in status created."""
    return StrictProfilePreference(
        code=code,
        name=name,
        attempts=0,
        ratio=0.0,
        amount=0.0,
        title="",
        version=0,
        status=StrictProfilePreferenceStatus.CREATED,
    )


class StrictProfilePreferenceRule(Protocol):
    """A rule a strict profile preference must pass. Check returns its problems, or none."""

    def check(self, item: StrictProfilePreference) -> list[str]: ...


@dataclass
class StrictProfilePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: StrictProfilePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictProfilePreferenceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictProfilePreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class StrictProfilePreferenceVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictProfilePreference) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class StrictProfilePreferenceValidator:
    """Runs every rule of a strict profile preference."""

    rules: list[StrictProfilePreferenceRule]

    def validate(self, item: StrictProfilePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictProfilePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictProfilePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_profile_preference_validator() -> StrictProfilePreferenceValidator:
    return StrictProfilePreferenceValidator(
        rules=[StrictProfilePreferenceCodePrefixRule(prefix="X"), StrictProfilePreferenceAllowedTitleRule(allowed=[]), StrictProfilePreferenceVersionRangeRule(min=255, max=1000)],
    )


class StrictProfilePreferenceStore(Protocol):
    """Keeps strict profile preferences by code."""

    def find(self, code: str) -> StrictProfilePreference | None: ...

    def save(self, item: StrictProfilePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictProfilePreference]: ...


@dataclass
class MemoryStrictProfilePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictProfilePreference]
    order: list[str]

    def find(self, code: str) -> StrictProfilePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictProfilePreference) -> None:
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

    def list(self) -> list[StrictProfilePreference]:
        out: list[StrictProfilePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_profile_preference_store() -> StrictProfilePreferenceStore:
    return MemoryStrictProfilePreferenceStore(items={}, order=[])


@dataclass
class CachedStrictProfilePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictProfilePreferenceStore
    entries: dict[str, StrictProfilePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictProfilePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictProfilePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictProfilePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictProfilePreference]:
        return self.inner.list()


def new_cached_strict_profile_preference_store(
    inner: MemoryStrictProfilePreferenceStore,
    ttl: int,
    clock: Clock,
) -> StrictProfilePreferenceStore:
    return CachedStrictProfilePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictProfilePreferenceQuery:
    """Selects strict profile preferences. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictProfilePreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictProfilePreference]) -> list[StrictProfilePreference]:
        matched: list[StrictProfilePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_profile_preferences(
    store: StrictProfilePreferenceStore,
    query: StrictProfilePreferenceQuery,
) -> list[StrictProfilePreference]:
    return query.apply(store.list())


class StrictProfilePreferenceAdjuster(Protocol):
    """One step of the strict profile preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictProfilePreference, value: float) -> float: ...


@dataclass
class MinimumStrictProfilePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictProfilePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictProfilePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictProfilePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictProfilePreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictProfilePreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictProfilePreferenceEngine:
    """Runs the strict profile preference steps in order and keeps a trace of each."""

    steps: list[StrictProfilePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictProfilePreference) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictProfilePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_profile_preference_engine() -> StrictProfilePreferenceEngine:
    return StrictProfilePreferenceEngine(
        steps=[MinimumStrictProfilePreferenceAdjuster(minimum=30.6), PercentStrictProfilePreferenceAdjuster(percent=8.1), TieredStrictProfilePreferenceAdjuster(bounds=[2064.0, 6880.0, 7583.0, 9568.0], rates=[1.02, 1.19, 0.83, 1.12])],
        trace=[],
        floor=0.9,
        ceiling=96675.8,
    )


@dataclass
class StrictProfilePreferenceView:
    """How screens and exports show a strict profile preference."""

    code: str
    name: str
    attempts: str
    ratio: str
    amount_text: str
    title: str
    version: str
    status_label: str


def to_strict_profile_preference_view(item: StrictProfilePreference) -> StrictProfilePreferenceView:
    return StrictProfilePreferenceView(
        code=truncate(item.code, 64),
        name=item.name,
        attempts=str(item.attempts),
        ratio=format(item.ratio, ".2f"),
        amount_text=format(item.amount, ".2f"),
        title=truncate(item.title, 64),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_strict_profile_preference_views(items: list[StrictProfilePreference]) -> list[StrictProfilePreferenceView]:
    views: list[StrictProfilePreferenceView] = []
    for item in items:
        views.append(to_strict_profile_preference_view(item))
    return views


def sum_strict_profile_preference_view(view: StrictProfilePreferenceView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_ratio = float(view.ratio)
    parsed_amount = float(view.amount_text)
    return float(parsed_attempts) + parsed_ratio + parsed_amount


@dataclass
class StrictProfilePreferenceReport:
    """Totals of strict profile preferences by name."""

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


def build_strict_profile_preference_report(
    title: str,
    items: list[StrictProfilePreference],
    clock: Clock,
) -> StrictProfilePreferenceReport:
    groups: dict[str, list[StrictProfilePreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictProfilePreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return StrictProfilePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictProfilePreferenceManager:
    """Moves strict profile preferences through their life cycle and keeps a journal of what it did."""

    store: StrictProfilePreferenceStore
    validator: StrictProfilePreferenceValidator
    clock: Clock
    journal: list[str]
    engine: StrictProfilePreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict profile preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictProfilePreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict profile preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictProfilePreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict profile preference {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_profile_preference_manager(
    store: StrictProfilePreferenceStore,
    clock: Clock,
) -> StrictProfilePreferenceManager:
    return StrictProfilePreferenceManager(
        store=store,
        validator=default_strict_profile_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_profile_preference_engine(),
    )


def strict_profile_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_strict_profile_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_profile_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9387.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9387.0:
            break
        spent += amount
        accepted += 1
    return accepted
