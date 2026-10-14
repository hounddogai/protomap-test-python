"""Manual budget rollups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualBudgetRollupStatus(StrEnum):
    """Where a manual budget rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualBudgetRollup:
    """A manual budget rollup as the budget team keeps it."""

    code: str
    name: str
    weight: float
    score: float
    tags: list[str]
    status: ManualBudgetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBudgetRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualBudgetRollupStatus) -> bool:
        match self.status:
            case ManualBudgetRollupStatus.PROPOSED:
                match next_:
                    case ManualBudgetRollupStatus.APPROVED | ManualBudgetRollupStatus.REJECTED:
                        return True
                return False
            case ManualBudgetRollupStatus.APPROVED:
                match next_:
                    case ManualBudgetRollupStatus.REJECTED | ManualBudgetRollupStatus.WITHDRAWN:
                        return True
                return False
            case ManualBudgetRollupStatus.REJECTED:
                match next_:
                    case ManualBudgetRollupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBudgetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual budget rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(self.score * self.weight, 2)

    def copy(self) -> ManualBudgetRollup:
        return ManualBudgetRollup(
            code=self.code,
            name=self.name,
            weight=self.weight,
            score=self.score,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_budget_rollup(code: str, name: str) -> ManualBudgetRollup:
    """Starts a manual budget rollup in status proposed."""
    return ManualBudgetRollup(
        code=code,
        name=name,
        weight=0.0,
        score=0.0,
        tags=[],
        status=ManualBudgetRollupStatus.PROPOSED,
    )


class ManualBudgetRollupRule(Protocol):
    """A rule a manual budget rollup must pass. Check returns its problems, or none."""

    def check(self, item: ManualBudgetRollup) -> list[str]: ...


@dataclass
class ManualBudgetRollupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualBudgetRollup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualBudgetRollupScoreRangeRule:
    min: float
    max: float

    def check(self, item: ManualBudgetRollup) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ManualBudgetRollupRequiredNameRule:
    message: str

    def check(self, item: ManualBudgetRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBudgetRollupValidator:
    """Runs every rule of a manual budget rollup."""

    rules: list[ManualBudgetRollupRule]

    def validate(self, item: ManualBudgetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualBudgetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBudgetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_budget_rollup_validator() -> ManualBudgetRollupValidator:
    return ManualBudgetRollupValidator(
        rules=[ManualBudgetRollupTagsLimitRule(max_count=3600, banned=["tiered"]), ManualBudgetRollupScoreRangeRule(min=1.7, max=4303.8), ManualBudgetRollupRequiredNameRule(message="manual budget rollup needs a value")],
    )


class ManualBudgetRollupStore(Protocol):
    """Keeps manual budget rollups by code."""

    def find(self, code: str) -> ManualBudgetRollup | None: ...

    def save(self, item: ManualBudgetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBudgetRollup]: ...


@dataclass
class MemoryManualBudgetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBudgetRollup]
    order: list[str]

    def find(self, code: str) -> ManualBudgetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBudgetRollup) -> None:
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

    def list(self) -> list[ManualBudgetRollup]:
        out: list[ManualBudgetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_budget_rollup_store() -> ManualBudgetRollupStore:
    return MemoryManualBudgetRollupStore(items={}, order=[])


@dataclass
class CachedManualBudgetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBudgetRollupStore
    entries: dict[str, ManualBudgetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBudgetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBudgetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBudgetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBudgetRollup]:
        return self.inner.list()


def new_cached_manual_budget_rollup_store(
    inner: MemoryManualBudgetRollupStore,
    ttl: int,
    clock: Clock,
) -> ManualBudgetRollupStore:
    return CachedManualBudgetRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBudgetRollupQuery:
    """Selects manual budget rollups. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBudgetRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBudgetRollup]) -> list[ManualBudgetRollup]:
        matched: list[ManualBudgetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_budget_rollups(
    store: ManualBudgetRollupStore,
    query: ManualBudgetRollupQuery,
) -> list[ManualBudgetRollup]:
    return query.apply(store.list())


class ManualBudgetRollupAdjuster(Protocol):
    """One step of the manual budget rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBudgetRollup, value: float) -> float: ...


@dataclass
class ManualBudgetRollupScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ManualBudgetRollup, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedManualBudgetRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBudgetRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualBudgetRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBudgetRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualBudgetRollupEngine:
    """Runs the manual budget rollup steps in order and keeps a trace of each."""

    steps: list[ManualBudgetRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualBudgetRollup) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualBudgetRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_budget_rollup_engine(flags: Registry) -> ManualBudgetRollupEngine:
    return ManualBudgetRollupEngine(
        steps=[ManualBudgetRollupScoreOffsetAdjuster(weight=0.83), FlaggedManualBudgetRollupAdjuster(flags=flags, flag="manual-budget-rollup-pending", percent=-1.9), CapManualBudgetRollupAdjuster(cap=39675.0)],
        trace=[],
        floor=2.9,
        ceiling=71077.7,
    )


@dataclass
class ManualBudgetRollupDesk:
    """Moves manual budget rollups through their life cycle and keeps a journal of what it did."""

    store: ManualBudgetRollupStore
    validator: ManualBudgetRollupValidator
    clock: Clock
    journal: list[str]
    engine: ManualBudgetRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual budget rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBudgetRollupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual budget rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBudgetRollupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual budget rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_manual_budget_rollup_desk(
    store: ManualBudgetRollupStore,
    clock: Clock,
    flags: Registry,
) -> ManualBudgetRollupDesk:
    return ManualBudgetRollupDesk(
        store=store,
        validator=default_manual_budget_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_budget_rollup_engine(flags),
    )


def probe_manual_budget_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-budget-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_budget_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_manual_budget_rollup(score: float) -> str:
    """Names the band a manual budget rollup score falls in."""
    if score < 28.9:
        return "minimal"
    if score < 85.9:
        return "watch"
    return "critical"
