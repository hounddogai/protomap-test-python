"""Capped sync run scores: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedSyncRunScoreStatus(StrEnum):
    """Where a capped sync run score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedSyncRunScore:
    """One capped sync run score, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    column: str
    active: bool
    contact_email: str
    channel: str
    summary: str
    score: float
    status: CappedSyncRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSyncRunScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedSyncRunScoreStatus) -> bool:
        match self.status:
            case CappedSyncRunScoreStatus.PLANNED:
                match next_:
                    case CappedSyncRunScoreStatus.COMPLETED:
                        return True
                return False
            case CappedSyncRunScoreStatus.SCHEDULED:
                return next_ == CappedSyncRunScoreStatus.IN_PROGRESS or next_ == CappedSyncRunScoreStatus.COMPLETED
            case CappedSyncRunScoreStatus.IN_PROGRESS:
                return next_ == CappedSyncRunScoreStatus.CANCELLED
            case CappedSyncRunScoreStatus.COMPLETED:
                match next_:
                    case CappedSyncRunScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedSyncRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped sync run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CappedSyncRunScore:
        return CappedSyncRunScore(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            column=self.column,
            active=self.active,
            contact_email=self.contact_email,
            channel=self.channel,
            summary=self.summary,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_sync_run_score(code: str, label: str) -> CappedSyncRunScore:
    """Starts a capped sync run score in status planned."""
    return CappedSyncRunScore(
        code=code,
        label=label,
        owner_team="",
        column="",
        active=False,
        contact_email="",
        channel="",
        summary="",
        score=0.0,
        status=CappedSyncRunScoreStatus.PLANNED,
    )


class CappedSyncRunScoreRule(Protocol):
    """A rule a capped sync run score must pass. Check returns its problems, or none."""

    def check(self, item: CappedSyncRunScore) -> list[str]: ...


@dataclass
class CappedSyncRunScoreRequiredColumnRule:
    message: str

    def check(self, item: CappedSyncRunScore) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSyncRunScoreCodePrefixRule:
    prefix: str

    def check(self, item: CappedSyncRunScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedSyncRunScoreAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: CappedSyncRunScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is expired"]
        return []


@dataclass
class CappedSyncRunScoreCodeLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunScoreValidator:
    """Runs every rule of a capped sync run score."""

    rules: list[CappedSyncRunScoreRule]

    def validate(self, item: CappedSyncRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedSyncRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSyncRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_sync_run_score_validator() -> CappedSyncRunScoreValidator:
    return CappedSyncRunScoreValidator(
        rules=[CappedSyncRunScoreRequiredColumnRule(message="capped sync run score needs a value"), CappedSyncRunScoreCodePrefixRule(prefix="REF"), CappedSyncRunScoreAllowedContactEmailRule(allowed=[]), CappedSyncRunScoreCodeLengthRule(max_length=32)],
    )


class CappedSyncRunScoreStore(Protocol):
    """Keeps capped sync run scores by code."""

    def find(self, code: str) -> CappedSyncRunScore | None: ...

    def save(self, item: CappedSyncRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSyncRunScore]: ...


@dataclass
class MemoryCappedSyncRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSyncRunScore]
    order: list[str]

    def find(self, code: str) -> CappedSyncRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSyncRunScore) -> None:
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

    def list(self) -> list[CappedSyncRunScore]:
        out: list[CappedSyncRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_sync_run_score_store() -> CappedSyncRunScoreStore:
    return MemoryCappedSyncRunScoreStore(items={}, order=[])


@dataclass
class CachedCappedSyncRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSyncRunScoreStore
    entries: dict[str, CappedSyncRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSyncRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSyncRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSyncRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSyncRunScore]:
        return self.inner.list()


def new_cached_capped_sync_run_score_store(
    inner: MemoryCappedSyncRunScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedSyncRunScoreStore:
    return CachedCappedSyncRunScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSyncRunScoreQuery:
    """Selects capped sync run scores. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSyncRunScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSyncRunScore]) -> list[CappedSyncRunScore]:
        matched: list[CappedSyncRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_sync_run_scores(
    store: CappedSyncRunScoreStore,
    query: CappedSyncRunScoreQuery,
) -> list[CappedSyncRunScore]:
    return query.apply(store.list())


class CappedSyncRunScoreStep(Protocol):
    """One step of the capped sync run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSyncRunScore, value: float) -> float: ...


@dataclass
class OwnerTeamCappedSyncRunScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CappedSyncRunScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedSyncRunScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedSyncRunScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedSyncRunScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedSyncRunScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedSyncRunScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedSyncRunScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCappedSyncRunScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSyncRunScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedSyncRunScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedSyncRunScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedSyncRunScoreEngine:
    """Runs the capped sync run score steps in order and keeps a trace of each."""

    steps: list[CappedSyncRunScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedSyncRunScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedSyncRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_sync_run_score_engine() -> CappedSyncRunScoreEngine:
    return CappedSyncRunScoreEngine(
        steps=[OwnerTeamCappedSyncRunScoreAdjuster(factors={"east": 1.13, "south": 1.3}), MinimumCappedSyncRunScoreAdjuster(minimum=33.7), TieredCappedSyncRunScoreAdjuster(bounds=[7639.0, 7899.0, 8101.0, 8417.0], rates=[0.81, 0.94, 1.18, 1.19]), RoundingCappedSyncRunScoreAdjuster(step=0.05), PercentCappedSyncRunScoreAdjuster(percent=-19.7), CapCappedSyncRunScoreAdjuster(cap=41188.0)],
        trace=[],
        floor=1.2,
        ceiling=42489.6,
    )


def probe_capped_sync_run_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-sync-run-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_sync_run_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_sync_run_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_capped_sync_run_score(score: float) -> str:
    """Names the band a capped sync run score score falls in."""
    if score < 3.9:
        return "high"
    if score < 41.0:
        return "ok"
    return "elevated"
