"""Replay milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayMilestoneStatus(StrEnum):
    """Where a replay milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayMilestone:
    """A replay milestone as the replay team keeps it."""

    code: str
    title: str
    checksum: str
    schema_version: int
    label: str
    updated_at: int
    watermark: int
    status: ReplayMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayMilestoneStatus) -> bool:
        match self.status:
            case ReplayMilestoneStatus.NEW:
                match next_:
                    case ReplayMilestoneStatus.RUNNING:
                        return True
                return False
            case ReplayMilestoneStatus.QUEUED:
                match next_:
                    case ReplayMilestoneStatus.FAILED:
                        return True
                return False
            case ReplayMilestoneStatus.RUNNING:
                match next_:
                    case ReplayMilestoneStatus.DONE:
                        return True
                return False
            case ReplayMilestoneStatus.DONE:
                match next_:
                    case ReplayMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(float(self.updated_at) - float(self.watermark), 2)

    def copy(self) -> ReplayMilestone:
        return ReplayMilestone(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            schema_version=self.schema_version,
            label=self.label,
            updated_at=self.updated_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_replay_milestone(code: str, title: str) -> ReplayMilestone:
    """Starts a replay milestone in status new."""
    return ReplayMilestone(
        code=code,
        title=title,
        checksum="",
        schema_version=0,
        label="",
        updated_at=0,
        watermark=0,
        status=ReplayMilestoneStatus.NEW,
    )


class ReplayMilestoneRule(Protocol):
    """A rule a replay milestone must pass. Check returns its problems, or none."""

    def check(self, item: ReplayMilestone) -> list[str]: ...


@dataclass
class ReplayMilestoneChecksumLengthRule:
    max_length: int

    def check(self, item: ReplayMilestone) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMilestoneWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ReplayMilestone) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ReplayMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayMilestoneUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ReplayMilestone) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ReplayMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ReplayMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ReplayMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayMilestoneValidator:
    """Runs every rule of a replay milestone."""

    rules: list[ReplayMilestoneRule]

    def validate(self, item: ReplayMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_milestone_validator() -> ReplayMilestoneValidator:
    return ReplayMilestoneValidator(
        rules=[ReplayMilestoneChecksumLengthRule(max_length=120), ReplayMilestoneWatermarkRangeRule(min=32, max=255), ReplayMilestoneCodePrefixRule(prefix="X"), ReplayMilestoneUpdatedAtRangeRule(min=16, max=255), ReplayMilestoneRequiredCodeRule(message="replay milestone needs a value"), ReplayMilestoneRequiredTitleRule(message="replay milestone needs a value")],
    )


class ReplayMilestoneStore(Protocol):
    """Keeps replay milestones by code."""

    def find(self, code: str) -> ReplayMilestone | None: ...

    def save(self, item: ReplayMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayMilestone]: ...


@dataclass
class MemoryReplayMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayMilestone]
    order: list[str]

    def find(self, code: str) -> ReplayMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayMilestone) -> None:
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

    def list(self) -> list[ReplayMilestone]:
        out: list[ReplayMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_milestone_store() -> ReplayMilestoneStore:
    return MemoryReplayMilestoneStore(items={}, order=[])


@dataclass
class CachedReplayMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayMilestoneStore
    entries: dict[str, ReplayMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayMilestone]:
        return self.inner.list()


def new_cached_replay_milestone_store(
    inner: MemoryReplayMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ReplayMilestoneStore:
    return CachedReplayMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayMilestoneQuery:
    """Selects replay milestones. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayMilestone]) -> list[ReplayMilestone]:
        matched: list[ReplayMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_milestones(store: ReplayMilestoneStore, query: ReplayMilestoneQuery) -> list[ReplayMilestone]:
    return query.apply(store.list())


class ReplayMilestoneStep(Protocol):
    """One step of the replay milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayMilestone, value: float) -> float: ...


@dataclass
class CapReplayMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumReplayMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredReplayMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ReplayMilestoneWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ReplayMilestone, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TitleReplayMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ReplayMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayMilestoneEngine:
    """Runs the replay milestone steps in order and keeps a trace of each."""

    steps: list[ReplayMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayMilestone) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ReplayMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_milestone_engine() -> ReplayMilestoneEngine:
    return ReplayMilestoneEngine(
        steps=[CapReplayMilestoneAdjuster(cap=709.0), MinimumReplayMilestoneAdjuster(minimum=18.6), TieredReplayMilestoneAdjuster(bounds=[1294.0, 4926.0, 6011.0, 8464.0], rates=[1.15, 1.12, 0.88, 1.18]), ReplayMilestoneWatermarkOffsetAdjuster(weight=0.43), TitleReplayMilestoneAdjuster(factors={"north": 0.98})],
        trace=[],
        floor=3.4,
        ceiling=86046.7,
    )


@dataclass
class ReplayMilestoneReport:
    """Totals of replay milestones by title."""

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


def build_replay_milestone_report(title: str, items: list[ReplayMilestone], clock: Clock) -> ReplayMilestoneReport:
    groups: dict[str, list[ReplayMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplayMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ReplayMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayMilestoneService:
    """Moves replay milestones through their life cycle and keeps a journal of what it did."""

    store: ReplayMilestoneStore
    validator: ReplayMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ReplayMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_replay_milestone_service(store: ReplayMilestoneStore, clock: Clock) -> ReplayMilestoneService:
    return ReplayMilestoneService(
        store=store,
        validator=default_replay_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_milestone_engine(),
    )


def replay_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_replay_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_replay_milestone_code(code: str) -> str:
    """Puts a replay milestone code in its canonical RM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RM-"):
        return clean
    return f"RM-{clean.replace(' ', '-')}"


def merge_replay_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
