"""Default export preferences: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultExportPreferenceStatus(StrEnum):
    """Where a default export preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultExportPreference:
    """A default export preference. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    owner_team: str
    reviewer: str
    description: str
    title: str
    freshness_hours: int
    segment: str
    partition: str
    status: DefaultExportPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportPreferenceStatus) -> bool:
        match self.status:
            case DefaultExportPreferenceStatus.CREATED:
                return next_ == DefaultExportPreferenceStatus.VALIDATED or next_ == DefaultExportPreferenceStatus.PUBLISHED
            case DefaultExportPreferenceStatus.VALIDATED:
                return next_ == DefaultExportPreferenceStatus.PUBLISHED or next_ == DefaultExportPreferenceStatus.RETIRED
            case DefaultExportPreferenceStatus.PUBLISHED:
                return next_ == DefaultExportPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: DefaultExportPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'default export preference'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.expires_at) + float(self.freshness_hours), 2)

    def copy(self) -> DefaultExportPreference:
        return DefaultExportPreference(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            owner_team=self.owner_team,
            reviewer=self.reviewer,
            description=self.description,
            title=self.title,
            freshness_hours=self.freshness_hours,
            segment=self.segment,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_export_preference(code: str, name: str) -> DefaultExportPreference:
    """Starts a default export preference in status created."""
    return DefaultExportPreference(
        code=code,
        name=name,
        expires_at=0,
        owner_team="",
        reviewer="",
        description="",
        title="",
        freshness_hours=0,
        segment="",
        partition="",
        status=DefaultExportPreferenceStatus.CREATED,
    )


class DefaultExportPreferenceRule(Protocol):
    """A rule a default export preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportPreference) -> list[str]: ...


@dataclass
class DefaultExportPreferenceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DefaultExportPreference) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportPreferenceRequiredNameRule:
    message: str

    def check(self, item: DefaultExportPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportPreferenceAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: DefaultExportPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is blocked"]
        return []


@dataclass
class DefaultExportPreferenceValidator:
    """Runs every rule of a default export preference."""

    rules: list[DefaultExportPreferenceRule]

    def validate(self, item: DefaultExportPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultExportPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_preference_validator() -> DefaultExportPreferenceValidator:
    return DefaultExportPreferenceValidator(
        rules=[DefaultExportPreferenceOwnerTeamLengthRule(max_length=3600), DefaultExportPreferenceRequiredNameRule(message="default export preference needs an entry"), DefaultExportPreferenceAllowedOwnerTeamRule(allowed=["lenient", "fallback", "regional"])],
    )


class DefaultExportPreferenceStore(Protocol):
    """Keeps default export preferences by code."""

    def find(self, code: str) -> DefaultExportPreference | None: ...

    def save(self, item: DefaultExportPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExportPreference]: ...


@dataclass
class MemoryDefaultExportPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExportPreference]
    order: list[str]

    def find(self, code: str) -> DefaultExportPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExportPreference) -> None:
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

    def list(self) -> list[DefaultExportPreference]:
        out: list[DefaultExportPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_export_preference_store() -> DefaultExportPreferenceStore:
    return MemoryDefaultExportPreferenceStore(items={}, order=[])


@dataclass
class CachedDefaultExportPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExportPreferenceStore
    entries: dict[str, DefaultExportPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExportPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExportPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExportPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExportPreference]:
        return self.inner.list()


def new_cached_default_export_preference_store(
    inner: MemoryDefaultExportPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DefaultExportPreferenceStore:
    return CachedDefaultExportPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExportPreferenceQuery:
    """Selects default export preferences. Empty fields match all."""

    owner_team: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExportPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExportPreference]) -> list[DefaultExportPreference]:
        matched: list[DefaultExportPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_export_preferences(
    store: DefaultExportPreferenceStore,
    query: DefaultExportPreferenceQuery,
) -> list[DefaultExportPreference]:
    return query.apply(store.list())


class DefaultExportPreferenceStep(Protocol):
    """One step of the default export preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExportPreference, value: float) -> float: ...


@dataclass
class MinimumDefaultExportPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultExportPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamDefaultExportPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DefaultExportPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultExportPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultExportPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultExportPreferenceEngine:
    """Runs the default export preference steps in order and keeps a trace of each."""

    steps: list[DefaultExportPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultExportPreference) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExportPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_export_preference_engine() -> DefaultExportPreferenceEngine:
    return DefaultExportPreferenceEngine(
        steps=[MinimumDefaultExportPreferenceAdjuster(minimum=32.1), OwnerTeamDefaultExportPreferenceAdjuster(factors={"retail": 1.17, "south": 0.71}), RoundingDefaultExportPreferenceAdjuster(step=1.0)],
        trace=[],
        floor=4.8,
        ceiling=36698.2,
    )


@dataclass
class DefaultExportPreferenceView:
    """How screens and exports show a default export preference."""

    code: str
    name: str
    expires_at: str
    owner_team: str
    reviewer: str
    description_text: str
    title_text: str
    freshness_hours: str
    segment: str
    partition_text: str
    status_label: str


def to_default_export_preference_view(item: DefaultExportPreference) -> DefaultExportPreferenceView:
    return DefaultExportPreferenceView(
        code=item.code,
        name=item.name,
        expires_at=str(item.expires_at),
        owner_team=truncate(item.owner_team, 64),
        reviewer=item.reviewer,
        description_text=truncate(item.description, 64),
        title_text=truncate(item.title, 64),
        freshness_hours=str(item.freshness_hours),
        segment=item.segment,
        partition_text=truncate(item.partition, 40),
        status_label=f"{item.status}".upper(),
    )


def to_default_export_preference_views(items: list[DefaultExportPreference]) -> list[DefaultExportPreferenceView]:
    views: list[DefaultExportPreferenceView] = []
    for item in items:
        views.append(to_default_export_preference_view(item))
    return views


def sum_default_export_preference_view(view: DefaultExportPreferenceView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_expires_at) + float(parsed_freshness_hours)


@dataclass
class DefaultExportPreferenceDesk:
    """Moves default export preferences through their life cycle and keeps a journal of what it did."""

    store: DefaultExportPreferenceStore
    validator: DefaultExportPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: DefaultExportPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExportPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExportPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export preference {code} not found")
        result = self.engine.price(item)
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


def new_default_export_preference_desk(
    store: DefaultExportPreferenceStore,
    clock: Clock,
) -> DefaultExportPreferenceDesk:
    return DefaultExportPreferenceDesk(
        store=store,
        validator=default_default_export_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_default_export_preference_engine(),
    )


def classify_default_export_preference(score: float) -> str:
    """Names the band a default export preference score falls in."""
    if score < 5.5:
        return "critical"
    if score < 34.8:
        return "watch"
    if score < 59.3:
        return "medium"
    if score < 88.9:
        return "minimal"
    return "low"


def normalize_default_export_preference_code(code: str) -> str:
    """Puts a default export preference code in its canonical DEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DEP-"):
        return clean
    return f"DEP-{clean.replace(' ', '-')}"


def probe_default_export_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-export-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_export_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16592.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16592.0:
            break
        spent += amount
        accepted += 1
    return accepted
