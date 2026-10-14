"""Replay mappings: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ReplayMappingStatus(StrEnum):
    """Where a replay mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayMapping:
    """One replay mapping, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    duration_minutes: int
    timezone: str
    status: ReplayMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayMappingStatus) -> bool:
        match self.status:
            case ReplayMappingStatus.NEW:
                match next_:
                    case ReplayMappingStatus.DONE:
                        return True
                return False
            case ReplayMappingStatus.QUEUED:
                return next_ == ReplayMappingStatus.DONE
            case ReplayMappingStatus.RUNNING:
                match next_:
                    case ReplayMappingStatus.DONE | ReplayMappingStatus.FAILED:
                        return True
                return False
            case ReplayMappingStatus.DONE:
                return next_ == ReplayMappingStatus.FAILED
        return False

    def move_to(self, next_: ReplayMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'replay mapping'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> ReplayMapping:
        return ReplayMapping(
            code=self.code,
            name=self.name,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_mapping(code: str, name: str) -> ReplayMapping:
    """Starts a replay mapping in status new."""
    return ReplayMapping(
        code=code,
        name=name,
        tags=[],
        duration_minutes=0,
        timezone="",
        status=ReplayMappingStatus.NEW,
    )


class ReplayMappingRule(Protocol):
    """A rule a replay mapping must pass. Check returns its problems, or none."""

    def check(self, item: ReplayMapping) -> list[str]: ...


@dataclass
class ReplayMappingDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ReplayMapping) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ReplayMappingCodeLengthRule:
    max_length: int

    def check(self, item: ReplayMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMappingTimezoneLengthRule:
    max_length: int

    def check(self, item: ReplayMapping) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMappingTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ReplayMapping) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ReplayMappingRequiredNameRule:
    message: str

    def check(self, item: ReplayMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayMappingNameLengthRule:
    max_length: int

    def check(self, item: ReplayMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMappingValidator:
    """Runs every rule of a replay mapping."""

    rules: list[ReplayMappingRule]

    def validate(self, item: ReplayMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_mapping_validator() -> ReplayMappingValidator:
    return ReplayMappingValidator(
        rules=[ReplayMappingDurationMinutesRangeRule(min=64, max=1000), ReplayMappingCodeLengthRule(max_length=80), ReplayMappingTimezoneLengthRule(max_length=1000), ReplayMappingTagsLimitRule(max_count=255, banned=["scheduled", "regional"]), ReplayMappingRequiredNameRule(message="replay mapping needs this field"), ReplayMappingNameLengthRule(max_length=80)],
    )


class ReplayMappingStore(Protocol):
    """Keeps replay mappings by code."""

    def find(self, code: str) -> ReplayMapping | None: ...

    def save(self, item: ReplayMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayMapping]: ...


@dataclass
class MemoryReplayMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayMapping]
    order: list[str]

    def find(self, code: str) -> ReplayMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayMapping) -> None:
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

    def list(self) -> list[ReplayMapping]:
        out: list[ReplayMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_mapping_store() -> ReplayMappingStore:
    return MemoryReplayMappingStore(items={}, order=[])


@dataclass
class CachedReplayMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayMappingStore
    entries: dict[str, ReplayMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayMapping]:
        return self.inner.list()


def new_cached_replay_mapping_store(inner: MemoryReplayMappingStore, ttl: int, clock: Clock) -> ReplayMappingStore:
    return CachedReplayMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayMappingQuery:
    """Selects replay mappings. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayMapping]) -> list[ReplayMapping]:
        matched: list[ReplayMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_mappings(store: ReplayMappingStore, query: ReplayMappingQuery) -> list[ReplayMapping]:
    return query.apply(store.list())


class ReplayMappingFactor(Protocol):
    """One step of the replay mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayMapping, value: float) -> float: ...


@dataclass
class RoundingReplayMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentReplayMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayMappingDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ReplayMapping, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class FlaggedReplayMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayMappingEngine:
    """Runs the replay mapping steps in order and keeps a trace of each."""

    steps: list[ReplayMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_mapping_engine(flags: Registry) -> ReplayMappingEngine:
    return ReplayMappingEngine(
        steps=[RoundingReplayMappingAdjuster(step=0.1), PercentReplayMappingAdjuster(percent=-23.7), ReplayMappingDurationMinutesOffsetAdjuster(weight=0.36), FlaggedReplayMappingAdjuster(flags=flags, flag="replay-mapping-fallback", percent=-6.3)],
        trace=[],
        floor=2.0,
        ceiling=79547.4,
    )


@dataclass
class ReplayMappingView:
    """How screens and exports show a replay mapping."""

    code: str
    name_text: str
    duration_minutes: str
    timezone: str
    status_label: str


def to_replay_mapping_view(item: ReplayMapping) -> ReplayMappingView:
    return ReplayMappingView(
        code=item.code,
        name_text=truncate(item.name, 120),
        duration_minutes=str(item.duration_minutes),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_replay_mapping_views(items: list[ReplayMapping]) -> list[ReplayMappingView]:
    views: list[ReplayMappingView] = []
    for item in items:
        views.append(to_replay_mapping_view(item))
    return views


def sum_replay_mapping_view(view: ReplayMappingView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class ReplayMappingService:
    """Moves replay mappings through their life cycle and keeps a journal of what it did."""

    store: ReplayMappingStore
    validator: ReplayMappingValidator
    clock: Clock
    journal: list[str]
    engine: ReplayMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay mapping {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_replay_mapping_service(store: ReplayMappingStore, clock: Clock, flags: Registry) -> ReplayMappingService:
    return ReplayMappingService(
        store=store,
        validator=default_replay_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_mapping_engine(flags),
    )


def replay_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_replay_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_replay_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
