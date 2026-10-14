"""Rolling parameter segments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RollingParameterSegmentStatus(StrEnum):
    """Where a rolling parameter segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingParameterSegment:
    """A rolling parameter segment. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    partition: str
    notes: str
    contact_email: str
    tags: list[str]
    freshness_hours: int
    timezone: str
    reviewer: str
    limit: int
    status: RollingParameterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingParameterSegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingParameterSegmentStatus) -> bool:
        match self.status:
            case RollingParameterSegmentStatus.PROPOSED:
                return next_ == RollingParameterSegmentStatus.APPROVED
            case RollingParameterSegmentStatus.APPROVED:
                match next_:
                    case RollingParameterSegmentStatus.REJECTED:
                        return True
                return False
            case RollingParameterSegmentStatus.REJECTED:
                match next_:
                    case RollingParameterSegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingParameterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling parameter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.limit) * self.null_ratio, 2)

    def copy(self) -> RollingParameterSegment:
        return RollingParameterSegment(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            partition=self.partition,
            notes=self.notes,
            contact_email=self.contact_email,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            reviewer=self.reviewer,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_parameter_segment(code: str, name: str) -> RollingParameterSegment:
    """Starts a rolling parameter segment in status proposed."""
    return RollingParameterSegment(
        code=code,
        name=name,
        null_ratio=0.0,
        partition="",
        notes="",
        contact_email="",
        tags=[],
        freshness_hours=0,
        timezone="",
        reviewer="",
        limit=0,
        status=RollingParameterSegmentStatus.PROPOSED,
    )


class RollingParameterSegmentRule(Protocol):
    """A rule a rolling parameter segment must pass. Check returns its problems, or none."""

    def check(self, item: RollingParameterSegment) -> list[str]: ...


@dataclass
class RollingParameterSegmentRequiredNotesRule:
    message: str

    def check(self, item: RollingParameterSegment) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingParameterSegmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RollingParameterSegment) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class RollingParameterSegmentCodePrefixRule:
    prefix: str

    def check(self, item: RollingParameterSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingParameterSegmentCodeLengthRule:
    max_length: int

    def check(self, item: RollingParameterSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingParameterSegmentNotesLengthRule:
    max_length: int

    def check(self, item: RollingParameterSegment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingParameterSegmentValidator:
    """Runs every rule of a rolling parameter segment."""

    rules: list[RollingParameterSegmentRule]

    def validate(self, item: RollingParameterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingParameterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingParameterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_parameter_segment_validator() -> RollingParameterSegmentValidator:
    return RollingParameterSegmentValidator(
        rules=[RollingParameterSegmentRequiredNotesRule(message="rolling parameter segment needs this field"), RollingParameterSegmentFreshnessHoursRangeRule(min=32, max=32), RollingParameterSegmentCodePrefixRule(prefix="X"), RollingParameterSegmentCodeLengthRule(max_length=3600), RollingParameterSegmentNotesLengthRule(max_length=80)],
    )


class RollingParameterSegmentStore(Protocol):
    """Keeps rolling parameter segments by code."""

    def find(self, code: str) -> RollingParameterSegment | None: ...

    def save(self, item: RollingParameterSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingParameterSegment]: ...


@dataclass
class MemoryRollingParameterSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingParameterSegment]
    order: list[str]

    def find(self, code: str) -> RollingParameterSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingParameterSegment) -> None:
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

    def list(self) -> list[RollingParameterSegment]:
        out: list[RollingParameterSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_parameter_segment_store() -> RollingParameterSegmentStore:
    return MemoryRollingParameterSegmentStore(items={}, order=[])


@dataclass
class CachedRollingParameterSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingParameterSegmentStore
    entries: dict[str, RollingParameterSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingParameterSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingParameterSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingParameterSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingParameterSegment]:
        return self.inner.list()


def new_cached_rolling_parameter_segment_store(
    inner: MemoryRollingParameterSegmentStore,
    ttl: int,
    clock: Clock,
) -> RollingParameterSegmentStore:
    return CachedRollingParameterSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingParameterSegmentQuery:
    """Selects rolling parameter segments. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingParameterSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingParameterSegment]) -> list[RollingParameterSegment]:
        matched: list[RollingParameterSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_parameter_segments(
    store: RollingParameterSegmentStore,
    query: RollingParameterSegmentQuery,
) -> list[RollingParameterSegment]:
    return query.apply(store.list())


class RollingParameterSegmentAdjuster(Protocol):
    """One step of the rolling parameter segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingParameterSegment, value: float) -> float: ...


@dataclass
class FlaggedRollingParameterSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingParameterSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingParameterSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingParameterSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingParameterSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingParameterSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingParameterSegmentEngine:
    """Runs the rolling parameter segment steps in order and keeps a trace of each."""

    steps: list[RollingParameterSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingParameterSegment) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[RollingParameterSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_parameter_segment_engine(flags: Registry) -> RollingParameterSegmentEngine:
    return RollingParameterSegmentEngine(
        steps=[FlaggedRollingParameterSegmentAdjuster(flags=flags, flag="rolling-parameter-segment-default", percent=5.3), CapRollingParameterSegmentAdjuster(cap=5661.0), RoundingRollingParameterSegmentAdjuster(step=0.25)],
        trace=[],
        floor=0.0,
        ceiling=31726.3,
    )


@dataclass
class RollingParameterSegmentView:
    """How screens and exports show a rolling parameter segment."""

    code: str
    name: str
    null_ratio: str
    partition: str
    notes_text: str
    contact_email: str
    freshness_hours: str
    timezone: str
    reviewer: str
    limit: str
    status_label: str


def to_rolling_parameter_segment_view(item: RollingParameterSegment) -> RollingParameterSegmentView:
    return RollingParameterSegmentView(
        code=item.code,
        name=truncate(item.name, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        partition=item.partition,
        notes_text=item.notes,
        contact_email=truncate(item.contact_email, 80),
        freshness_hours=str(item.freshness_hours),
        timezone=item.timezone,
        reviewer=item.reviewer,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_parameter_segment_views(items: list[RollingParameterSegment]) -> list[RollingParameterSegmentView]:
    views: list[RollingParameterSegmentView] = []
    for item in items:
        views.append(to_rolling_parameter_segment_view(item))
    return views


def sum_rolling_parameter_segment_view(view: RollingParameterSegmentView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_limit = int(view.limit)
    return parsed_null_ratio + float(parsed_freshness_hours) + float(parsed_limit)


@dataclass
class RollingParameterSegmentWorkflow:
    """Moves rolling parameter segments through their life cycle and keeps a journal of what it did."""

    store: RollingParameterSegmentStore
    validator: RollingParameterSegmentValidator
    clock: Clock
    journal: list[str]
    engine: RollingParameterSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingParameterSegmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingParameterSegmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling parameter segment {code} not found")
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


def new_rolling_parameter_segment_workflow(
    store: RollingParameterSegmentStore,
    clock: Clock,
    flags: Registry,
) -> RollingParameterSegmentWorkflow:
    return RollingParameterSegmentWorkflow(
        store=store,
        validator=default_rolling_parameter_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_parameter_segment_engine(flags),
    )


def rolling_parameter_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def rolling_parameter_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rolling_parameter_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
