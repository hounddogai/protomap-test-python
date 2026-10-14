"""Fallback certification preferences: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.estimate.fallback_domain_mapping import classify_fallback_domain_mapping
from acme_data.domains.catalogops.domain.estimate.pending_domain_estimate import PendingDomainEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackCertificationPreferenceStatus(StrEnum):
    """Where a fallback certification preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackCertificationPreference:
    """One fallback certification preference, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    created_at: int
    archived: bool
    approved: bool
    watermark: int
    owner_team: str
    status: FallbackCertificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCertificationPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackCertificationPreferenceStatus) -> bool:
        match self.status:
            case FallbackCertificationPreferenceStatus.DRAFT:
                return next_ == FallbackCertificationPreferenceStatus.PENDING or next_ == FallbackCertificationPreferenceStatus.SUSPENDED
            case FallbackCertificationPreferenceStatus.PENDING:
                return next_ == FallbackCertificationPreferenceStatus.ACTIVE or next_ == FallbackCertificationPreferenceStatus.SUSPENDED
            case FallbackCertificationPreferenceStatus.ACTIVE:
                return next_ == FallbackCertificationPreferenceStatus.SUSPENDED or next_ == FallbackCertificationPreferenceStatus.CLOSED
            case FallbackCertificationPreferenceStatus.SUSPENDED:
                match next_:
                    case FallbackCertificationPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCertificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback certification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback certification preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.watermark) * float(self.created_at), 2)

    def copy(self) -> FallbackCertificationPreference:
        return FallbackCertificationPreference(
            code=self.code,
            name=self.name,
            tags=self.tags,
            created_at=self.created_at,
            archived=self.archived,
            approved=self.approved,
            watermark=self.watermark,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_certification_preference(code: str, name: str) -> FallbackCertificationPreference:
    """Starts a fallback certification preference in status draft."""
    return FallbackCertificationPreference(
        code=code,
        name=name,
        tags=[],
        created_at=0,
        archived=False,
        approved=False,
        watermark=0,
        owner_team="",
        status=FallbackCertificationPreferenceStatus.DRAFT,
    )


class FallbackCertificationPreferenceRule(Protocol):
    """A rule a fallback certification preference must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCertificationPreference) -> list[str]: ...


@dataclass
class FallbackCertificationPreferenceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: FallbackCertificationPreference) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCertificationPreferenceAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: FallbackCertificationPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is duplicated"]
        return []


@dataclass
class FallbackCertificationPreferenceNameLengthRule:
    max_length: int

    def check(self, item: FallbackCertificationPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCertificationPreferenceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCertificationPreference) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class FallbackCertificationPreferenceRequiredNameRule:
    message: str

    def check(self, item: FallbackCertificationPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCertificationPreferenceCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCertificationPreference) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FallbackCertificationPreferenceValidator:
    """Runs every rule of a fallback certification preference."""

    rules: list[FallbackCertificationPreferenceRule]

    def validate(self, item: FallbackCertificationPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCertificationPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCertificationPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_certification_preference_validator() -> FallbackCertificationPreferenceValidator:
    return FallbackCertificationPreferenceValidator(
        rules=[FallbackCertificationPreferenceOwnerTeamLengthRule(max_length=80), FallbackCertificationPreferenceAllowedOwnerTeamRule(allowed=["pending", "seasonal", "rolling"]), FallbackCertificationPreferenceNameLengthRule(max_length=3600), FallbackCertificationPreferenceWatermarkRangeRule(min=64, max=86400), FallbackCertificationPreferenceRequiredNameRule(message="fallback certification preference needs a value"), FallbackCertificationPreferenceCreatedAtRangeRule(min=120, max=3600)],
    )


class FallbackCertificationPreferenceStore(Protocol):
    """Keeps fallback certification preferences by code."""

    def find(self, code: str) -> FallbackCertificationPreference | None: ...

    def save(self, item: FallbackCertificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCertificationPreference]: ...


@dataclass
class MemoryFallbackCertificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCertificationPreference]
    order: list[str]

    def find(self, code: str) -> FallbackCertificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCertificationPreference) -> None:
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

    def list(self) -> list[FallbackCertificationPreference]:
        out: list[FallbackCertificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_certification_preference_store() -> FallbackCertificationPreferenceStore:
    return MemoryFallbackCertificationPreferenceStore(items={}, order=[])


@dataclass
class CachedFallbackCertificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCertificationPreferenceStore
    entries: dict[str, FallbackCertificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCertificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCertificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCertificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCertificationPreference]:
        return self.inner.list()


def new_cached_fallback_certification_preference_store(
    inner: MemoryFallbackCertificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FallbackCertificationPreferenceStore:
    return CachedFallbackCertificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCertificationPreferenceQuery:
    """Selects fallback certification preferences. Empty fields match all."""

    owner_team: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCertificationPreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCertificationPreference]) -> list[FallbackCertificationPreference]:
        matched: list[FallbackCertificationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_certification_preferences(
    store: FallbackCertificationPreferenceStore,
    query: FallbackCertificationPreferenceQuery,
) -> list[FallbackCertificationPreference]:
    return query.apply(store.list())


class FallbackCertificationPreferenceAdjuster(Protocol):
    """One step of the fallback certification preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCertificationPreference, value: float) -> float: ...


@dataclass
class FallbackCertificationPreferenceWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: FallbackCertificationPreference, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentFallbackCertificationPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackCertificationPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackCertificationPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCertificationPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackCertificationPreferenceEngine:
    """Runs the fallback certification preference steps in order and keeps a trace of each."""

    steps: list[FallbackCertificationPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackCertificationPreference) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackCertificationPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_certification_preference_engine() -> FallbackCertificationPreferenceEngine:
    return FallbackCertificationPreferenceEngine(
        steps=[FallbackCertificationPreferenceWatermarkOffsetAdjuster(weight=1.07), PercentFallbackCertificationPreferenceAdjuster(percent=21.3), TieredFallbackCertificationPreferenceAdjuster(bounds=[2223.0, 9400.0, 9588.0], rates=[0.85, 1.07, 0.97])],
        trace=[],
        floor=2.4,
        ceiling=11892.9,
    )


@dataclass
class FallbackCertificationPreferenceView:
    """How screens and exports show a fallback certification preference."""

    code: str
    name: str
    created_at_text: str
    archived: str
    approved: str
    watermark: str
    owner_team_text: str
    status_label: str


def to_fallback_certification_preference_view(
    item: FallbackCertificationPreference,
) -> FallbackCertificationPreferenceView:
    return FallbackCertificationPreferenceView(
        code=item.code,
        name=item.name,
        created_at_text=str(item.created_at),
        archived=f"{item.archived}",
        approved=f"{item.approved}",
        watermark=str(item.watermark),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_certification_preference_views(
    items: list[FallbackCertificationPreference],
) -> list[FallbackCertificationPreferenceView]:
    views: list[FallbackCertificationPreferenceView] = []
    for item in items:
        views.append(to_fallback_certification_preference_view(item))
    return views


def sum_fallback_certification_preference_view(view: FallbackCertificationPreferenceView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_created_at) + float(parsed_watermark)


@dataclass
class FallbackCertificationPreferenceDesk:
    """Moves fallback certification preferences through their life cycle and keeps a journal of what it did."""

    store: FallbackCertificationPreferenceStore
    validator: FallbackCertificationPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: FallbackCertificationPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCertificationPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCertificationPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback certification preference {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_certification_preference_desk(
    store: FallbackCertificationPreferenceStore,
    clock: Clock,
) -> FallbackCertificationPreferenceDesk:
    return FallbackCertificationPreferenceDesk(
        store=store,
        validator=default_fallback_certification_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_certification_preference_engine(),
    )


def fallback_certification_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66915.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66915.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_fallback_certification_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_certification_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-certification-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_domain_estimates_for_preference(items: list[PendingDomainEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_fallback_certification_preferences_from_estimate(
    items: list[PendingDomainEstimate],
) -> list[FallbackCertificationPreference]:
    out: list[FallbackCertificationPreference] = []
    for item in items:
        derived = new_fallback_certification_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_fallback_certification_preference(item: FallbackCertificationPreference) -> str:
    return classify_fallback_domain_mapping(item.adjusted_volume())
