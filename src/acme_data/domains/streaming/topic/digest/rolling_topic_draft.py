"""Rolling topic drafts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RollingTopicDraftStatus(StrEnum):
    """Where a rolling topic draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingTopicDraft:
    """A rolling topic draft as the topic team keeps it."""

    code: str
    name: str
    null_ratio: float
    version: int
    active: bool
    accuracy: float
    status: RollingTopicDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingTopicDraftStatus) -> bool:
        match self.status:
            case RollingTopicDraftStatus.PROPOSED:
                return next_ == RollingTopicDraftStatus.REJECTED
            case RollingTopicDraftStatus.APPROVED:
                return next_ == RollingTopicDraftStatus.REJECTED or next_ == RollingTopicDraftStatus.WITHDRAWN
            case RollingTopicDraftStatus.REJECTED:
                match next_:
                    case RollingTopicDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTopicDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.version) - self.accuracy, 2)

    def copy(self) -> RollingTopicDraft:
        return RollingTopicDraft(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            version=self.version,
            active=self.active,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_topic_draft(code: str, name: str) -> RollingTopicDraft:
    """Starts a rolling topic draft in status proposed."""
    return RollingTopicDraft(
        code=code,
        name=name,
        null_ratio=0.0,
        version=0,
        active=False,
        accuracy=0.0,
        status=RollingTopicDraftStatus.PROPOSED,
    )


class RollingTopicDraftRule(Protocol):
    """A rule a rolling topic draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicDraft) -> list[str]: ...


@dataclass
class RollingTopicDraftNameLengthRule:
    max_length: int

    def check(self, item: RollingTopicDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicDraftNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingTopicDraft) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTopicDraftRequiredCodeRule:
    message: str

    def check(self, item: RollingTopicDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicDraftValidator:
    """Runs every rule of a rolling topic draft."""

    rules: list[RollingTopicDraftRule]

    def validate(self, item: RollingTopicDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTopicDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_draft_validator() -> RollingTopicDraftValidator:
    return RollingTopicDraftValidator(
        rules=[RollingTopicDraftNameLengthRule(max_length=1000), RollingTopicDraftNullRatioRangeRule(min=8.5, max=4219.7), RollingTopicDraftRequiredCodeRule(message="rolling topic draft needs a value")],
    )


class RollingTopicDraftStore(Protocol):
    """Keeps rolling topic drafts by code."""

    def find(self, code: str) -> RollingTopicDraft | None: ...

    def save(self, item: RollingTopicDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTopicDraft]: ...


@dataclass
class MemoryRollingTopicDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTopicDraft]
    order: list[str]

    def find(self, code: str) -> RollingTopicDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTopicDraft) -> None:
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

    def list(self) -> list[RollingTopicDraft]:
        out: list[RollingTopicDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_topic_draft_store() -> RollingTopicDraftStore:
    return MemoryRollingTopicDraftStore(items={}, order=[])


@dataclass
class CachedRollingTopicDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTopicDraftStore
    entries: dict[str, RollingTopicDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTopicDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTopicDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTopicDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTopicDraft]:
        return self.inner.list()


def new_cached_rolling_topic_draft_store(
    inner: MemoryRollingTopicDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingTopicDraftStore:
    return CachedRollingTopicDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingTopicDraftQuery:
    """Selects rolling topic drafts. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTopicDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTopicDraft]) -> list[RollingTopicDraft]:
        matched: list[RollingTopicDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_topic_drafts(
    store: RollingTopicDraftStore,
    query: RollingTopicDraftQuery,
) -> list[RollingTopicDraft]:
    return query.apply(store.list())


class RollingTopicDraftModifier(Protocol):
    """One step of the rolling topic draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTopicDraft, value: float) -> float: ...


@dataclass
class RollingTopicDraftAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: RollingTopicDraft, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FlaggedRollingTopicDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTopicDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingTopicDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTopicDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingTopicDraftEngine:
    """Runs the rolling topic draft steps in order and keeps a trace of each."""

    steps: list[RollingTopicDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingTopicDraft) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingTopicDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_topic_draft_engine(flags: Registry) -> RollingTopicDraftEngine:
    return RollingTopicDraftEngine(
        steps=[RollingTopicDraftAccuracyOffsetAdjuster(weight=0.94), FlaggedRollingTopicDraftAdjuster(flags=flags, flag="rolling-topic-draft-strict", percent=-7.3), TieredRollingTopicDraftAdjuster(bounds=[717.0, 2978.0, 4480.0, 4758.0], rates=[1.05, 0.9, 1.02, 0.84])],
        trace=[],
        floor=1.1,
        ceiling=87578.0,
    )


@dataclass
class RollingTopicDraftView:
    """How screens and exports show a rolling topic draft."""

    code: str
    name_text: str
    null_ratio_text: str
    version: str
    active: str
    accuracy_text: str
    status_label: str


def to_rolling_topic_draft_view(item: RollingTopicDraft) -> RollingTopicDraftView:
    return RollingTopicDraftView(
        code=item.code,
        name_text=item.name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        version=str(item.version),
        active=f"{item.active}",
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_topic_draft_views(items: list[RollingTopicDraft]) -> list[RollingTopicDraftView]:
    views: list[RollingTopicDraftView] = []
    for item in items:
        views.append(to_rolling_topic_draft_view(item))
    return views


def sum_rolling_topic_draft_view(view: RollingTopicDraftView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_version = int(view.version)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_null_ratio + float(parsed_version) + parsed_accuracy


@dataclass
class RollingTopicDraftWorkflow:
    """Moves rolling topic drafts through their life cycle and keeps a journal of what it did."""

    store: RollingTopicDraftStore
    validator: RollingTopicDraftValidator
    clock: Clock
    journal: list[str]
    engine: RollingTopicDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTopicDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTopicDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic draft {code} not found")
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


def new_rolling_topic_draft_workflow(
    store: RollingTopicDraftStore,
    clock: Clock,
    flags: Registry,
) -> RollingTopicDraftWorkflow:
    return RollingTopicDraftWorkflow(
        store=store,
        validator=default_rolling_topic_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_topic_draft_engine(flags),
    )


def rolling_topic_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def rolling_topic_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
