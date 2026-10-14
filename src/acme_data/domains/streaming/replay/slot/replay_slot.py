"""Replay slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ReplaySlotStatus(StrEnum):
    """Where a replay slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ReplaySlot:
    """One replay slot, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    model_id: str
    batch_size: int
    region: str
    feature_name: str
    country: str
    timezone: str
    status: ReplaySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplaySlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ReplaySlotStatus) -> bool:
        match self.status:
            case ReplaySlotStatus.PROPOSED:
                return next_ == ReplaySlotStatus.APPROVED or next_ == ReplaySlotStatus.REJECTED
            case ReplaySlotStatus.APPROVED:
                match next_:
                    case ReplaySlotStatus.WITHDRAWN:
                        return True
                return False
            case ReplaySlotStatus.REJECTED:
                match next_:
                    case ReplaySlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ReplaySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'replay slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> ReplaySlot:
        return ReplaySlot(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            model_id=self.model_id,
            batch_size=self.batch_size,
            region=self.region,
            feature_name=self.feature_name,
            country=self.country,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_replay_slot(code: str, label: str) -> ReplaySlot:
    """Starts a replay slot in status proposed."""
    return ReplaySlot(
        code=code,
        label=label,
        owner_id="",
        model_id="",
        batch_size=0,
        region="",
        feature_name="",
        country="",
        timezone="",
        status=ReplaySlotStatus.PROPOSED,
    )


class ReplaySlotRule(Protocol):
    """A rule a replay slot must pass. Check returns its problems, or none."""

    def check(self, item: ReplaySlot) -> list[str]: ...


@dataclass
class ReplaySlotRequiredLabelRule:
    message: str

    def check(self, item: ReplaySlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySlotCodePrefixRule:
    prefix: str

    def check(self, item: ReplaySlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplaySlotModelIdLengthRule:
    max_length: int

    def check(self, item: ReplaySlot) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplaySlotRequiredModelIdRule:
    message: str

    def check(self, item: ReplaySlot) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySlotValidator:
    """Runs every rule of a replay slot."""

    rules: list[ReplaySlotRule]

    def validate(self, item: ReplaySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplaySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplaySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_slot_validator() -> ReplaySlotValidator:
    return ReplaySlotValidator(
        rules=[ReplaySlotRequiredLabelRule(message="replay slot needs a value"), ReplaySlotCodePrefixRule(prefix="Q"), ReplaySlotModelIdLengthRule(max_length=3600), ReplaySlotRequiredModelIdRule(message="replay slot needs a value")],
    )


class ReplaySlotStore(Protocol):
    """Keeps replay slots by code."""

    def find(self, code: str) -> ReplaySlot | None: ...

    def save(self, item: ReplaySlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplaySlot]: ...


@dataclass
class MemoryReplaySlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplaySlot]
    order: list[str]

    def find(self, code: str) -> ReplaySlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplaySlot) -> None:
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

    def list(self) -> list[ReplaySlot]:
        out: list[ReplaySlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_slot_store() -> ReplaySlotStore:
    return MemoryReplaySlotStore(items={}, order=[])


@dataclass
class CachedReplaySlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplaySlotStore
    entries: dict[str, ReplaySlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplaySlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplaySlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplaySlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplaySlot]:
        return self.inner.list()


def new_cached_replay_slot_store(inner: MemoryReplaySlotStore, ttl: int, clock: Clock) -> ReplaySlotStore:
    return CachedReplaySlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplaySlotQuery:
    """Selects replay slots. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplaySlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplaySlot]) -> list[ReplaySlot]:
        matched: list[ReplaySlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_slots(store: ReplaySlotStore, query: ReplaySlotQuery) -> list[ReplaySlot]:
    return query.apply(store.list())


class ReplaySlotAdjuster(Protocol):
    """One step of the replay slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplaySlot, value: float) -> float: ...


@dataclass
class RoundingReplaySlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplaySlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentReplaySlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplaySlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionReplaySlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ReplaySlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplaySlotBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ReplaySlot, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FlaggedReplaySlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplaySlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplaySlotEngine:
    """Runs the replay slot steps in order and keeps a trace of each."""

    steps: list[ReplaySlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplaySlot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplaySlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_slot_engine(flags: Registry) -> ReplaySlotEngine:
    return ReplaySlotEngine(
        steps=[RoundingReplaySlotAdjuster(step=0.1), PercentReplaySlotAdjuster(percent=-4.0), RegionReplaySlotAdjuster(factors={"east": 0.94, "online": 1.28, "central": 1.11}), ReplaySlotBatchSizeOffsetAdjuster(weight=0.86), FlaggedReplaySlotAdjuster(flags=flags, flag="replay-slot-scheduled", percent=6.0)],
        trace=[],
        floor=2.6,
        ceiling=83709.9,
    )


@dataclass
class ReplaySlotView:
    """How screens and exports show a replay slot."""

    code: str
    label_text: str
    owner_id_text: str
    model_id_text: str
    batch_size: str
    region: str
    feature_name: str
    country: str
    timezone: str
    status_label: str


def to_replay_slot_view(item: ReplaySlot) -> ReplaySlotView:
    return ReplaySlotView(
        code=truncate(item.code, 64),
        label_text=item.label,
        owner_id_text=item.owner_id,
        model_id_text=item.model_id,
        batch_size=str(item.batch_size),
        region=truncate(item.region, 80),
        feature_name=item.feature_name,
        country=item.country,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_replay_slot_views(items: list[ReplaySlot]) -> list[ReplaySlotView]:
    views: list[ReplaySlotView] = []
    for item in items:
        views.append(to_replay_slot_view(item))
    return views


def sum_replay_slot_view(view: ReplaySlotView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class ReplaySlotWorkflow:
    """Moves replay slots through their life cycle and keeps a journal of what it did."""

    store: ReplaySlotStore
    validator: ReplaySlotValidator
    clock: Clock
    journal: list[str]
    engine: ReplaySlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplaySlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplaySlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay slot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_replay_slot_workflow(store: ReplaySlotStore, clock: Clock, flags: Registry) -> ReplaySlotWorkflow:
    return ReplaySlotWorkflow(
        store=store,
        validator=default_replay_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_slot_engine(flags),
    )


def merge_replay_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_replay_slot(score: float) -> str:
    """Names the band a replay slot score falls in."""
    if score < 35.9:
        return "ok"
    if score < 98.2:
        return "minimal"
    return "critical"


def replay_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38532.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38532.0:
            break
        spent += amount
        accepted += 1
    return accepted
