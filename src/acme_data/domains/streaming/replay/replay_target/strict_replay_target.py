"""Strict replay targets: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictReplayTargetStatus(StrEnum):
    """Where a strict replay target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictReplayTarget:
    """A strict replay target. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    revision: int
    schema_version: int
    source: str
    status: StrictReplayTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictReplayTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictReplayTargetStatus) -> bool:
        match self.status:
            case StrictReplayTargetStatus.NEW:
                return next_ == StrictReplayTargetStatus.DONE
            case StrictReplayTargetStatus.QUEUED:
                return next_ == StrictReplayTargetStatus.DONE or next_ == StrictReplayTargetStatus.FAILED
            case StrictReplayTargetStatus.RUNNING:
                match next_:
                    case StrictReplayTargetStatus.DONE:
                        return True
                return False
            case StrictReplayTargetStatus.DONE:
                return next_ == StrictReplayTargetStatus.FAILED
        return False

    def move_to(self, next_: StrictReplayTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict replay target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'strict replay target'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) - float(self.revision), 2)

    def copy(self) -> StrictReplayTarget:
        return StrictReplayTarget(
            code=self.code,
            title=self.title,
            limit=self.limit,
            revision=self.revision,
            schema_version=self.schema_version,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_replay_target(code: str, title: str) -> StrictReplayTarget:
    """Starts a strict replay target in status new."""
    return StrictReplayTarget(
        code=code,
        title=title,
        limit=0,
        revision=0,
        schema_version=0,
        source="",
        status=StrictReplayTargetStatus.NEW,
    )


class StrictReplayTargetRule(Protocol):
    """A rule a strict replay target must pass. Check returns its problems, or none."""

    def check(self, item: StrictReplayTarget) -> list[str]: ...


@dataclass
class StrictReplayTargetRequiredTitleRule:
    message: str

    def check(self, item: StrictReplayTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictReplayTargetLimitRangeRule:
    min: int
    max: int

    def check(self, item: StrictReplayTarget) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictReplayTargetSourceLengthRule:
    max_length: int

    def check(self, item: StrictReplayTarget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictReplayTargetCodePrefixRule:
    prefix: str

    def check(self, item: StrictReplayTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictReplayTargetValidator:
    """Runs every rule of a strict replay target."""

    rules: list[StrictReplayTargetRule]

    def validate(self, item: StrictReplayTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictReplayTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictReplayTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_replay_target_validator() -> StrictReplayTargetValidator:
    return StrictReplayTargetValidator(
        rules=[StrictReplayTargetRequiredTitleRule(message="strict replay target needs an entry"), StrictReplayTargetLimitRangeRule(min=32, max=64), StrictReplayTargetSourceLengthRule(max_length=1000), StrictReplayTargetCodePrefixRule(prefix="OPS")],
    )


class StrictReplayTargetStore(Protocol):
    """Keeps strict replay targets by code."""

    def find(self, code: str) -> StrictReplayTarget | None: ...

    def save(self, item: StrictReplayTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictReplayTarget]: ...


@dataclass
class MemoryStrictReplayTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictReplayTarget]
    order: list[str]

    def find(self, code: str) -> StrictReplayTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictReplayTarget) -> None:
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

    def list(self) -> list[StrictReplayTarget]:
        out: list[StrictReplayTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_replay_target_store() -> StrictReplayTargetStore:
    return MemoryStrictReplayTargetStore(items={}, order=[])


@dataclass
class CachedStrictReplayTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictReplayTargetStore
    entries: dict[str, StrictReplayTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictReplayTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictReplayTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictReplayTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictReplayTarget]:
        return self.inner.list()


def new_cached_strict_replay_target_store(
    inner: MemoryStrictReplayTargetStore,
    ttl: int,
    clock: Clock,
) -> StrictReplayTargetStore:
    return CachedStrictReplayTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictReplayTargetQuery:
    """Selects strict replay targets. Empty fields match all."""

    source: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictReplayTarget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictReplayTarget]) -> list[StrictReplayTarget]:
        matched: list[StrictReplayTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_replay_targets(
    store: StrictReplayTargetStore,
    query: StrictReplayTargetQuery,
) -> list[StrictReplayTarget]:
    return query.apply(store.list())


class StrictReplayTargetModifier(Protocol):
    """One step of the strict replay target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictReplayTarget, value: float) -> float: ...


@dataclass
class FlaggedStrictReplayTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictReplayTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictReplayTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictReplayTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictReplayTargetLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: StrictReplayTarget, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class StrictReplayTargetEngine:
    """Runs the strict replay target steps in order and keeps a trace of each."""

    steps: list[StrictReplayTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictReplayTarget) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictReplayTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_replay_target_engine(flags: Registry) -> StrictReplayTargetEngine:
    return StrictReplayTargetEngine(
        steps=[FlaggedStrictReplayTargetAdjuster(flags=flags, flag="strict-replay-target-legacy", percent=-5.6), RoundingStrictReplayTargetAdjuster(step=0.05), StrictReplayTargetLimitOffsetAdjuster(weight=1.96)],
        trace=[],
        floor=0.4,
        ceiling=72857.7,
    )


@dataclass
class StrictReplayTargetView:
    """How screens and exports show a strict replay target."""

    code: str
    title: str
    limit_text: str
    revision: str
    schema_version: str
    source: str
    status_label: str


def to_strict_replay_target_view(item: StrictReplayTarget) -> StrictReplayTargetView:
    return StrictReplayTargetView(
        code=truncate(item.code, 40),
        title=item.title,
        limit_text=str(item.limit),
        revision=str(item.revision),
        schema_version=str(item.schema_version),
        source=truncate(item.source, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_replay_target_views(items: list[StrictReplayTarget]) -> list[StrictReplayTargetView]:
    views: list[StrictReplayTargetView] = []
    for item in items:
        views.append(to_strict_replay_target_view(item))
    return views


def sum_strict_replay_target_view(view: StrictReplayTargetView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_revision = int(view.revision)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_limit) + float(parsed_revision) + float(parsed_schema_version)


@dataclass
class StrictReplayTargetCoordinator:
    """Moves strict replay targets through their life cycle and keeps a journal of what it did."""

    store: StrictReplayTargetStore
    validator: StrictReplayTargetValidator
    clock: Clock
    journal: list[str]
    engine: StrictReplayTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict replay target {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictReplayTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict replay target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictReplayTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict replay target {code} not found")
        result = self.engine.evaluate(item)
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


def new_strict_replay_target_coordinator(
    store: StrictReplayTargetStore,
    clock: Clock,
    flags: Registry,
) -> StrictReplayTargetCoordinator:
    return StrictReplayTargetCoordinator(
        store=store,
        validator=default_strict_replay_target_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_replay_target_engine(flags),
    )


def probe_strict_replay_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-replay-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_replay_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
