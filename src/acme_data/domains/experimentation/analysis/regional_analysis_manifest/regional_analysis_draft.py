"""Regional analysis drafts: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalAnalysisDraftStatus(StrEnum):
    """Where a regional analysis draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalAnalysisDraft:
    """A regional analysis draft as the analysis team keeps it."""

    code: str
    name: str
    label: str
    tags: list[str]
    dataset_id: str
    score: float
    status: RegionalAnalysisDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAnalysisDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalAnalysisDraftStatus) -> bool:
        match self.status:
            case RegionalAnalysisDraftStatus.PLANNED:
                return next_ == RegionalAnalysisDraftStatus.IN_PROGRESS
            case RegionalAnalysisDraftStatus.SCHEDULED:
                match next_:
                    case RegionalAnalysisDraftStatus.IN_PROGRESS | RegionalAnalysisDraftStatus.CANCELLED:
                        return True
                return False
            case RegionalAnalysisDraftStatus.IN_PROGRESS:
                match next_:
                    case RegionalAnalysisDraftStatus.CANCELLED:
                        return True
                return False
            case RegionalAnalysisDraftStatus.COMPLETED:
                match next_:
                    case RegionalAnalysisDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAnalysisDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional analysis draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional analysis draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RegionalAnalysisDraft:
        return RegionalAnalysisDraft(
            code=self.code,
            name=self.name,
            label=self.label,
            tags=self.tags,
            dataset_id=self.dataset_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_analysis_draft(code: str, name: str) -> RegionalAnalysisDraft:
    """Starts a regional analysis draft in status planned."""
    return RegionalAnalysisDraft(
        code=code,
        name=name,
        label="",
        tags=[],
        dataset_id="",
        score=0.0,
        status=RegionalAnalysisDraftStatus.PLANNED,
    )


class RegionalAnalysisDraftStore(Protocol):
    """Keeps regional analysis drafts by code."""

    def find(self, code: str) -> RegionalAnalysisDraft | None: ...

    def save(self, item: RegionalAnalysisDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAnalysisDraft]: ...


@dataclass
class MemoryRegionalAnalysisDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAnalysisDraft]
    order: list[str]

    def find(self, code: str) -> RegionalAnalysisDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAnalysisDraft) -> None:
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

    def list(self) -> list[RegionalAnalysisDraft]:
        out: list[RegionalAnalysisDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_analysis_draft_store() -> RegionalAnalysisDraftStore:
    return MemoryRegionalAnalysisDraftStore(items={}, order=[])


@dataclass
class CachedRegionalAnalysisDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAnalysisDraftStore
    entries: dict[str, RegionalAnalysisDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAnalysisDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAnalysisDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAnalysisDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAnalysisDraft]:
        return self.inner.list()


def new_cached_regional_analysis_draft_store(
    inner: MemoryRegionalAnalysisDraftStore,
    ttl: int,
    clock: Clock,
) -> RegionalAnalysisDraftStore:
    return CachedRegionalAnalysisDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAnalysisDraftQuery:
    """Selects regional analysis drafts. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAnalysisDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAnalysisDraft]) -> list[RegionalAnalysisDraft]:
        matched: list[RegionalAnalysisDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_analysis_drafts(
    store: RegionalAnalysisDraftStore,
    query: RegionalAnalysisDraftQuery,
) -> list[RegionalAnalysisDraft]:
    return query.apply(store.list())


class RegionalAnalysisDraftStep(Protocol):
    """One step of the regional analysis draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAnalysisDraft, value: float) -> float: ...


@dataclass
class CapRegionalAnalysisDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalAnalysisDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalAnalysisDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAnalysisDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalAnalysisDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalAnalysisDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalAnalysisDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalAnalysisDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalAnalysisDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalAnalysisDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalAnalysisDraftEngine:
    """Runs the regional analysis draft steps in order and keeps a trace of each."""

    steps: list[RegionalAnalysisDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalAnalysisDraft) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalAnalysisDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_analysis_draft_engine(flags: Registry) -> RegionalAnalysisDraftEngine:
    return RegionalAnalysisDraftEngine(
        steps=[CapRegionalAnalysisDraftAdjuster(cap=19870.0), RoundingRegionalAnalysisDraftAdjuster(step=1.0), MinimumRegionalAnalysisDraftAdjuster(minimum=15.0), TieredRegionalAnalysisDraftAdjuster(bounds=[1283.0, 3761.0, 6944.0], rates=[0.8, 0.85, 0.92]), FlaggedRegionalAnalysisDraftAdjuster(flags=flags, flag="regional-analysis-draft-legacy", percent=8.7)],
        trace=[],
        floor=3.0,
        ceiling=78282.1,
    )


def probe_regional_analysis_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-analysis-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_analysis_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_analysis_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97143.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97143.0:
            break
        spent += amount
        accepted += 1
    return accepted
