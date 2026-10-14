"""Manual tag policy windows: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualTagPolicyWindowStatus(StrEnum):
    """Where a manual tag policy window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualTagPolicyWindow:
    """One manual tag policy window, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    category: str
    description: str
    channel: str
    attributes: dict[str, str]
    column: str
    drift: float
    batch_size: int
    status: ManualTagPolicyWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTagPolicyWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualTagPolicyWindowStatus) -> bool:
        match self.status:
            case ManualTagPolicyWindowStatus.PLANNED:
                match next_:
                    case ManualTagPolicyWindowStatus.IN_PROGRESS | ManualTagPolicyWindowStatus.COMPLETED:
                        return True
                return False
            case ManualTagPolicyWindowStatus.SCHEDULED:
                match next_:
                    case ManualTagPolicyWindowStatus.COMPLETED:
                        return True
                return False
            case ManualTagPolicyWindowStatus.IN_PROGRESS:
                return next_ == ManualTagPolicyWindowStatus.CANCELLED
            case ManualTagPolicyWindowStatus.COMPLETED:
                match next_:
                    case ManualTagPolicyWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualTagPolicyWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual tag policy window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual tag policy window'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.drift * float(self.batch_size), 2)

    def copy(self) -> ManualTagPolicyWindow:
        return ManualTagPolicyWindow(
            code=self.code,
            title=self.title,
            unit=self.unit,
            category=self.category,
            description=self.description,
            channel=self.channel,
            attributes=self.attributes,
            column=self.column,
            drift=self.drift,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_tag_policy_window(code: str, title: str) -> ManualTagPolicyWindow:
    """Starts a manual tag policy window in status planned."""
    return ManualTagPolicyWindow(
        code=code,
        title=title,
        unit="",
        category="",
        description="",
        channel="",
        attributes={},
        column="",
        drift=0.0,
        batch_size=0,
        status=ManualTagPolicyWindowStatus.PLANNED,
    )


class ManualTagPolicyWindowRule(Protocol):
    """A rule a manual tag policy window must pass. Check returns its problems, or none."""

    def check(self, item: ManualTagPolicyWindow) -> list[str]: ...


@dataclass
class ManualTagPolicyWindowRequiredCategoryRule:
    message: str

    def check(self, item: ManualTagPolicyWindow) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyWindowCategoryLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyWindow) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyWindowRequiredCodeRule:
    message: str

    def check(self, item: ManualTagPolicyWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyWindowValidator:
    """Runs every rule of a manual tag policy window."""

    rules: list[ManualTagPolicyWindowRule]

    def validate(self, item: ManualTagPolicyWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualTagPolicyWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTagPolicyWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_tag_policy_window_validator() -> ManualTagPolicyWindowValidator:
    return ManualTagPolicyWindowValidator(
        rules=[ManualTagPolicyWindowRequiredCategoryRule(message="manual tag policy window needs a value"), ManualTagPolicyWindowCategoryLengthRule(max_length=120), ManualTagPolicyWindowRequiredCodeRule(message="manual tag policy window needs a value")],
    )


class ManualTagPolicyWindowStore(Protocol):
    """Keeps manual tag policy windows by code."""

    def find(self, code: str) -> ManualTagPolicyWindow | None: ...

    def save(self, item: ManualTagPolicyWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTagPolicyWindow]: ...


@dataclass
class MemoryManualTagPolicyWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTagPolicyWindow]
    order: list[str]

    def find(self, code: str) -> ManualTagPolicyWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTagPolicyWindow) -> None:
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

    def list(self) -> list[ManualTagPolicyWindow]:
        out: list[ManualTagPolicyWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_tag_policy_window_store() -> ManualTagPolicyWindowStore:
    return MemoryManualTagPolicyWindowStore(items={}, order=[])


@dataclass
class CachedManualTagPolicyWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTagPolicyWindowStore
    entries: dict[str, ManualTagPolicyWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTagPolicyWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTagPolicyWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTagPolicyWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTagPolicyWindow]:
        return self.inner.list()


def new_cached_manual_tag_policy_window_store(
    inner: MemoryManualTagPolicyWindowStore,
    ttl: int,
    clock: Clock,
) -> ManualTagPolicyWindowStore:
    return CachedManualTagPolicyWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTagPolicyWindowQuery:
    """Selects manual tag policy windows. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTagPolicyWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTagPolicyWindow]) -> list[ManualTagPolicyWindow]:
        matched: list[ManualTagPolicyWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_tag_policy_windows(
    store: ManualTagPolicyWindowStore,
    query: ManualTagPolicyWindowQuery,
) -> list[ManualTagPolicyWindow]:
    return query.apply(store.list())


class ManualTagPolicyWindowModifier(Protocol):
    """One step of the manual tag policy window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTagPolicyWindow, value: float) -> float: ...


@dataclass
class UnitManualTagPolicyWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ManualTagPolicyWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualTagPolicyWindowBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ManualTagPolicyWindow, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumManualTagPolicyWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualTagPolicyWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualTagPolicyWindowEngine:
    """Runs the manual tag policy window steps in order and keeps a trace of each."""

    steps: list[ManualTagPolicyWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualTagPolicyWindow) -> float:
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

    def evaluate_all(self, items: list[ManualTagPolicyWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_tag_policy_window_engine() -> ManualTagPolicyWindowEngine:
    return ManualTagPolicyWindowEngine(
        steps=[UnitManualTagPolicyWindowAdjuster(factors={"west": 1.2, "retail": 1.34}), ManualTagPolicyWindowBatchSizeOffsetAdjuster(weight=0.59), MinimumManualTagPolicyWindowAdjuster(minimum=27.7)],
        trace=[],
        floor=3.1,
        ceiling=69600.8,
    )


@dataclass
class ManualTagPolicyWindowView:
    """How screens and exports show a manual tag policy window."""

    code: str
    title: str
    unit: str
    category: str
    description: str
    channel: str
    column_text: str
    drift: str
    batch_size: str
    status_label: str


def to_manual_tag_policy_window_view(item: ManualTagPolicyWindow) -> ManualTagPolicyWindowView:
    return ManualTagPolicyWindowView(
        code=item.code,
        title=item.title,
        unit=item.unit,
        category=truncate(item.category, 64),
        description=item.description,
        channel=item.channel,
        column_text=truncate(item.column, 120),
        drift=format(item.drift, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_manual_tag_policy_window_views(items: list[ManualTagPolicyWindow]) -> list[ManualTagPolicyWindowView]:
    views: list[ManualTagPolicyWindowView] = []
    for item in items:
        views.append(to_manual_tag_policy_window_view(item))
    return views


def sum_manual_tag_policy_window_view(view: ManualTagPolicyWindowView) -> float:
    parsed_drift = float(view.drift)
    parsed_batch_size = int(view.batch_size)
    return parsed_drift + float(parsed_batch_size)


@dataclass
class ManualTagPolicyWindowDesk:
    """Moves manual tag policy windows through their life cycle and keeps a journal of what it did."""

    store: ManualTagPolicyWindowStore
    validator: ManualTagPolicyWindowValidator
    clock: Clock
    journal: list[str]
    engine: ManualTagPolicyWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTagPolicyWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTagPolicyWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy window {code} not found")
        result = self.engine.run(item)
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


def new_manual_tag_policy_window_desk(store: ManualTagPolicyWindowStore, clock: Clock) -> ManualTagPolicyWindowDesk:
    return ManualTagPolicyWindowDesk(
        store=store,
        validator=default_manual_tag_policy_window_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_tag_policy_window_engine(),
    )


def manual_tag_policy_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_tag_policy_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_manual_tag_policy_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-tag-policy-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
