"""Default quarantine baselines: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultQuarantineBaselineStatus(StrEnum):
    """Where a default quarantine baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultQuarantineBaseline:
    """A default quarantine baseline. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    segment: str
    pinned: bool
    approved: bool
    dataset_id: str
    visible: bool
    updated_at: int
    phone: str
    status: DefaultQuarantineBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQuarantineBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultQuarantineBaselineStatus) -> bool:
        match self.status:
            case DefaultQuarantineBaselineStatus.REQUESTED:
                match next_:
                    case DefaultQuarantineBaselineStatus.EXPIRED:
                        return True
                return False
            case DefaultQuarantineBaselineStatus.GRANTED:
                return next_ == DefaultQuarantineBaselineStatus.EXPIRED
            case DefaultQuarantineBaselineStatus.REVOKED:
                return next_ == DefaultQuarantineBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultQuarantineBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default quarantine baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'default quarantine baseline'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.floor_value + float(self.updated_at), 2)

    def copy(self) -> DefaultQuarantineBaseline:
        return DefaultQuarantineBaseline(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            segment=self.segment,
            pinned=self.pinned,
            approved=self.approved,
            dataset_id=self.dataset_id,
            visible=self.visible,
            updated_at=self.updated_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_quarantine_baseline(code: str, title: str) -> DefaultQuarantineBaseline:
    """Starts a default quarantine baseline in status requested."""
    return DefaultQuarantineBaseline(
        code=code,
        title=title,
        floor_value=0.0,
        segment="",
        pinned=False,
        approved=False,
        dataset_id="",
        visible=False,
        updated_at=0,
        phone="",
        status=DefaultQuarantineBaselineStatus.REQUESTED,
    )


class DefaultQuarantineBaselineRule(Protocol):
    """A rule a default quarantine baseline must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQuarantineBaseline) -> list[str]: ...


@dataclass
class DefaultQuarantineBaselineRequiredTitleRule:
    message: str

    def check(self, item: DefaultQuarantineBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQuarantineBaselineRequiredCodeRule:
    message: str

    def check(self, item: DefaultQuarantineBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQuarantineBaselineRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultQuarantineBaseline) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQuarantineBaselineSegmentLengthRule:
    max_length: int

    def check(self, item: DefaultQuarantineBaseline) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQuarantineBaselineTitleLengthRule:
    max_length: int

    def check(self, item: DefaultQuarantineBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQuarantineBaselineFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DefaultQuarantineBaseline) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DefaultQuarantineBaselineValidator:
    """Runs every rule of a default quarantine baseline."""

    rules: list[DefaultQuarantineBaselineRule]

    def validate(self, item: DefaultQuarantineBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQuarantineBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQuarantineBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_quarantine_baseline_validator() -> DefaultQuarantineBaselineValidator:
    return DefaultQuarantineBaselineValidator(
        rules=[DefaultQuarantineBaselineRequiredTitleRule(message="default quarantine baseline needs a value"), DefaultQuarantineBaselineRequiredCodeRule(message="default quarantine baseline needs an entry"), DefaultQuarantineBaselineRequiredDatasetIdRule(message="default quarantine baseline needs this field"), DefaultQuarantineBaselineSegmentLengthRule(max_length=80), DefaultQuarantineBaselineTitleLengthRule(max_length=32), DefaultQuarantineBaselineFloorValueRangeRule(min=8.6, max=2504.4)],
    )


class DefaultQuarantineBaselineStore(Protocol):
    """Keeps default quarantine baselines by code."""

    def find(self, code: str) -> DefaultQuarantineBaseline | None: ...

    def save(self, item: DefaultQuarantineBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQuarantineBaseline]: ...


@dataclass
class MemoryDefaultQuarantineBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQuarantineBaseline]
    order: list[str]

    def find(self, code: str) -> DefaultQuarantineBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQuarantineBaseline) -> None:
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

    def list(self) -> list[DefaultQuarantineBaseline]:
        out: list[DefaultQuarantineBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_quarantine_baseline_store() -> DefaultQuarantineBaselineStore:
    return MemoryDefaultQuarantineBaselineStore(items={}, order=[])


@dataclass
class CachedDefaultQuarantineBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQuarantineBaselineStore
    entries: dict[str, DefaultQuarantineBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQuarantineBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQuarantineBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQuarantineBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQuarantineBaseline]:
        return self.inner.list()


def new_cached_default_quarantine_baseline_store(
    inner: MemoryDefaultQuarantineBaselineStore,
    ttl: int,
    clock: Clock,
) -> DefaultQuarantineBaselineStore:
    return CachedDefaultQuarantineBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQuarantineBaselineQuery:
    """Selects default quarantine baselines. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQuarantineBaseline) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQuarantineBaseline]) -> list[DefaultQuarantineBaseline]:
        matched: list[DefaultQuarantineBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_quarantine_baselines(
    store: DefaultQuarantineBaselineStore,
    query: DefaultQuarantineBaselineQuery,
) -> list[DefaultQuarantineBaseline]:
    return query.apply(store.list())


class DefaultQuarantineBaselineFactor(Protocol):
    """One step of the default quarantine baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQuarantineBaseline, value: float) -> float: ...


@dataclass
class MinimumDefaultQuarantineBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQuarantineBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultQuarantineBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQuarantineBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultQuarantineBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultQuarantineBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentDefaultQuarantineBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DefaultQuarantineBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultQuarantineBaselineFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: DefaultQuarantineBaseline, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class DefaultQuarantineBaselineEngine:
    """Runs the default quarantine baseline steps in order and keeps a trace of each."""

    steps: list[DefaultQuarantineBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultQuarantineBaseline) -> float:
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

    def evaluate_all(self, items: list[DefaultQuarantineBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_quarantine_baseline_engine() -> DefaultQuarantineBaselineEngine:
    return DefaultQuarantineBaselineEngine(
        steps=[MinimumDefaultQuarantineBaselineAdjuster(minimum=49.5), PercentDefaultQuarantineBaselineAdjuster(percent=-20.8), CapDefaultQuarantineBaselineAdjuster(cap=4671.0), SegmentDefaultQuarantineBaselineAdjuster(factors={"central": 0.72, "north": 1.26, "online": 0.78}), DefaultQuarantineBaselineFloorValueOffsetAdjuster(weight=1.38)],
        trace=[],
        floor=1.9,
        ceiling=5130.5,
    )


@dataclass
class DefaultQuarantineBaselineView:
    """How screens and exports show a default quarantine baseline."""

    code: str
    title: str
    floor_value_text: str
    segment: str
    pinned: str
    approved_text: str
    dataset_id_text: str
    visible: str
    updated_at: str
    phone: str
    status_label: str


def to_default_quarantine_baseline_view(item: DefaultQuarantineBaseline) -> DefaultQuarantineBaselineView:
    return DefaultQuarantineBaselineView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 64),
        floor_value_text=format(item.floor_value, ".2f"),
        segment=truncate(item.segment, 64),
        pinned=f"{item.pinned}",
        approved_text=f"{item.approved}",
        dataset_id_text=truncate(item.dataset_id, 64),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_default_quarantine_baseline_views(
    items: list[DefaultQuarantineBaseline],
) -> list[DefaultQuarantineBaselineView]:
    views: list[DefaultQuarantineBaselineView] = []
    for item in items:
        views.append(to_default_quarantine_baseline_view(item))
    return views


def sum_default_quarantine_baseline_view(view: DefaultQuarantineBaselineView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_floor_value + float(parsed_updated_at)


@dataclass
class DefaultQuarantineBaselineService:
    """Moves default quarantine baselines through their life cycle and keeps a journal of what it did."""

    store: DefaultQuarantineBaselineStore
    validator: DefaultQuarantineBaselineValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQuarantineBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQuarantineBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQuarantineBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default quarantine baseline {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_quarantine_baseline_service(
    store: DefaultQuarantineBaselineStore,
    clock: Clock,
) -> DefaultQuarantineBaselineService:
    return DefaultQuarantineBaselineService(
        store=store,
        validator=default_default_quarantine_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_default_quarantine_baseline_engine(),
    )


def normalize_default_quarantine_baseline_code(code: str) -> str:
    """Puts a default quarantine baseline code in its canonical DQB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQB-"):
        return clean
    return f"DQB-{clean.replace(' ', '-')}"


def default_quarantine_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14454.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14454.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_quarantine_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-quarantine-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_quarantine_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
