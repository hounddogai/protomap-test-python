"""Schema milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaMilestoneStatus(StrEnum):
    """Where a schema milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SchemaMilestone:
    """One schema milestone, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    starts_at: int
    tags: list[str]
    watermark: int
    job_id: str
    sample_rate: float
    priority: int
    ratio: float
    status: SchemaMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SchemaMilestoneStatus) -> bool:
        match self.status:
            case SchemaMilestoneStatus.IDLE:
                match next_:
                    case SchemaMilestoneStatus.WARMING | SchemaMilestoneStatus.READY:
                        return True
                return False
            case SchemaMilestoneStatus.WARMING:
                match next_:
                    case SchemaMilestoneStatus.READY | SchemaMilestoneStatus.DRAINING:
                        return True
                return False
            case SchemaMilestoneStatus.READY:
                match next_:
                    case SchemaMilestoneStatus.DRAINING | SchemaMilestoneStatus.STOPPED:
                        return True
                return False
            case SchemaMilestoneStatus.DRAINING:
                return next_ == SchemaMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: SchemaMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.priority) - self.sample_rate, 2)

    def copy(self) -> SchemaMilestone:
        return SchemaMilestone(
            code=self.code,
            name=self.name,
            partition=self.partition,
            starts_at=self.starts_at,
            tags=self.tags,
            watermark=self.watermark,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            priority=self.priority,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_milestone(code: str, name: str) -> SchemaMilestone:
    """Starts a schema milestone in status idle."""
    return SchemaMilestone(
        code=code,
        name=name,
        partition="",
        starts_at=0,
        tags=[],
        watermark=0,
        job_id="",
        sample_rate=0.0,
        priority=0,
        ratio=0.0,
        status=SchemaMilestoneStatus.IDLE,
    )


class SchemaMilestoneRule(Protocol):
    """A rule a schema milestone must pass. Check returns its problems, or none."""

    def check(self, item: SchemaMilestone) -> list[str]: ...


@dataclass
class SchemaMilestoneWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SchemaMilestone) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SchemaMilestone) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaMilestoneTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SchemaMilestone) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SchemaMilestoneRequiredNameRule:
    message: str

    def check(self, item: SchemaMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: SchemaMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaMilestoneValidator:
    """Runs every rule of a schema milestone."""

    rules: list[SchemaMilestoneRule]

    def validate(self, item: SchemaMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_milestone_validator() -> SchemaMilestoneValidator:
    return SchemaMilestoneValidator(
        rules=[SchemaMilestoneWatermarkRangeRule(min=16, max=86400), SchemaMilestoneStartsAtRangeRule(min=80, max=120), SchemaMilestoneTagsLimitRule(max_count=86400, banned=["lenient"]), SchemaMilestoneRequiredNameRule(message="schema milestone needs an entry"), SchemaMilestoneCodePrefixRule(prefix="Q")],
    )


class SchemaMilestoneStore(Protocol):
    """Keeps schema milestones by code."""

    def find(self, code: str) -> SchemaMilestone | None: ...

    def save(self, item: SchemaMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaMilestone]: ...


@dataclass
class MemorySchemaMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaMilestone]
    order: list[str]

    def find(self, code: str) -> SchemaMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaMilestone) -> None:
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

    def list(self) -> list[SchemaMilestone]:
        out: list[SchemaMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_milestone_store() -> SchemaMilestoneStore:
    return MemorySchemaMilestoneStore(items={}, order=[])


@dataclass
class CachedSchemaMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaMilestoneStore
    entries: dict[str, SchemaMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaMilestone]:
        return self.inner.list()


def new_cached_schema_milestone_store(
    inner: MemorySchemaMilestoneStore,
    ttl: int,
    clock: Clock,
) -> SchemaMilestoneStore:
    return CachedSchemaMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaMilestoneQuery:
    """Selects schema milestones. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaMilestone]) -> list[SchemaMilestone]:
        matched: list[SchemaMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_milestones(store: SchemaMilestoneStore, query: SchemaMilestoneQuery) -> list[SchemaMilestone]:
    return query.apply(store.list())


class SchemaMilestoneFactor(Protocol):
    """One step of the schema milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaMilestone, value: float) -> float: ...


@dataclass
class NameSchemaMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SchemaMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSchemaMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSchemaMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSchemaMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SchemaMilestoneEngine:
    """Runs the schema milestone steps in order and keeps a trace of each."""

    steps: list[SchemaMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaMilestone) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_milestone_engine(flags: Registry) -> SchemaMilestoneEngine:
    return SchemaMilestoneEngine(
        steps=[NameSchemaMilestoneAdjuster(factors={"south": 0.79, "online": 0.88}), TieredSchemaMilestoneAdjuster(bounds=[3765.0, 7415.0, 8556.0], rates=[1.1, 0.94, 0.87]), FlaggedSchemaMilestoneAdjuster(flags=flags, flag="schema-milestone-legacy", percent=-0.7), PercentSchemaMilestoneAdjuster(percent=-8.8), CapSchemaMilestoneAdjuster(cap=36985.0)],
        trace=[],
        floor=1.5,
        ceiling=13521.3,
    )


@dataclass
class SchemaMilestoneReport:
    """Totals of schema milestones by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_schema_milestone_report(title: str, items: list[SchemaMilestone], clock: Clock) -> SchemaMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SchemaMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaMilestoneManager:
    """Moves schema milestones through their life cycle and keeps a journal of what it did."""

    store: SchemaMilestoneStore
    validator: SchemaMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: SchemaMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_milestone_manager(
    store: SchemaMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> SchemaMilestoneManager:
    return SchemaMilestoneManager(
        store=store,
        validator=default_schema_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_milestone_engine(flags),
    )


def classify_schema_milestone(score: float) -> str:
    """Names the band a schema milestone score falls in."""
    if score < 1.7:
        return "ok"
    if score < 47.4:
        return "minimal"
    if score < 57.0:
        return "medium"
    if score < 90.1:
        return "critical"
    return "low"


def probe_schema_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def schema_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64349.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64349.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schema_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
