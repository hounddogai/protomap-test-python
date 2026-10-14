"""Fallback check run checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.budget.profile_budget import ProfileBudget
from acme_data.domains.quality.profile.budget.profile_proposal import normalize_profile_proposal_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackCheckRunCheckpointStatus(StrEnum):
    """Where a fallback check run checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackCheckRunCheckpoint:
    """One fallback check run checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    null_ratio: float
    retries: int
    archived: bool
    score: float
    threshold: float
    created_at: int
    floor_value: float
    status: FallbackCheckRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCheckRunCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackCheckRunCheckpointStatus) -> bool:
        match self.status:
            case FallbackCheckRunCheckpointStatus.NEW:
                return next_ == FallbackCheckRunCheckpointStatus.DONE
            case FallbackCheckRunCheckpointStatus.QUEUED:
                match next_:
                    case FallbackCheckRunCheckpointStatus.DONE | FallbackCheckRunCheckpointStatus.FAILED:
                        return True
                return False
            case FallbackCheckRunCheckpointStatus.RUNNING:
                return next_ == FallbackCheckRunCheckpointStatus.DONE
            case FallbackCheckRunCheckpointStatus.DONE:
                return next_ == FallbackCheckRunCheckpointStatus.FAILED
        return False

    def move_to(self, next_: FallbackCheckRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback check run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback check run checkpoint'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.created_at) * self.floor_value, 2)

    def copy(self) -> FallbackCheckRunCheckpoint:
        return FallbackCheckRunCheckpoint(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            retries=self.retries,
            archived=self.archived,
            score=self.score,
            threshold=self.threshold,
            created_at=self.created_at,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_check_run_checkpoint(code: str, title: str) -> FallbackCheckRunCheckpoint:
    """Starts a fallback check run checkpoint in status new."""
    return FallbackCheckRunCheckpoint(
        code=code,
        title=title,
        null_ratio=0.0,
        retries=0,
        archived=False,
        score=0.0,
        threshold=0.0,
        created_at=0,
        floor_value=0.0,
        status=FallbackCheckRunCheckpointStatus.NEW,
    )


class FallbackCheckRunCheckpointRule(Protocol):
    """A rule a fallback check run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCheckRunCheckpoint) -> list[str]: ...


@dataclass
class FallbackCheckRunCheckpointRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCheckRunCheckpoint) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackCheckRunCheckpointRequiredTitleRule:
    message: str

    def check(self, item: FallbackCheckRunCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackCheckRunCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: FallbackCheckRunCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCheckRunCheckpointAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackCheckRunCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class FallbackCheckRunCheckpointValidator:
    """Runs every rule of a fallback check run checkpoint."""

    rules: list[FallbackCheckRunCheckpointRule]

    def validate(self, item: FallbackCheckRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCheckRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCheckRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_check_run_checkpoint_validator() -> FallbackCheckRunCheckpointValidator:
    return FallbackCheckRunCheckpointValidator(
        rules=[FallbackCheckRunCheckpointRetriesRangeRule(min=64, max=86400), FallbackCheckRunCheckpointRequiredTitleRule(message="fallback check run checkpoint needs a value"), FallbackCheckRunCheckpointTitleLengthRule(max_length=64), FallbackCheckRunCheckpointAllowedTitleRule(allowed=["capped", "manual"])],
    )


class FallbackCheckRunCheckpointStore(Protocol):
    """Keeps fallback check run checkpoints by code."""

    def find(self, code: str) -> FallbackCheckRunCheckpoint | None: ...

    def save(self, item: FallbackCheckRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCheckRunCheckpoint]: ...


@dataclass
class MemoryFallbackCheckRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCheckRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> FallbackCheckRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCheckRunCheckpoint) -> None:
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

    def list(self) -> list[FallbackCheckRunCheckpoint]:
        out: list[FallbackCheckRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_check_run_checkpoint_store() -> FallbackCheckRunCheckpointStore:
    return MemoryFallbackCheckRunCheckpointStore(items={}, order=[])


@dataclass
class CachedFallbackCheckRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCheckRunCheckpointStore
    entries: dict[str, FallbackCheckRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCheckRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCheckRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCheckRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCheckRunCheckpoint]:
        return self.inner.list()


def new_cached_fallback_check_run_checkpoint_store(
    inner: MemoryFallbackCheckRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> FallbackCheckRunCheckpointStore:
    return CachedFallbackCheckRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCheckRunCheckpointQuery:
    """Selects fallback check run checkpoints. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCheckRunCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCheckRunCheckpoint]) -> list[FallbackCheckRunCheckpoint]:
        matched: list[FallbackCheckRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_check_run_checkpoints(
    store: FallbackCheckRunCheckpointStore,
    query: FallbackCheckRunCheckpointQuery,
) -> list[FallbackCheckRunCheckpoint]:
    return query.apply(store.list())


class FallbackCheckRunCheckpointAdjuster(Protocol):
    """One step of the fallback check run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float: ...


@dataclass
class PercentFallbackCheckRunCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleFallbackCheckRunCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackCheckRunCheckpointRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredFallbackCheckRunCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackCheckRunCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackCheckRunCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackCheckRunCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackCheckRunCheckpointEngine:
    """Runs the fallback check run checkpoint steps in order and keeps a trace of each."""

    steps: list[FallbackCheckRunCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackCheckRunCheckpoint) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[FallbackCheckRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_check_run_checkpoint_engine(flags: Registry) -> FallbackCheckRunCheckpointEngine:
    return FallbackCheckRunCheckpointEngine(
        steps=[PercentFallbackCheckRunCheckpointAdjuster(percent=18.4), TitleFallbackCheckRunCheckpointAdjuster(factors={"central": 0.76}), FallbackCheckRunCheckpointRetriesOffsetAdjuster(weight=0.62), TieredFallbackCheckRunCheckpointAdjuster(bounds=[2825.0, 3535.0], rates=[0.87, 0.98]), CapFallbackCheckRunCheckpointAdjuster(cap=48798.0), FlaggedFallbackCheckRunCheckpointAdjuster(flags=flags, flag="fallback-check-run-checkpoint-legacy", percent=-2.2)],
        trace=[],
        floor=1.3,
        ceiling=96378.2,
    )


@dataclass
class FallbackCheckRunCheckpointView:
    """How screens and exports show a fallback check run checkpoint."""

    code: str
    title: str
    null_ratio: str
    retries: str
    archived: str
    score: str
    threshold: str
    created_at: str
    floor_value_text: str
    status_label: str


def to_fallback_check_run_checkpoint_view(item: FallbackCheckRunCheckpoint) -> FallbackCheckRunCheckpointView:
    return FallbackCheckRunCheckpointView(
        code=item.code,
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        retries=str(item.retries),
        archived=f"{item.archived}",
        score=format(item.score, ".2f"),
        threshold=format(item.threshold, ".2f"),
        created_at=str(item.created_at),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_check_run_checkpoint_views(
    items: list[FallbackCheckRunCheckpoint],
) -> list[FallbackCheckRunCheckpointView]:
    views: list[FallbackCheckRunCheckpointView] = []
    for item in items:
        views.append(to_fallback_check_run_checkpoint_view(item))
    return views


def sum_fallback_check_run_checkpoint_view(view: FallbackCheckRunCheckpointView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_retries = int(view.retries)
    parsed_score = float(view.score)
    return parsed_null_ratio + float(parsed_retries) + parsed_score


@dataclass
class FallbackCheckRunCheckpointReport:
    """Totals of fallback check run checkpoints by title."""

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


def build_fallback_check_run_checkpoint_report(
    title: str,
    items: list[FallbackCheckRunCheckpoint],
    clock: Clock,
) -> FallbackCheckRunCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackCheckRunCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackCheckRunCheckpointDesk:
    """Moves fallback check run checkpoints through their life cycle and keeps a journal of what it did."""

    store: FallbackCheckRunCheckpointStore
    validator: FallbackCheckRunCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: FallbackCheckRunCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback check run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCheckRunCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback check run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCheckRunCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback check run checkpoint {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_fallback_check_run_checkpoint_desk(
    store: FallbackCheckRunCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> FallbackCheckRunCheckpointDesk:
    return FallbackCheckRunCheckpointDesk(
        store=store,
        validator=default_fallback_check_run_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_check_run_checkpoint_engine(flags),
    )


def normalize_fallback_check_run_checkpoint_code(code: str) -> str:
    """Puts a fallback check run checkpoint code in its canonical FCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCRC-"):
        return clean
    return f"FCRC-{clean.replace(' ', '-')}"


def fallback_check_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_profile_budgets_for_checkpoint(items: list[ProfileBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_fallback_check_run_checkpoints_from_budget(
    items: list[ProfileBudget],
) -> list[FallbackCheckRunCheckpoint]:
    out: list[FallbackCheckRunCheckpoint] = []
    for item in items:
        derived = new_fallback_check_run_checkpoint(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_fallback_check_run_checkpoint(item: FallbackCheckRunCheckpoint) -> str:
    return normalize_profile_proposal_code(item.code)
