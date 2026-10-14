"""Manual parameter groups: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.item.adaptive_schedule_quota import AdaptiveScheduleQuota
from acme_data.domains.notebooks.schedule.item.scheduled_schedule_quota import (
    normalize_scheduled_schedule_quota_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualParameterGroupStatus(StrEnum):
    """Where a manual parameter group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualParameterGroup:
    """One manual parameter group, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    limit: int
    duration_minutes: int
    currency: str
    name: str
    status: ManualParameterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualParameterGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualParameterGroupStatus) -> bool:
        match self.status:
            case ManualParameterGroupStatus.IDLE:
                match next_:
                    case ManualParameterGroupStatus.READY:
                        return True
                return False
            case ManualParameterGroupStatus.WARMING:
                match next_:
                    case ManualParameterGroupStatus.DRAINING | ManualParameterGroupStatus.STOPPED:
                        return True
                return False
            case ManualParameterGroupStatus.READY:
                return next_ == ManualParameterGroupStatus.DRAINING
            case ManualParameterGroupStatus.DRAINING:
                return next_ == ManualParameterGroupStatus.STOPPED
        return False

    def move_to(self, next_: ManualParameterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual parameter group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.limit) * float(self.duration_minutes), 2)

    def copy(self) -> ManualParameterGroup:
        return ManualParameterGroup(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            currency=self.currency,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_parameter_group(code: str, label: str) -> ManualParameterGroup:
    """Starts a manual parameter group in status idle."""
    return ManualParameterGroup(
        code=code,
        label=label,
        owner_team="",
        limit=0,
        duration_minutes=0,
        currency="",
        name="",
        status=ManualParameterGroupStatus.IDLE,
    )


class ManualParameterGroupRule(Protocol):
    """A rule a manual parameter group must pass. Check returns its problems, or none."""

    def check(self, item: ManualParameterGroup) -> list[str]: ...


@dataclass
class ManualParameterGroupCodePrefixRule:
    prefix: str

    def check(self, item: ManualParameterGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualParameterGroupRequiredLabelRule:
    message: str

    def check(self, item: ManualParameterGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualParameterGroupLimitRangeRule:
    min: int
    max: int

    def check(self, item: ManualParameterGroup) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualParameterGroupLabelLengthRule:
    max_length: int

    def check(self, item: ManualParameterGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualParameterGroupValidator:
    """Runs every rule of a manual parameter group."""

    rules: list[ManualParameterGroupRule]

    def validate(self, item: ManualParameterGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualParameterGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualParameterGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_parameter_group_validator() -> ManualParameterGroupValidator:
    return ManualParameterGroupValidator(
        rules=[ManualParameterGroupCodePrefixRule(prefix="OPS"), ManualParameterGroupRequiredLabelRule(message="manual parameter group needs a value"), ManualParameterGroupLimitRangeRule(min=16, max=86400), ManualParameterGroupLabelLengthRule(max_length=255)],
    )


class ManualParameterGroupStore(Protocol):
    """Keeps manual parameter groups by code."""

    def find(self, code: str) -> ManualParameterGroup | None: ...

    def save(self, item: ManualParameterGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualParameterGroup]: ...


@dataclass
class MemoryManualParameterGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualParameterGroup]
    order: list[str]

    def find(self, code: str) -> ManualParameterGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualParameterGroup) -> None:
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

    def list(self) -> list[ManualParameterGroup]:
        out: list[ManualParameterGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_parameter_group_store() -> ManualParameterGroupStore:
    return MemoryManualParameterGroupStore(items={}, order=[])


@dataclass
class CachedManualParameterGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualParameterGroupStore
    entries: dict[str, ManualParameterGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualParameterGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualParameterGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualParameterGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualParameterGroup]:
        return self.inner.list()


def new_cached_manual_parameter_group_store(
    inner: MemoryManualParameterGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualParameterGroupStore:
    return CachedManualParameterGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualParameterGroupQuery:
    """Selects manual parameter groups. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualParameterGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualParameterGroup]) -> list[ManualParameterGroup]:
        matched: list[ManualParameterGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_parameter_groups(
    store: ManualParameterGroupStore,
    query: ManualParameterGroupQuery,
) -> list[ManualParameterGroup]:
    return query.apply(store.list())


class ManualParameterGroupModifier(Protocol):
    """One step of the manual parameter group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualParameterGroup, value: float) -> float: ...


@dataclass
class PercentManualParameterGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualParameterGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualParameterGroupDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ManualParameterGroup, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapManualParameterGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualParameterGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualParameterGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualParameterGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualParameterGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualParameterGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualParameterGroupEngine:
    """Runs the manual parameter group steps in order and keeps a trace of each."""

    steps: list[ManualParameterGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualParameterGroup) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ManualParameterGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_parameter_group_engine(flags: Registry) -> ManualParameterGroupEngine:
    return ManualParameterGroupEngine(
        steps=[PercentManualParameterGroupAdjuster(percent=-6.1), ManualParameterGroupDurationMinutesOffsetAdjuster(weight=0.67), CapManualParameterGroupAdjuster(cap=43664.0), FlaggedManualParameterGroupAdjuster(flags=flags, flag="manual-parameter-group-regional", percent=-0.1), RoundingManualParameterGroupAdjuster(step=1.0)],
        trace=[],
        floor=1.9,
        ceiling=73838.4,
    )


@dataclass
class ManualParameterGroupManager:
    """Moves manual parameter groups through their life cycle and keeps a journal of what it did."""

    store: ManualParameterGroupStore
    validator: ManualParameterGroupValidator
    clock: Clock
    journal: list[str]
    engine: ManualParameterGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualParameterGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualParameterGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual parameter group {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_parameter_group_manager(
    store: ManualParameterGroupStore,
    clock: Clock,
    flags: Registry,
) -> ManualParameterGroupManager:
    return ManualParameterGroupManager(
        store=store,
        validator=default_manual_parameter_group_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_parameter_group_engine(flags),
    )


def probe_manual_parameter_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-parameter-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_parameter_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_manual_parameter_group_code(code: str) -> str:
    """Puts a manual parameter group code in its canonical MPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPG-"):
        return clean
    return f"MPG-{clean.replace(' ', '-')}"


def merge_manual_parameter_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_schedule_quotas_for_group(items: list[AdaptiveScheduleQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_manual_parameter_groups_from_quota(items: list[AdaptiveScheduleQuota]) -> list[ManualParameterGroup]:
    out: list[ManualParameterGroup] = []
    for item in items:
        derived = new_manual_parameter_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_manual_parameter_group(item: ManualParameterGroup) -> str:
    return normalize_scheduled_schedule_quota_code(item.code)
