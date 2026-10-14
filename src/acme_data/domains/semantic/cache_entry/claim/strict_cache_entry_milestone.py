"""Strict cache entry milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCacheEntryMilestoneStatus(StrEnum):
    """Where a strict cache entry milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictCacheEntryMilestone:
    """A strict cache entry milestone. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    external_ref: str
    retries: int
    score: float
    priority: int
    drift: float
    source: str
    checksum: str
    quantity: int
    status: StrictCacheEntryMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryMilestoneStatus) -> bool:
        match self.status:
            case StrictCacheEntryMilestoneStatus.PLANNED:
                return next_ == StrictCacheEntryMilestoneStatus.COMPLETED
            case StrictCacheEntryMilestoneStatus.SCHEDULED:
                match next_:
                    case StrictCacheEntryMilestoneStatus.IN_PROGRESS:
                        return True
                return False
            case StrictCacheEntryMilestoneStatus.IN_PROGRESS:
                return next_ == StrictCacheEntryMilestoneStatus.COMPLETED or next_ == StrictCacheEntryMilestoneStatus.CANCELLED
            case StrictCacheEntryMilestoneStatus.COMPLETED:
                match next_:
                    case StrictCacheEntryMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCacheEntryMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.retries) * float(self.priority), 2)

    def copy(self) -> StrictCacheEntryMilestone:
        return StrictCacheEntryMilestone(
            code=self.code,
            name=self.name,
            partition=self.partition,
            external_ref=self.external_ref,
            retries=self.retries,
            score=self.score,
            priority=self.priority,
            drift=self.drift,
            source=self.source,
            checksum=self.checksum,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_cache_entry_milestone(code: str, name: str) -> StrictCacheEntryMilestone:
    """Starts a strict cache entry milestone in status planned."""
    return StrictCacheEntryMilestone(
        code=code,
        name=name,
        partition="",
        external_ref="",
        retries=0,
        score=0.0,
        priority=0,
        drift=0.0,
        source="",
        checksum="",
        quantity=0,
        status=StrictCacheEntryMilestoneStatus.PLANNED,
    )


class StrictCacheEntryMilestoneRule(Protocol):
    """A rule a strict cache entry milestone must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryMilestone) -> list[str]: ...


@dataclass
class StrictCacheEntryMilestonePriorityRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryMilestone) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryMilestone) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryMilestoneAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: StrictCacheEntryMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is expired"]
        return []


@dataclass
class StrictCacheEntryMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: StrictCacheEntryMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryMilestoneValidator:
    """Runs every rule of a strict cache entry milestone."""

    rules: list[StrictCacheEntryMilestoneRule]

    def validate(self, item: StrictCacheEntryMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCacheEntryMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_milestone_validator() -> StrictCacheEntryMilestoneValidator:
    return StrictCacheEntryMilestoneValidator(
        rules=[StrictCacheEntryMilestonePriorityRangeRule(min=16, max=255), StrictCacheEntryMilestoneRetriesRangeRule(min=80, max=86400), StrictCacheEntryMilestoneAllowedPartitionRule(allowed=["legacy", "batched"]), StrictCacheEntryMilestoneRequiredExternalRefRule(message="strict cache entry milestone needs an entry")],
    )


class StrictCacheEntryMilestoneStore(Protocol):
    """Keeps strict cache entry milestones by code."""

    def find(self, code: str) -> StrictCacheEntryMilestone | None: ...

    def save(self, item: StrictCacheEntryMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryMilestone]: ...


@dataclass
class MemoryStrictCacheEntryMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryMilestone]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryMilestone) -> None:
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

    def list(self) -> list[StrictCacheEntryMilestone]:
        out: list[StrictCacheEntryMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_milestone_store() -> StrictCacheEntryMilestoneStore:
    return MemoryStrictCacheEntryMilestoneStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryMilestoneStore
    entries: dict[str, StrictCacheEntryMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryMilestone]:
        return self.inner.list()


def new_cached_strict_cache_entry_milestone_store(
    inner: MemoryStrictCacheEntryMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryMilestoneStore:
    return CachedStrictCacheEntryMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryMilestoneQuery:
    """Selects strict cache entry milestones. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryMilestone]) -> list[StrictCacheEntryMilestone]:
        matched: list[StrictCacheEntryMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_milestones(
    store: StrictCacheEntryMilestoneStore,
    query: StrictCacheEntryMilestoneQuery,
) -> list[StrictCacheEntryMilestone]:
    return query.apply(store.list())


class StrictCacheEntryMilestoneStep(Protocol):
    """One step of the strict cache entry milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float: ...


@dataclass
class FlaggedStrictCacheEntryMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictCacheEntryMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictCacheEntryMilestoneQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class MinimumStrictCacheEntryMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictCacheEntryMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictCacheEntryMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictCacheEntryMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictCacheEntryMilestoneEngine:
    """Runs the strict cache entry milestone steps in order and keeps a trace of each."""

    steps: list[StrictCacheEntryMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictCacheEntryMilestone) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[StrictCacheEntryMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_cache_entry_milestone_engine(flags: Registry) -> StrictCacheEntryMilestoneEngine:
    return StrictCacheEntryMilestoneEngine(
        steps=[FlaggedStrictCacheEntryMilestoneAdjuster(flags=flags, flag="strict-cache-entry-milestone-fallback", percent=-6.8), CapStrictCacheEntryMilestoneAdjuster(cap=15926.0), StrictCacheEntryMilestoneQuantityOffsetAdjuster(weight=0.83), MinimumStrictCacheEntryMilestoneAdjuster(minimum=11.0), PercentStrictCacheEntryMilestoneAdjuster(percent=-15.6), RoundingStrictCacheEntryMilestoneAdjuster(step=1.0)],
        trace=[],
        floor=2.5,
        ceiling=55446.7,
    )


@dataclass
class StrictCacheEntryMilestoneView:
    """How screens and exports show a strict cache entry milestone."""

    code_text: str
    name: str
    partition: str
    external_ref: str
    retries_text: str
    score: str
    priority: str
    drift: str
    source_text: str
    checksum_text: str
    quantity: str
    status_label: str


def to_strict_cache_entry_milestone_view(item: StrictCacheEntryMilestone) -> StrictCacheEntryMilestoneView:
    return StrictCacheEntryMilestoneView(
        code_text=item.code,
        name=item.name,
        partition=item.partition,
        external_ref=item.external_ref,
        retries_text=str(item.retries),
        score=format(item.score, ".2f"),
        priority=str(item.priority),
        drift=format(item.drift, ".2f"),
        source_text=item.source,
        checksum_text=item.checksum,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_strict_cache_entry_milestone_views(
    items: list[StrictCacheEntryMilestone],
) -> list[StrictCacheEntryMilestoneView]:
    views: list[StrictCacheEntryMilestoneView] = []
    for item in items:
        views.append(to_strict_cache_entry_milestone_view(item))
    return views


def sum_strict_cache_entry_milestone_view(view: StrictCacheEntryMilestoneView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_score = float(view.score)
    parsed_priority = int(view.priority)
    return float(parsed_retries) + parsed_score + float(parsed_priority)


@dataclass
class StrictCacheEntryMilestoneReport:
    """Totals of strict cache entry milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_strict_cache_entry_milestone_report(
    title: str,
    items: list[StrictCacheEntryMilestone],
    clock: Clock,
) -> StrictCacheEntryMilestoneReport:
    groups: dict[str, list[StrictCacheEntryMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictCacheEntryMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return StrictCacheEntryMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictCacheEntryMilestoneService:
    """Moves strict cache entry milestones through their life cycle and keeps a journal of what it did."""

    store: StrictCacheEntryMilestoneStore
    validator: StrictCacheEntryMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: StrictCacheEntryMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCacheEntryMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCacheEntryMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict cache entry milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_strict_cache_entry_milestone_service(
    store: StrictCacheEntryMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> StrictCacheEntryMilestoneService:
    return StrictCacheEntryMilestoneService(
        store=store,
        validator=default_strict_cache_entry_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_cache_entry_milestone_engine(flags),
    )


def classify_strict_cache_entry_milestone(score: float) -> str:
    """Names the band a strict cache entry milestone score falls in."""
    if score < 4.1:
        return "high"
    if score < 13.2:
        return "medium"
    return "low"


def strict_cache_entry_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_strict_cache_entry_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-cache-entry-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
