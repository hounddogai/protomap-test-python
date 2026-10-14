"""Replay cycles: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.window.consumer_lag_group import normalize_consumer_lag_group_code
from acme_data.domains.streaming.consumer_lag.window.consumer_lag_window import ConsumerLagWindow
from acme_data.domains.streaming.schema.schedule.schema_schedule import schema_schedule_weight
from acme_data.domains.streaming.schema.schedule.strict_schema_draft import StrictSchemaDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ReplayCycleStatus(StrEnum):
    """Where a replay cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayCycle:
    """One replay cycle, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    job_id: str
    external_ref: str
    sequence: int
    score: float
    version: int
    revision: int
    locale: str
    sample_rate: float
    status: ReplayCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayCycleStatus) -> bool:
        match self.status:
            case ReplayCycleStatus.NEW:
                match next_:
                    case ReplayCycleStatus.DONE | ReplayCycleStatus.FAILED:
                        return True
                return False
            case ReplayCycleStatus.QUEUED:
                match next_:
                    case ReplayCycleStatus.FAILED:
                        return True
                return False
            case ReplayCycleStatus.RUNNING:
                return next_ == ReplayCycleStatus.DONE
            case ReplayCycleStatus.DONE:
                match next_:
                    case ReplayCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'replay cycle'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.score - float(self.revision), 2)

    def copy(self) -> ReplayCycle:
        return ReplayCycle(
            code=self.code,
            label=self.label,
            channel=self.channel,
            job_id=self.job_id,
            external_ref=self.external_ref,
            sequence=self.sequence,
            score=self.score,
            version=self.version,
            revision=self.revision,
            locale=self.locale,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_replay_cycle(code: str, label: str) -> ReplayCycle:
    """Starts a replay cycle in status new."""
    return ReplayCycle(
        code=code,
        label=label,
        channel="",
        job_id="",
        external_ref="",
        sequence=0,
        score=0.0,
        version=0,
        revision=0,
        locale="",
        sample_rate=0.0,
        status=ReplayCycleStatus.NEW,
    )


class ReplayCycleRule(Protocol):
    """A rule a replay cycle must pass. Check returns its problems, or none."""

    def check(self, item: ReplayCycle) -> list[str]: ...


@dataclass
class ReplayCycleChannelLengthRule:
    max_length: int

    def check(self, item: ReplayCycle) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayCycleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ReplayCycle) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ReplayCycleRequiredJobIdRule:
    message: str

    def check(self, item: ReplayCycle) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayCycleCodeLengthRule:
    max_length: int

    def check(self, item: ReplayCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayCycleRequiredLabelRule:
    message: str

    def check(self, item: ReplayCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayCycleValidator:
    """Runs every rule of a replay cycle."""

    rules: list[ReplayCycleRule]

    def validate(self, item: ReplayCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_cycle_validator() -> ReplayCycleValidator:
    return ReplayCycleValidator(
        rules=[ReplayCycleChannelLengthRule(max_length=255), ReplayCycleRevisionRangeRule(min=1000, max=3600), ReplayCycleRequiredJobIdRule(message="replay cycle needs an entry"), ReplayCycleCodeLengthRule(max_length=120), ReplayCycleRequiredLabelRule(message="replay cycle needs a value")],
    )


class ReplayCycleStore(Protocol):
    """Keeps replay cycles by code."""

    def find(self, code: str) -> ReplayCycle | None: ...

    def save(self, item: ReplayCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayCycle]: ...


@dataclass
class MemoryReplayCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayCycle]
    order: list[str]

    def find(self, code: str) -> ReplayCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayCycle) -> None:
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

    def list(self) -> list[ReplayCycle]:
        out: list[ReplayCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_cycle_store() -> ReplayCycleStore:
    return MemoryReplayCycleStore(items={}, order=[])


@dataclass
class CachedReplayCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayCycleStore
    entries: dict[str, ReplayCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayCycle]:
        return self.inner.list()


def new_cached_replay_cycle_store(inner: MemoryReplayCycleStore, ttl: int, clock: Clock) -> ReplayCycleStore:
    return CachedReplayCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayCycleQuery:
    """Selects replay cycles. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayCycle]) -> list[ReplayCycle]:
        matched: list[ReplayCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_cycles(store: ReplayCycleStore, query: ReplayCycleQuery) -> list[ReplayCycle]:
    return query.apply(store.list())


class ReplayCycleModifier(Protocol):
    """One step of the replay cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayCycle, value: float) -> float: ...


@dataclass
class RoundingReplayCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapReplayCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelReplayCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ReplayCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumReplayCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ReplayCycleRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ReplayCycle, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedReplayCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayCycleEngine:
    """Runs the replay cycle steps in order and keeps a trace of each."""

    steps: list[ReplayCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayCycle) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ReplayCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_cycle_engine(flags: Registry) -> ReplayCycleEngine:
    return ReplayCycleEngine(
        steps=[RoundingReplayCycleAdjuster(step=0.25), CapReplayCycleAdjuster(cap=16247.0), ChannelReplayCycleAdjuster(factors={"west": 1.02, "south": 0.8}), MinimumReplayCycleAdjuster(minimum=14.8), ReplayCycleRevisionOffsetAdjuster(weight=1.32), FlaggedReplayCycleAdjuster(flags=flags, flag="replay-cycle-fallback", percent=8.7)],
        trace=[],
        floor=2.8,
        ceiling=2813.9,
    )


@dataclass
class ReplayCycleDesk:
    """Moves replay cycles through their life cycle and keeps a journal of what it did."""

    store: ReplayCycleStore
    validator: ReplayCycleValidator
    clock: Clock
    journal: list[str]
    engine: ReplayCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayCycleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayCycleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay cycle {code} not found")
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


def new_replay_cycle_desk(store: ReplayCycleStore, clock: Clock, flags: Registry) -> ReplayCycleDesk:
    return ReplayCycleDesk(
        store=store,
        validator=default_replay_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_cycle_engine(flags),
    )


def replay_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_replay_cycle_code(code: str) -> str:
    """Puts a replay cycle code in its canonical RC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RC-"):
        return clean
    return f"RC-{clean.replace(' ', '-')}"


def summarize_consumer_lag_windows_for_cycle(items: list[ConsumerLagWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_replay_cycles_from_window(items: list[ConsumerLagWindow]) -> list[ReplayCycle]:
    out: list[ReplayCycle] = []
    for item in items:
        derived = new_replay_cycle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_replay_cycle(item: ReplayCycle) -> str:
    return normalize_consumer_lag_group_code(item.code)


def summarize_strict_schema_drafts_for_cycle(items: list[StrictSchemaDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_replay_cycles_from_draft(items: list[StrictSchemaDraft]) -> list[ReplayCycle]:
    out: list[ReplayCycle] = []
    for item in items:
        derived = new_replay_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_replay_cycle(item: ReplayCycle) -> float:
    return schema_schedule_weight(2, True)
