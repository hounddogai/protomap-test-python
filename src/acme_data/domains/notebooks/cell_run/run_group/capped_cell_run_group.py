"""Capped cell run groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedCellRunGroupStatus(StrEnum):
    """Where a capped cell run group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedCellRunGroup:
    """A capped cell run group. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    pinned: bool
    null_ratio: float
    status: CappedCellRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunGroupStatus) -> bool:
        match self.status:
            case CappedCellRunGroupStatus.IDLE:
                return next_ == CappedCellRunGroupStatus.READY or next_ == CappedCellRunGroupStatus.STOPPED
            case CappedCellRunGroupStatus.WARMING:
                return next_ == CappedCellRunGroupStatus.READY or next_ == CappedCellRunGroupStatus.DRAINING
            case CappedCellRunGroupStatus.READY:
                return next_ == CappedCellRunGroupStatus.DRAINING
            case CappedCellRunGroupStatus.DRAINING:
                match next_:
                    case CappedCellRunGroupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCellRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped cell run group'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.null_ratio + self.score, 2)

    def copy(self) -> CappedCellRunGroup:
        return CappedCellRunGroup(
            code=self.code,
            label=self.label,
            score=self.score,
            pinned=self.pinned,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_cell_run_group(code: str, label: str) -> CappedCellRunGroup:
    """Starts a capped cell run group in status idle."""
    return CappedCellRunGroup(
        code=code,
        label=label,
        score=0.0,
        pinned=False,
        null_ratio=0.0,
        status=CappedCellRunGroupStatus.IDLE,
    )


class CappedCellRunGroupRule(Protocol):
    """A rule a capped cell run group must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunGroup) -> list[str]: ...


@dataclass
class CappedCellRunGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedCellRunGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class CappedCellRunGroupLabelLengthRule:
    max_length: int

    def check(self, item: CappedCellRunGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunGroupScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedCellRunGroup) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCellRunGroupRequiredLabelRule:
    message: str

    def check(self, item: CappedCellRunGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunGroupValidator:
    """Runs every rule of a capped cell run group."""

    rules: list[CappedCellRunGroupRule]

    def validate(self, item: CappedCellRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCellRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_group_validator() -> CappedCellRunGroupValidator:
    return CappedCellRunGroupValidator(
        rules=[CappedCellRunGroupAllowedLabelRule(allowed=["default"]), CappedCellRunGroupLabelLengthRule(max_length=80), CappedCellRunGroupScoreRangeRule(min=3.7, max=1142.2), CappedCellRunGroupRequiredLabelRule(message="capped cell run group needs this field")],
    )


class CappedCellRunGroupStore(Protocol):
    """Keeps capped cell run groups by code."""

    def find(self, code: str) -> CappedCellRunGroup | None: ...

    def save(self, item: CappedCellRunGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCellRunGroup]: ...


@dataclass
class MemoryCappedCellRunGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCellRunGroup]
    order: list[str]

    def find(self, code: str) -> CappedCellRunGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCellRunGroup) -> None:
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

    def list(self) -> list[CappedCellRunGroup]:
        out: list[CappedCellRunGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cell_run_group_store() -> CappedCellRunGroupStore:
    return MemoryCappedCellRunGroupStore(items={}, order=[])


@dataclass
class CachedCappedCellRunGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCellRunGroupStore
    entries: dict[str, CappedCellRunGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCellRunGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCellRunGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCellRunGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCellRunGroup]:
        return self.inner.list()


def new_cached_capped_cell_run_group_store(
    inner: MemoryCappedCellRunGroupStore,
    ttl: int,
    clock: Clock,
) -> CappedCellRunGroupStore:
    return CachedCappedCellRunGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCellRunGroupQuery:
    """Selects capped cell run groups. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCellRunGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCellRunGroup]) -> list[CappedCellRunGroup]:
        matched: list[CappedCellRunGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cell_run_groups(
    store: CappedCellRunGroupStore,
    query: CappedCellRunGroupQuery,
) -> list[CappedCellRunGroup]:
    return query.apply(store.list())


class CappedCellRunGroupStep(Protocol):
    """One step of the capped cell run group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCellRunGroup, value: float) -> float: ...


@dataclass
class MinimumCappedCellRunGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCellRunGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedCellRunGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCellRunGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedCellRunGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCellRunGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedCellRunGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCellRunGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedCellRunGroupEngine:
    """Runs the capped cell run group steps in order and keeps a trace of each."""

    steps: list[CappedCellRunGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedCellRunGroup) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[CappedCellRunGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_cell_run_group_engine(flags: Registry) -> CappedCellRunGroupEngine:
    return CappedCellRunGroupEngine(
        steps=[MinimumCappedCellRunGroupAdjuster(minimum=30.5), PercentCappedCellRunGroupAdjuster(percent=-22.1), FlaggedCappedCellRunGroupAdjuster(flags=flags, flag="capped-cell-run-group-tiered", percent=-6.2), CapCappedCellRunGroupAdjuster(cap=11274.0)],
        trace=[],
        floor=0.4,
        ceiling=45309.1,
    )


@dataclass
class CappedCellRunGroupView:
    """How screens and exports show a capped cell run group."""

    code: str
    label_text: str
    score: str
    pinned: str
    null_ratio_text: str
    status_label: str


def to_capped_cell_run_group_view(item: CappedCellRunGroup) -> CappedCellRunGroupView:
    return CappedCellRunGroupView(
        code=truncate(item.code, 80),
        label_text=item.label,
        score=format(item.score, ".2f"),
        pinned=f"{item.pinned}",
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_cell_run_group_views(items: list[CappedCellRunGroup]) -> list[CappedCellRunGroupView]:
    views: list[CappedCellRunGroupView] = []
    for item in items:
        views.append(to_capped_cell_run_group_view(item))
    return views


def sum_capped_cell_run_group_view(view: CappedCellRunGroupView) -> float:
    parsed_score = float(view.score)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_score + parsed_null_ratio


@dataclass
class CappedCellRunGroupCoordinator:
    """Moves capped cell run groups through their life cycle and keeps a journal of what it did."""

    store: CappedCellRunGroupStore
    validator: CappedCellRunGroupValidator
    clock: Clock
    journal: list[str]
    engine: CappedCellRunGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run group {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCellRunGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCellRunGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run group {code} not found")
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


def new_capped_cell_run_group_coordinator(
    store: CappedCellRunGroupStore,
    clock: Clock,
    flags: Registry,
) -> CappedCellRunGroupCoordinator:
    return CappedCellRunGroupCoordinator(
        store=store,
        validator=default_capped_cell_run_group_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_cell_run_group_engine(flags),
    )


def probe_capped_cell_run_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cell-run-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_cell_run_group(score: float) -> str:
    """Names the band a capped cell run group score falls in."""
    if score < 12.0:
        return "elevated"
    if score < 19.4:
        return "high"
    if score < 97.6:
        return "ok"
    return "medium"


def capped_cell_run_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24408.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24408.0:
            break
        spent += amount
        accepted += 1
    return accepted
