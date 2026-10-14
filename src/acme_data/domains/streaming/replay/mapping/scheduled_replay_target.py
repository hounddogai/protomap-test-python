"""Scheduled replay targets: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledReplayTargetStatus(StrEnum):
    """Where a scheduled replay target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledReplayTarget:
    """The record of a scheduled replay target and its current status."""

    code: str
    name: str
    capacity: int
    archived: bool
    locale: str
    pinned: bool
    schema_version: int
    status: ScheduledReplayTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledReplayTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledReplayTargetStatus) -> bool:
        match self.status:
            case ScheduledReplayTargetStatus.DRAFT:
                match next_:
                    case ScheduledReplayTargetStatus.PENDING:
                        return True
                return False
            case ScheduledReplayTargetStatus.PENDING:
                match next_:
                    case ScheduledReplayTargetStatus.ACTIVE:
                        return True
                return False
            case ScheduledReplayTargetStatus.ACTIVE:
                match next_:
                    case ScheduledReplayTargetStatus.SUSPENDED | ScheduledReplayTargetStatus.CLOSED:
                        return True
                return False
            case ScheduledReplayTargetStatus.SUSPENDED:
                return next_ == ScheduledReplayTargetStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledReplayTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled replay target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.capacity) + float(self.schema_version), 2)

    def copy(self) -> ScheduledReplayTarget:
        return ScheduledReplayTarget(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            archived=self.archived,
            locale=self.locale,
            pinned=self.pinned,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_replay_target(code: str, name: str) -> ScheduledReplayTarget:
    """Starts a scheduled replay target in status draft."""
    return ScheduledReplayTarget(
        code=code,
        name=name,
        capacity=0,
        archived=False,
        locale="",
        pinned=False,
        schema_version=0,
        status=ScheduledReplayTargetStatus.DRAFT,
    )


class ScheduledReplayTargetRule(Protocol):
    """A rule a scheduled replay target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledReplayTarget) -> list[str]: ...


@dataclass
class ScheduledReplayTargetCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledReplayTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledReplayTargetRequiredCodeRule:
    message: str

    def check(self, item: ScheduledReplayTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledReplayTargetCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledReplayTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledReplayTargetArchivedGuardRule:
    limit: int

    def check(self, item: ScheduledReplayTarget) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledReplayTargetValidator:
    """Runs every rule of a scheduled replay target."""

    rules: list[ScheduledReplayTargetRule]

    def validate(self, item: ScheduledReplayTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledReplayTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledReplayTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_replay_target_validator() -> ScheduledReplayTargetValidator:
    return ScheduledReplayTargetValidator(
        rules=[ScheduledReplayTargetCodePrefixRule(prefix="REF"), ScheduledReplayTargetRequiredCodeRule(message="scheduled replay target needs this field"), ScheduledReplayTargetCodeLengthRule(max_length=80), ScheduledReplayTargetArchivedGuardRule(limit=1000)],
    )


class ScheduledReplayTargetStore(Protocol):
    """Keeps scheduled replay targets by code."""

    def find(self, code: str) -> ScheduledReplayTarget | None: ...

    def save(self, item: ScheduledReplayTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledReplayTarget]: ...


@dataclass
class MemoryScheduledReplayTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledReplayTarget]
    order: list[str]

    def find(self, code: str) -> ScheduledReplayTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledReplayTarget) -> None:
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

    def list(self) -> list[ScheduledReplayTarget]:
        out: list[ScheduledReplayTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_replay_target_store() -> ScheduledReplayTargetStore:
    return MemoryScheduledReplayTargetStore(items={}, order=[])


@dataclass
class CachedScheduledReplayTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledReplayTargetStore
    entries: dict[str, ScheduledReplayTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledReplayTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledReplayTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledReplayTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledReplayTarget]:
        return self.inner.list()


def new_cached_scheduled_replay_target_store(
    inner: MemoryScheduledReplayTargetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledReplayTargetStore:
    return CachedScheduledReplayTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledReplayTargetQuery:
    """Selects scheduled replay targets. Empty fields match all."""

    locale: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledReplayTarget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledReplayTarget]) -> list[ScheduledReplayTarget]:
        matched: list[ScheduledReplayTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_replay_targets(
    store: ScheduledReplayTargetStore,
    query: ScheduledReplayTargetQuery,
) -> list[ScheduledReplayTarget]:
    return query.apply(store.list())


class ScheduledReplayTargetFactor(Protocol):
    """One step of the scheduled replay target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledReplayTarget, value: float) -> float: ...


@dataclass
class FlaggedScheduledReplayTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledReplayTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledReplayTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledReplayTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledReplayTargetSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ScheduledReplayTarget, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class LocaleScheduledReplayTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledReplayTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledReplayTargetEngine:
    """Runs the scheduled replay target steps in order and keeps a trace of each."""

    steps: list[ScheduledReplayTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledReplayTarget) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledReplayTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_replay_target_engine(flags: Registry) -> ScheduledReplayTargetEngine:
    return ScheduledReplayTargetEngine(
        steps=[FlaggedScheduledReplayTargetAdjuster(flags=flags, flag="scheduled-replay-target-batched", percent=-1.0), MinimumScheduledReplayTargetAdjuster(minimum=42.3), ScheduledReplayTargetSchemaVersionOffsetAdjuster(weight=0.68), LocaleScheduledReplayTargetAdjuster(factors={"north": 1.07, "online": 1.17, "retail": 0.72})],
        trace=[],
        floor=1.9,
        ceiling=1014.8,
    )


@dataclass
class ScheduledReplayTargetReport:
    """Totals of scheduled replay targets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_scheduled_replay_target_report(
    title: str,
    items: list[ScheduledReplayTarget],
    clock: Clock,
) -> ScheduledReplayTargetReport:
    groups: dict[str, list[ScheduledReplayTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledReplayTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ScheduledReplayTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_replay_target(score: float) -> str:
    """Names the band a scheduled replay target score falls in."""
    if score < 48.0:
        return "minimal"
    if score < 52.6:
        return "ok"
    return "high"


def normalize_scheduled_replay_target_code(code: str) -> str:
    """Puts a scheduled replay target code in its canonical SRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRT-"):
        return clean
    return f"SRT-{clean.replace(' ', '-')}"


def probe_scheduled_replay_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-replay-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_replay_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
