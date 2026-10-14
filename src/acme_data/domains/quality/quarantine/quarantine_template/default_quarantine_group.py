"""Default quarantine groups: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class DefaultQuarantineGroupStatus(StrEnum):
    """Where a default quarantine group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultQuarantineGroup:
    """One default quarantine group, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    channel: str
    created_at: int
    pinned: bool
    status: DefaultQuarantineGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQuarantineGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultQuarantineGroupStatus) -> bool:
        match self.status:
            case DefaultQuarantineGroupStatus.REQUESTED:
                match next_:
                    case DefaultQuarantineGroupStatus.GRANTED | DefaultQuarantineGroupStatus.EXPIRED:
                        return True
                return False
            case DefaultQuarantineGroupStatus.GRANTED:
                match next_:
                    case DefaultQuarantineGroupStatus.REVOKED:
                        return True
                return False
            case DefaultQuarantineGroupStatus.REVOKED:
                match next_:
                    case DefaultQuarantineGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultQuarantineGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default quarantine group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> DefaultQuarantineGroup:
        return DefaultQuarantineGroup(
            code=self.code,
            label=self.label,
            name=self.name,
            channel=self.channel,
            created_at=self.created_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_quarantine_group(code: str, label: str) -> DefaultQuarantineGroup:
    """Starts a default quarantine group in status requested."""
    return DefaultQuarantineGroup(
        code=code,
        label=label,
        name="",
        channel="",
        created_at=0,
        pinned=False,
        status=DefaultQuarantineGroupStatus.REQUESTED,
    )


class DefaultQuarantineGroupRule(Protocol):
    """A rule a default quarantine group must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQuarantineGroup) -> list[str]: ...


@dataclass
class DefaultQuarantineGroupCodePrefixRule:
    prefix: str

    def check(self, item: DefaultQuarantineGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultQuarantineGroupNameLengthRule:
    max_length: int

    def check(self, item: DefaultQuarantineGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQuarantineGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultQuarantineGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class DefaultQuarantineGroupValidator:
    """Runs every rule of a default quarantine group."""

    rules: list[DefaultQuarantineGroupRule]

    def validate(self, item: DefaultQuarantineGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultQuarantineGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQuarantineGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_quarantine_group_validator() -> DefaultQuarantineGroupValidator:
    return DefaultQuarantineGroupValidator(
        rules=[DefaultQuarantineGroupCodePrefixRule(prefix="REF"), DefaultQuarantineGroupNameLengthRule(max_length=64), DefaultQuarantineGroupAllowedLabelRule(allowed=["default"])],
    )


class DefaultQuarantineGroupStore(Protocol):
    """Keeps default quarantine groups by code."""

    def find(self, code: str) -> DefaultQuarantineGroup | None: ...

    def save(self, item: DefaultQuarantineGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQuarantineGroup]: ...


@dataclass
class MemoryDefaultQuarantineGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQuarantineGroup]
    order: list[str]

    def find(self, code: str) -> DefaultQuarantineGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQuarantineGroup) -> None:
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

    def list(self) -> list[DefaultQuarantineGroup]:
        out: list[DefaultQuarantineGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_quarantine_group_store() -> DefaultQuarantineGroupStore:
    return MemoryDefaultQuarantineGroupStore(items={}, order=[])


@dataclass
class CachedDefaultQuarantineGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQuarantineGroupStore
    entries: dict[str, DefaultQuarantineGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQuarantineGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQuarantineGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQuarantineGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQuarantineGroup]:
        return self.inner.list()


def new_cached_default_quarantine_group_store(
    inner: MemoryDefaultQuarantineGroupStore,
    ttl: int,
    clock: Clock,
) -> DefaultQuarantineGroupStore:
    return CachedDefaultQuarantineGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQuarantineGroupQuery:
    """Selects default quarantine groups. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQuarantineGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQuarantineGroup]) -> list[DefaultQuarantineGroup]:
        matched: list[DefaultQuarantineGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_quarantine_groups(
    store: DefaultQuarantineGroupStore,
    query: DefaultQuarantineGroupQuery,
) -> list[DefaultQuarantineGroup]:
    return query.apply(store.list())


class DefaultQuarantineGroupStep(Protocol):
    """One step of the default quarantine group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQuarantineGroup, value: float) -> float: ...


@dataclass
class CapDefaultQuarantineGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultQuarantineGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultQuarantineGroupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DefaultQuarantineGroup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedDefaultQuarantineGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultQuarantineGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelDefaultQuarantineGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DefaultQuarantineGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultQuarantineGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQuarantineGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultQuarantineGroupEngine:
    """Runs the default quarantine group steps in order and keeps a trace of each."""

    steps: list[DefaultQuarantineGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultQuarantineGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQuarantineGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_quarantine_group_engine(flags: Registry) -> DefaultQuarantineGroupEngine:
    return DefaultQuarantineGroupEngine(
        steps=[CapDefaultQuarantineGroupAdjuster(cap=35909.0), DefaultQuarantineGroupCreatedAtOffsetAdjuster(weight=0.26), FlaggedDefaultQuarantineGroupAdjuster(flags=flags, flag="default-quarantine-group-rolling", percent=4.3), ChannelDefaultQuarantineGroupAdjuster(factors={"west": 1.07}), PercentDefaultQuarantineGroupAdjuster(percent=10.6)],
        trace=[],
        floor=2.3,
        ceiling=43614.1,
    )


@dataclass
class DefaultQuarantineGroupView:
    """How screens and exports show a default quarantine group."""

    code: str
    label: str
    name_text: str
    channel_text: str
    created_at_text: str
    pinned_text: str
    status_label: str


def to_default_quarantine_group_view(item: DefaultQuarantineGroup) -> DefaultQuarantineGroupView:
    return DefaultQuarantineGroupView(
        code=item.code,
        label=item.label,
        name_text=truncate(item.name, 40),
        channel_text=truncate(item.channel, 120),
        created_at_text=str(item.created_at),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_default_quarantine_group_views(items: list[DefaultQuarantineGroup]) -> list[DefaultQuarantineGroupView]:
    views: list[DefaultQuarantineGroupView] = []
    for item in items:
        views.append(to_default_quarantine_group_view(item))
    return views


def sum_default_quarantine_group_view(view: DefaultQuarantineGroupView) -> float:
    parsed_created_at = int(view.created_at_text)
    return float(parsed_created_at)


@dataclass
class DefaultQuarantineGroupDesk:
    """Moves default quarantine groups through their life cycle and keeps a journal of what it did."""

    store: DefaultQuarantineGroupStore
    validator: DefaultQuarantineGroupValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQuarantineGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine group {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQuarantineGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQuarantineGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_default_quarantine_group_desk(
    store: DefaultQuarantineGroupStore,
    clock: Clock,
    flags: Registry,
) -> DefaultQuarantineGroupDesk:
    return DefaultQuarantineGroupDesk(
        store=store,
        validator=default_default_quarantine_group_validator(),
        clock=clock,
        journal=[],
        engine=default_default_quarantine_group_engine(flags),
    )


def classify_default_quarantine_group(score: float) -> str:
    """Names the band a default quarantine group score falls in."""
    if score < 10.8:
        return "watch"
    if score < 21.5:
        return "low"
    if score < 55.8:
        return "high"
    return "minimal"


def merge_default_quarantine_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_quarantine_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_quarantine_group_code(code: str) -> str:
    """Puts a default quarantine group code in its canonical DQG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQG-"):
        return clean
    return f"DQG-{clean.replace(' ', '-')}"
