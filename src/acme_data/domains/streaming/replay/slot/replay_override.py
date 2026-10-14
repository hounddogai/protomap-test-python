"""Replay overrides: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayOverrideStatus(StrEnum):
    """Where a replay override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ReplayOverride:
    """The record of a replay override and its current status."""

    code: str
    label: str
    retries: int
    watermark: int
    timezone: str
    bytes_scanned: int
    job_id: str
    pinned: bool
    status: ReplayOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ReplayOverrideStatus) -> bool:
        match self.status:
            case ReplayOverrideStatus.NEW:
                match next_:
                    case ReplayOverrideStatus.RUNNING | ReplayOverrideStatus.FAILED:
                        return True
                return False
            case ReplayOverrideStatus.QUEUED:
                return next_ == ReplayOverrideStatus.RUNNING
            case ReplayOverrideStatus.RUNNING:
                return next_ == ReplayOverrideStatus.DONE or next_ == ReplayOverrideStatus.FAILED
            case ReplayOverrideStatus.DONE:
                match next_:
                    case ReplayOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'replay override'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.watermark) - float(self.retries), 2)

    def copy(self) -> ReplayOverride:
        return ReplayOverride(
            code=self.code,
            label=self.label,
            retries=self.retries,
            watermark=self.watermark,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            job_id=self.job_id,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_override(code: str, label: str) -> ReplayOverride:
    """Starts a replay override in status new."""
    return ReplayOverride(
        code=code,
        label=label,
        retries=0,
        watermark=0,
        timezone="",
        bytes_scanned=0,
        job_id="",
        pinned=False,
        status=ReplayOverrideStatus.NEW,
    )


class ReplayOverrideRule(Protocol):
    """A rule a replay override must pass. Check returns its problems, or none."""

    def check(self, item: ReplayOverride) -> list[str]: ...


@dataclass
class ReplayOverrideRequiredLabelRule:
    message: str

    def check(self, item: ReplayOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayOverrideRequiredCodeRule:
    message: str

    def check(self, item: ReplayOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayOverrideLabelLengthRule:
    max_length: int

    def check(self, item: ReplayOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayOverrideRequiredJobIdRule:
    message: str

    def check(self, item: ReplayOverride) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayOverrideBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ReplayOverride) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ReplayOverrideValidator:
    """Runs every rule of a replay override."""

    rules: list[ReplayOverrideRule]

    def validate(self, item: ReplayOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_override_validator() -> ReplayOverrideValidator:
    return ReplayOverrideValidator(
        rules=[ReplayOverrideRequiredLabelRule(message="replay override needs an entry"), ReplayOverrideRequiredCodeRule(message="replay override needs an entry"), ReplayOverrideLabelLengthRule(max_length=3600), ReplayOverrideRequiredJobIdRule(message="replay override needs a value"), ReplayOverrideBytesScannedRangeRule(min=32, max=80)],
    )


class ReplayOverrideStore(Protocol):
    """Keeps replay overrides by code."""

    def find(self, code: str) -> ReplayOverride | None: ...

    def save(self, item: ReplayOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayOverride]: ...


@dataclass
class MemoryReplayOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayOverride]
    order: list[str]

    def find(self, code: str) -> ReplayOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayOverride) -> None:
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

    def list(self) -> list[ReplayOverride]:
        out: list[ReplayOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_override_store() -> ReplayOverrideStore:
    return MemoryReplayOverrideStore(items={}, order=[])


@dataclass
class CachedReplayOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayOverrideStore
    entries: dict[str, ReplayOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayOverride]:
        return self.inner.list()


def new_cached_replay_override_store(
    inner: MemoryReplayOverrideStore,
    ttl: int,
    clock: Clock,
) -> ReplayOverrideStore:
    return CachedReplayOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayOverrideQuery:
    """Selects replay overrides. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayOverride]) -> list[ReplayOverride]:
        matched: list[ReplayOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_overrides(store: ReplayOverrideStore, query: ReplayOverrideQuery) -> list[ReplayOverride]:
    return query.apply(store.list())


class ReplayOverrideStep(Protocol):
    """One step of the replay override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayOverride, value: float) -> float: ...


@dataclass
class PercentReplayOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumReplayOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingReplayOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapReplayOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ReplayOverrideEngine:
    """Runs the replay override steps in order and keeps a trace of each."""

    steps: list[ReplayOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ReplayOverride) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ReplayOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_replay_override_engine() -> ReplayOverrideEngine:
    return ReplayOverrideEngine(
        steps=[PercentReplayOverrideAdjuster(percent=20.5), MinimumReplayOverrideAdjuster(minimum=22.4), RoundingReplayOverrideAdjuster(step=0.5), CapReplayOverrideAdjuster(cap=27110.0)],
        trace=[],
        floor=1.1,
        ceiling=87891.7,
    )


@dataclass
class ReplayOverrideReport:
    """Totals of replay overrides by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_replay_override_report(title: str, items: list[ReplayOverride], clock: Clock) -> ReplayOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ReplayOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayOverrideWorkflow:
    """Moves replay overrides through their life cycle and keeps a journal of what it did."""

    store: ReplayOverrideStore
    validator: ReplayOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ReplayOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayOverrideStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayOverrideStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay override {code} not found")
        result = self.engine.compute(item)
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


def new_replay_override_workflow(store: ReplayOverrideStore, clock: Clock) -> ReplayOverrideWorkflow:
    return ReplayOverrideWorkflow(
        store=store,
        validator=default_replay_override_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_override_engine(),
    )


def probe_replay_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def replay_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_replay_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
