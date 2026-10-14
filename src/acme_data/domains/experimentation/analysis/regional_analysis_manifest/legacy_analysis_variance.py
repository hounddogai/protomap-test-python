"""Legacy analysis variances: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyAnalysisVarianceStatus(StrEnum):
    """Where a legacy analysis variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyAnalysisVariance:
    """A legacy analysis variance as the analysis team keeps it."""

    code: str
    title: str
    budget: float
    watermark: int
    drift: float
    owner_team: str
    description: str
    status: LegacyAnalysisVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAnalysisVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyAnalysisVarianceStatus) -> bool:
        match self.status:
            case LegacyAnalysisVarianceStatus.PLANNED:
                match next_:
                    case LegacyAnalysisVarianceStatus.SCHEDULED | LegacyAnalysisVarianceStatus.COMPLETED:
                        return True
                return False
            case LegacyAnalysisVarianceStatus.SCHEDULED:
                return next_ == LegacyAnalysisVarianceStatus.IN_PROGRESS or next_ == LegacyAnalysisVarianceStatus.CANCELLED
            case LegacyAnalysisVarianceStatus.IN_PROGRESS:
                return next_ == LegacyAnalysisVarianceStatus.COMPLETED or next_ == LegacyAnalysisVarianceStatus.CANCELLED
            case LegacyAnalysisVarianceStatus.COMPLETED:
                return next_ == LegacyAnalysisVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyAnalysisVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy analysis variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.watermark) + self.drift, 2)

    def copy(self) -> LegacyAnalysisVariance:
        return LegacyAnalysisVariance(
            code=self.code,
            title=self.title,
            budget=self.budget,
            watermark=self.watermark,
            drift=self.drift,
            owner_team=self.owner_team,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_analysis_variance(code: str, title: str) -> LegacyAnalysisVariance:
    """Starts a legacy analysis variance in status planned."""
    return LegacyAnalysisVariance(
        code=code,
        title=title,
        budget=0.0,
        watermark=0,
        drift=0.0,
        owner_team="",
        description="",
        status=LegacyAnalysisVarianceStatus.PLANNED,
    )


class LegacyAnalysisVarianceRule(Protocol):
    """A rule a legacy analysis variance must pass. Check returns its problems, or none."""

    def check(self, item: LegacyAnalysisVariance) -> list[str]: ...


@dataclass
class LegacyAnalysisVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LegacyAnalysisVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyAnalysisVarianceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LegacyAnalysisVariance) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyAnalysisVarianceRequiredOwnerTeamRule:
    message: str

    def check(self, item: LegacyAnalysisVariance) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyAnalysisVarianceDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyAnalysisVariance) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyAnalysisVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyAnalysisVariance) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyAnalysisVarianceValidator:
    """Runs every rule of a legacy analysis variance."""

    rules: list[LegacyAnalysisVarianceRule]

    def validate(self, item: LegacyAnalysisVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyAnalysisVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyAnalysisVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_analysis_variance_validator() -> LegacyAnalysisVarianceValidator:
    return LegacyAnalysisVarianceValidator(
        rules=[LegacyAnalysisVarianceCodePrefixRule(prefix="Q"), LegacyAnalysisVarianceWatermarkRangeRule(min=80, max=1000), LegacyAnalysisVarianceRequiredOwnerTeamRule(message="legacy analysis variance needs an entry"), LegacyAnalysisVarianceDescriptionLengthRule(max_length=120), LegacyAnalysisVarianceDriftRangeRule(min=8.1, max=3764.6)],
    )


class LegacyAnalysisVarianceStore(Protocol):
    """Keeps legacy analysis variances by code."""

    def find(self, code: str) -> LegacyAnalysisVariance | None: ...

    def save(self, item: LegacyAnalysisVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyAnalysisVariance]: ...


@dataclass
class MemoryLegacyAnalysisVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyAnalysisVariance]
    order: list[str]

    def find(self, code: str) -> LegacyAnalysisVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyAnalysisVariance) -> None:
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

    def list(self) -> list[LegacyAnalysisVariance]:
        out: list[LegacyAnalysisVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_analysis_variance_store() -> LegacyAnalysisVarianceStore:
    return MemoryLegacyAnalysisVarianceStore(items={}, order=[])


@dataclass
class CachedLegacyAnalysisVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyAnalysisVarianceStore
    entries: dict[str, LegacyAnalysisVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyAnalysisVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyAnalysisVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyAnalysisVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyAnalysisVariance]:
        return self.inner.list()


def new_cached_legacy_analysis_variance_store(
    inner: MemoryLegacyAnalysisVarianceStore,
    ttl: int,
    clock: Clock,
) -> LegacyAnalysisVarianceStore:
    return CachedLegacyAnalysisVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyAnalysisVarianceQuery:
    """Selects legacy analysis variances. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyAnalysisVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyAnalysisVariance]) -> list[LegacyAnalysisVariance]:
        matched: list[LegacyAnalysisVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_analysis_variances(
    store: LegacyAnalysisVarianceStore,
    query: LegacyAnalysisVarianceQuery,
) -> list[LegacyAnalysisVariance]:
    return query.apply(store.list())


@dataclass
class LegacyAnalysisVarianceCoordinator:
    """Moves legacy analysis variances through their life cycle and keeps a journal of what it did."""

    store: LegacyAnalysisVarianceStore
    validator: LegacyAnalysisVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy analysis variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyAnalysisVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy analysis variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyAnalysisVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_legacy_analysis_variance_coordinator(
    store: LegacyAnalysisVarianceStore,
    clock: Clock,
) -> LegacyAnalysisVarianceCoordinator:
    return LegacyAnalysisVarianceCoordinator(
        store=store,
        validator=default_legacy_analysis_variance_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_analysis_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-analysis-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_analysis_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_analysis_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
