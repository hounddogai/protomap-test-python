"""Seasonal purpose groups: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_forecast.consent_window import consent_window_bucket
from acme_data.domains.governance.consent.consent_forecast.default_consent_forecast import DefaultConsentForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalPurposeGroupStatus(StrEnum):
    """Where a seasonal purpose group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalPurposeGroup:
    """A seasonal purpose group as the purpose team keeps it."""

    code: str
    title: str
    ends_at: int
    attributes: dict[str, str]
    summary: str
    score: float
    created_at: int
    ratio: float
    dataset_id: str
    status: SeasonalPurposeGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPurposeGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPurposeGroupStatus) -> bool:
        match self.status:
            case SeasonalPurposeGroupStatus.DRAFT:
                return next_ == SeasonalPurposeGroupStatus.ACTIVE or next_ == SeasonalPurposeGroupStatus.SUSPENDED
            case SeasonalPurposeGroupStatus.PENDING:
                return next_ == SeasonalPurposeGroupStatus.ACTIVE
            case SeasonalPurposeGroupStatus.ACTIVE:
                match next_:
                    case SeasonalPurposeGroupStatus.CLOSED:
                        return True
                return False
            case SeasonalPurposeGroupStatus.SUSPENDED:
                match next_:
                    case SeasonalPurposeGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalPurposeGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal purpose group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.score - self.ratio, 2)

    def copy(self) -> SeasonalPurposeGroup:
        return SeasonalPurposeGroup(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            attributes=self.attributes,
            summary=self.summary,
            score=self.score,
            created_at=self.created_at,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_purpose_group(code: str, title: str) -> SeasonalPurposeGroup:
    """Starts a seasonal purpose group in status draft."""
    return SeasonalPurposeGroup(
        code=code,
        title=title,
        ends_at=0,
        attributes={},
        summary="",
        score=0.0,
        created_at=0,
        ratio=0.0,
        dataset_id="",
        status=SeasonalPurposeGroupStatus.DRAFT,
    )


class SeasonalPurposeGroupRule(Protocol):
    """A rule a seasonal purpose group must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPurposeGroup) -> list[str]: ...


@dataclass
class SeasonalPurposeGroupRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalPurposeGroup) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalPurposeGroupRequiredTitleRule:
    message: str

    def check(self, item: SeasonalPurposeGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPurposeGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalPurposeGroup) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalPurposeGroupValidator:
    """Runs every rule of a seasonal purpose group."""

    rules: list[SeasonalPurposeGroupRule]

    def validate(self, item: SeasonalPurposeGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalPurposeGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPurposeGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_purpose_group_validator() -> SeasonalPurposeGroupValidator:
    return SeasonalPurposeGroupValidator(
        rules=[SeasonalPurposeGroupRatioRangeRule(min=3.6, max=2053.7), SeasonalPurposeGroupRequiredTitleRule(message="seasonal purpose group needs this field"), SeasonalPurposeGroupEndsAtRangeRule(min=120, max=1000)],
    )


class SeasonalPurposeGroupStore(Protocol):
    """Keeps seasonal purpose groups by code."""

    def find(self, code: str) -> SeasonalPurposeGroup | None: ...

    def save(self, item: SeasonalPurposeGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPurposeGroup]: ...


@dataclass
class MemorySeasonalPurposeGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPurposeGroup]
    order: list[str]

    def find(self, code: str) -> SeasonalPurposeGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPurposeGroup) -> None:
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

    def list(self) -> list[SeasonalPurposeGroup]:
        out: list[SeasonalPurposeGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_purpose_group_store() -> SeasonalPurposeGroupStore:
    return MemorySeasonalPurposeGroupStore(items={}, order=[])


@dataclass
class CachedSeasonalPurposeGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPurposeGroupStore
    entries: dict[str, SeasonalPurposeGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPurposeGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPurposeGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPurposeGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPurposeGroup]:
        return self.inner.list()


def new_cached_seasonal_purpose_group_store(
    inner: MemorySeasonalPurposeGroupStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPurposeGroupStore:
    return CachedSeasonalPurposeGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPurposeGroupQuery:
    """Selects seasonal purpose groups. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPurposeGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPurposeGroup]) -> list[SeasonalPurposeGroup]:
        matched: list[SeasonalPurposeGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_purpose_groups(
    store: SeasonalPurposeGroupStore,
    query: SeasonalPurposeGroupQuery,
) -> list[SeasonalPurposeGroup]:
    return query.apply(store.list())


class SeasonalPurposeGroupStep(Protocol):
    """One step of the seasonal purpose group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalPurposeGroup, value: float) -> float: ...


@dataclass
class FlaggedSeasonalPurposeGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalPurposeGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalPurposeGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalPurposeGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalPurposeGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalPurposeGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalPurposeGroupScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalPurposeGroup, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class SeasonalPurposeGroupEngine:
    """Runs the seasonal purpose group steps in order and keeps a trace of each."""

    steps: list[SeasonalPurposeGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalPurposeGroup) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[SeasonalPurposeGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_purpose_group_engine(flags: Registry) -> SeasonalPurposeGroupEngine:
    return SeasonalPurposeGroupEngine(
        steps=[FlaggedSeasonalPurposeGroupAdjuster(flags=flags, flag="seasonal-purpose-group-regional", percent=-9.3), CapSeasonalPurposeGroupAdjuster(cap=34567.0), MinimumSeasonalPurposeGroupAdjuster(minimum=1.1), SeasonalPurposeGroupScoreOffsetAdjuster(weight=0.59)],
        trace=[],
        floor=2.8,
        ceiling=67783.5,
    )


@dataclass
class SeasonalPurposeGroupManager:
    """Moves seasonal purpose groups through their life cycle and keeps a journal of what it did."""

    store: SeasonalPurposeGroupStore
    validator: SeasonalPurposeGroupValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalPurposeGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose group {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalPurposeGroupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalPurposeGroupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose group {code} not found")
        result = self.engine.compute(item)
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


def new_seasonal_purpose_group_manager(
    store: SeasonalPurposeGroupStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalPurposeGroupManager:
    return SeasonalPurposeGroupManager(
        store=store,
        validator=default_seasonal_purpose_group_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_purpose_group_engine(flags),
    )


def seasonal_purpose_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_seasonal_purpose_group_code(code: str) -> str:
    """Puts a seasonal purpose group code in its canonical SPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPG-"):
        return clean
    return f"SPG-{clean.replace(' ', '-')}"


def probe_seasonal_purpose_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-purpose-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_purpose_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_default_consent_forecasts_for_group(items: list[DefaultConsentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_seasonal_purpose_groups_from_forecast(items: list[DefaultConsentForecast]) -> list[SeasonalPurposeGroup]:
    out: list[SeasonalPurposeGroup] = []
    for item in items:
        derived = new_seasonal_purpose_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_seasonal_purpose_group(item: SeasonalPurposeGroup) -> str:
    return consent_window_bucket(item.projected_load())
