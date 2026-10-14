"""Default access request items: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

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


class DefaultAccessRequestItemStatus(StrEnum):
    """Where a default access request item is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultAccessRequestItem:
    """The record of a default access request item and its current status."""

    code: str
    name: str
    version: int
    sequence: int
    quantity: int
    minimum: float
    window_days: int
    label: str
    status: DefaultAccessRequestItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAccessRequestItemStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultAccessRequestItemStatus) -> bool:
        match self.status:
            case DefaultAccessRequestItemStatus.PLANNED:
                match next_:
                    case DefaultAccessRequestItemStatus.COMPLETED:
                        return True
                return False
            case DefaultAccessRequestItemStatus.SCHEDULED:
                return next_ == DefaultAccessRequestItemStatus.CANCELLED
            case DefaultAccessRequestItemStatus.IN_PROGRESS:
                return next_ == DefaultAccessRequestItemStatus.CANCELLED
            case DefaultAccessRequestItemStatus.COMPLETED:
                return next_ == DefaultAccessRequestItemStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultAccessRequestItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default access request item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.quantity) + float(self.window_days), 2)

    def copy(self) -> DefaultAccessRequestItem:
        return DefaultAccessRequestItem(
            code=self.code,
            name=self.name,
            version=self.version,
            sequence=self.sequence,
            quantity=self.quantity,
            minimum=self.minimum,
            window_days=self.window_days,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_access_request_item(code: str, name: str) -> DefaultAccessRequestItem:
    """Starts a default access request item in status planned."""
    return DefaultAccessRequestItem(
        code=code,
        name=name,
        version=0,
        sequence=0,
        quantity=0,
        minimum=0.0,
        window_days=0,
        label="",
        status=DefaultAccessRequestItemStatus.PLANNED,
    )


class DefaultAccessRequestItemRule(Protocol):
    """A rule a default access request item must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAccessRequestItem) -> list[str]: ...


@dataclass
class DefaultAccessRequestItemVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultAccessRequestItem) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultAccessRequestItemSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultAccessRequestItem) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DefaultAccessRequestItemCodeLengthRule:
    max_length: int

    def check(self, item: DefaultAccessRequestItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAccessRequestItemRequiredNameRule:
    message: str

    def check(self, item: DefaultAccessRequestItem) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAccessRequestItemValidator:
    """Runs every rule of a default access request item."""

    rules: list[DefaultAccessRequestItemRule]

    def validate(self, item: DefaultAccessRequestItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultAccessRequestItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAccessRequestItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_access_request_item_validator() -> DefaultAccessRequestItemValidator:
    return DefaultAccessRequestItemValidator(
        rules=[DefaultAccessRequestItemVersionRangeRule(min=80, max=3600), DefaultAccessRequestItemSequenceRangeRule(min=80, max=80), DefaultAccessRequestItemCodeLengthRule(max_length=16), DefaultAccessRequestItemRequiredNameRule(message="default access request item needs an entry")],
    )


class DefaultAccessRequestItemStore(Protocol):
    """Keeps default access request items by code."""

    def find(self, code: str) -> DefaultAccessRequestItem | None: ...

    def save(self, item: DefaultAccessRequestItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAccessRequestItem]: ...


@dataclass
class MemoryDefaultAccessRequestItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAccessRequestItem]
    order: list[str]

    def find(self, code: str) -> DefaultAccessRequestItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAccessRequestItem) -> None:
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

    def list(self) -> list[DefaultAccessRequestItem]:
        out: list[DefaultAccessRequestItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_access_request_item_store() -> DefaultAccessRequestItemStore:
    return MemoryDefaultAccessRequestItemStore(items={}, order=[])


@dataclass
class CachedDefaultAccessRequestItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAccessRequestItemStore
    entries: dict[str, DefaultAccessRequestItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAccessRequestItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAccessRequestItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAccessRequestItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAccessRequestItem]:
        return self.inner.list()


def new_cached_default_access_request_item_store(
    inner: MemoryDefaultAccessRequestItemStore,
    ttl: int,
    clock: Clock,
) -> DefaultAccessRequestItemStore:
    return CachedDefaultAccessRequestItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAccessRequestItemQuery:
    """Selects default access request items. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAccessRequestItem) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAccessRequestItem]) -> list[DefaultAccessRequestItem]:
        matched: list[DefaultAccessRequestItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_access_request_items(
    store: DefaultAccessRequestItemStore,
    query: DefaultAccessRequestItemQuery,
) -> list[DefaultAccessRequestItem]:
    return query.apply(store.list())


class DefaultAccessRequestItemModifier(Protocol):
    """One step of the default access request item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float: ...


@dataclass
class MinimumDefaultAccessRequestItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameDefaultAccessRequestItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultAccessRequestItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultAccessRequestItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultAccessRequestItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultAccessRequestItemVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: DefaultAccessRequestItem, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class DefaultAccessRequestItemEngine:
    """Runs the default access request item steps in order and keeps a trace of each."""

    steps: list[DefaultAccessRequestItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultAccessRequestItem) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultAccessRequestItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_access_request_item_engine(flags: Registry) -> DefaultAccessRequestItemEngine:
    return DefaultAccessRequestItemEngine(
        steps=[MinimumDefaultAccessRequestItemAdjuster(minimum=44.9), NameDefaultAccessRequestItemAdjuster(factors={"online": 0.86, "north": 1.23, "east": 1.2}), FlaggedDefaultAccessRequestItemAdjuster(flags=flags, flag="default-access-request-item-fallback", percent=9.9), PercentDefaultAccessRequestItemAdjuster(percent=16.6), RoundingDefaultAccessRequestItemAdjuster(step=0.05), DefaultAccessRequestItemVersionOffsetAdjuster(weight=0.29)],
        trace=[],
        floor=0.4,
        ceiling=47603.1,
    )


@dataclass
class DefaultAccessRequestItemView:
    """How screens and exports show a default access request item."""

    code: str
    name: str
    version_text: str
    sequence: str
    quantity: str
    minimum: str
    window_days: str
    label: str
    status_label: str


def to_default_access_request_item_view(item: DefaultAccessRequestItem) -> DefaultAccessRequestItemView:
    return DefaultAccessRequestItemView(
        code=item.code,
        name=truncate(item.name, 40),
        version_text=str(item.version),
        sequence=str(item.sequence),
        quantity=str(item.quantity),
        minimum=format(item.minimum, ".2f"),
        window_days=str(item.window_days),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_default_access_request_item_views(
    items: list[DefaultAccessRequestItem],
) -> list[DefaultAccessRequestItemView]:
    views: list[DefaultAccessRequestItemView] = []
    for item in items:
        views.append(to_default_access_request_item_view(item))
    return views


def sum_default_access_request_item_view(view: DefaultAccessRequestItemView) -> float:
    parsed_version = int(view.version_text)
    parsed_sequence = int(view.sequence)
    parsed_quantity = int(view.quantity)
    return float(parsed_version) + float(parsed_sequence) + float(parsed_quantity)


@dataclass
class DefaultAccessRequestItemDesk:
    """Moves default access request items through their life cycle and keeps a journal of what it did."""

    store: DefaultAccessRequestItemStore
    validator: DefaultAccessRequestItemValidator
    clock: Clock
    journal: list[str]
    engine: DefaultAccessRequestItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default access request item {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAccessRequestItemStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default access request item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAccessRequestItemStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default access request item {code} not found")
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


def new_default_access_request_item_desk(
    store: DefaultAccessRequestItemStore,
    clock: Clock,
    flags: Registry,
) -> DefaultAccessRequestItemDesk:
    return DefaultAccessRequestItemDesk(
        store=store,
        validator=default_default_access_request_item_validator(),
        clock=clock,
        journal=[],
        engine=default_default_access_request_item_engine(flags),
    )


def default_access_request_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_default_access_request_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_access_request_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-access-request-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_access_request_item(score: float) -> str:
    """Names the band a default access request item score falls in."""
    if score < 24.8:
        return "critical"
    if score < 46.2:
        return "high"
    return "medium"
