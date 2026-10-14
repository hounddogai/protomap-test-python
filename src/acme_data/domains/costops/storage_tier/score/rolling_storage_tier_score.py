"""Rolling storage tier scores: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollingStorageTierScoreStatus(StrEnum):
    """Where a rolling storage tier score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingStorageTierScore:
    """The record of a rolling storage tier score and its current status."""

    code: str
    title: str
    owner_team: str
    job_id: str
    attempts: int
    revision: int
    drift: float
    status: RollingStorageTierScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStorageTierScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingStorageTierScoreStatus) -> bool:
        match self.status:
            case RollingStorageTierScoreStatus.REQUESTED:
                return next_ == RollingStorageTierScoreStatus.GRANTED or next_ == RollingStorageTierScoreStatus.REVOKED
            case RollingStorageTierScoreStatus.GRANTED:
                return next_ == RollingStorageTierScoreStatus.EXPIRED
            case RollingStorageTierScoreStatus.REVOKED:
                match next_:
                    case RollingStorageTierScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingStorageTierScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling storage tier score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_volume(self) -> float:
        return round(float(self.revision) - self.drift, 2)

    def copy(self) -> RollingStorageTierScore:
        return RollingStorageTierScore(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            job_id=self.job_id,
            attempts=self.attempts,
            revision=self.revision,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_storage_tier_score(code: str, title: str) -> RollingStorageTierScore:
    """Starts a rolling storage tier score in status requested."""
    return RollingStorageTierScore(
        code=code,
        title=title,
        owner_team="",
        job_id="",
        attempts=0,
        revision=0,
        drift=0.0,
        status=RollingStorageTierScoreStatus.REQUESTED,
    )


class RollingStorageTierScoreRule(Protocol):
    """A rule a rolling storage tier score must pass. Check returns its problems, or none."""

    def check(self, item: RollingStorageTierScore) -> list[str]: ...


@dataclass
class RollingStorageTierScoreRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingStorageTierScore) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStorageTierScoreRequiredJobIdRule:
    message: str

    def check(self, item: RollingStorageTierScore) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStorageTierScoreRevisionRangeRule:
    min: int
    max: int

    def check(self, item: RollingStorageTierScore) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStorageTierScoreAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingStorageTierScore) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RollingStorageTierScoreOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingStorageTierScore) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStorageTierScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingStorageTierScore) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStorageTierScoreValidator:
    """Runs every rule of a rolling storage tier score."""

    rules: list[RollingStorageTierScoreRule]

    def validate(self, item: RollingStorageTierScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStorageTierScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStorageTierScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_storage_tier_score_validator() -> RollingStorageTierScoreValidator:
    return RollingStorageTierScoreValidator(
        rules=[RollingStorageTierScoreRequiredOwnerTeamRule(message="rolling storage tier score needs this field"), RollingStorageTierScoreRequiredJobIdRule(message="rolling storage tier score needs this field"), RollingStorageTierScoreRevisionRangeRule(min=64, max=86400), RollingStorageTierScoreAttemptsRangeRule(min=80, max=120), RollingStorageTierScoreOwnerTeamLengthRule(max_length=80), RollingStorageTierScoreDriftRangeRule(min=4.3, max=4584.6)],
    )


class RollingStorageTierScoreStore(Protocol):
    """Keeps rolling storage tier scores by code."""

    def find(self, code: str) -> RollingStorageTierScore | None: ...

    def save(self, item: RollingStorageTierScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStorageTierScore]: ...


@dataclass
class MemoryRollingStorageTierScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStorageTierScore]
    order: list[str]

    def find(self, code: str) -> RollingStorageTierScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStorageTierScore) -> None:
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

    def list(self) -> list[RollingStorageTierScore]:
        out: list[RollingStorageTierScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_storage_tier_score_store() -> RollingStorageTierScoreStore:
    return MemoryRollingStorageTierScoreStore(items={}, order=[])


@dataclass
class CachedRollingStorageTierScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStorageTierScoreStore
    entries: dict[str, RollingStorageTierScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStorageTierScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStorageTierScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStorageTierScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStorageTierScore]:
        return self.inner.list()


def new_cached_rolling_storage_tier_score_store(
    inner: MemoryRollingStorageTierScoreStore,
    ttl: int,
    clock: Clock,
) -> RollingStorageTierScoreStore:
    return CachedRollingStorageTierScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStorageTierScoreQuery:
    """Selects rolling storage tier scores. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStorageTierScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStorageTierScore]) -> list[RollingStorageTierScore]:
        matched: list[RollingStorageTierScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_storage_tier_scores(
    store: RollingStorageTierScoreStore,
    query: RollingStorageTierScoreQuery,
) -> list[RollingStorageTierScore]:
    return query.apply(store.list())


class RollingStorageTierScoreFactor(Protocol):
    """One step of the rolling storage tier score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStorageTierScore, value: float) -> float: ...


@dataclass
class TieredRollingStorageTierScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingStorageTierScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingStorageTierScoreRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: RollingStorageTierScore, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedRollingStorageTierScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingStorageTierScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingStorageTierScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingStorageTierScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingStorageTierScoreEngine:
    """Runs the rolling storage tier score steps in order and keeps a trace of each."""

    steps: list[RollingStorageTierScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingStorageTierScore) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[RollingStorageTierScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_storage_tier_score_engine(flags: Registry) -> RollingStorageTierScoreEngine:
    return RollingStorageTierScoreEngine(
        steps=[TieredRollingStorageTierScoreAdjuster(bounds=[534.0, 3908.0, 5416.0, 7497.0], rates=[0.88, 0.85, 1.04, 1.18]), RollingStorageTierScoreRevisionOffsetAdjuster(weight=1.71), FlaggedRollingStorageTierScoreAdjuster(flags=flags, flag="rolling-storage-tier-score-rolling", percent=8.3), PercentRollingStorageTierScoreAdjuster(percent=-24.4)],
        trace=[],
        floor=3.3,
        ceiling=3628.6,
    )


@dataclass
class RollingStorageTierScoreView:
    """How screens and exports show a rolling storage tier score."""

    code: str
    title: str
    owner_team_text: str
    job_id: str
    attempts: str
    revision: str
    drift_text: str
    status_label: str


def to_rolling_storage_tier_score_view(item: RollingStorageTierScore) -> RollingStorageTierScoreView:
    return RollingStorageTierScoreView(
        code=item.code,
        title=item.title,
        owner_team_text=item.owner_team,
        job_id=item.job_id,
        attempts=str(item.attempts),
        revision=str(item.revision),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_storage_tier_score_views(items: list[RollingStorageTierScore]) -> list[RollingStorageTierScoreView]:
    views: list[RollingStorageTierScoreView] = []
    for item in items:
        views.append(to_rolling_storage_tier_score_view(item))
    return views


def sum_rolling_storage_tier_score_view(view: RollingStorageTierScoreView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_revision = int(view.revision)
    parsed_drift = float(view.drift_text)
    return float(parsed_attempts) + float(parsed_revision) + parsed_drift


@dataclass
class RollingStorageTierScoreManager:
    """Moves rolling storage tier scores through their life cycle and keeps a journal of what it did."""

    store: RollingStorageTierScoreStore
    validator: RollingStorageTierScoreValidator
    clock: Clock
    journal: list[str]
    engine: RollingStorageTierScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingStorageTierScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingStorageTierScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier score {code} not found")
        result = self.engine.evaluate(item)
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


def new_rolling_storage_tier_score_manager(
    store: RollingStorageTierScoreStore,
    clock: Clock,
    flags: Registry,
) -> RollingStorageTierScoreManager:
    return RollingStorageTierScoreManager(
        store=store,
        validator=default_rolling_storage_tier_score_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_storage_tier_score_engine(flags),
    )


def rolling_storage_tier_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63176.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63176.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_storage_tier_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
