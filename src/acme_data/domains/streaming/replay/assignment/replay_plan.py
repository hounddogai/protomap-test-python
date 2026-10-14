"""Replay plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ReplayPlanStatus(StrEnum):
    """Where a replay plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ReplayPlan:
    """A replay plan. Its code is unique within a tenant."""

    code: str
    title: str
    pinned: bool
    unit: str
    phone: str
    model_id: str
    contact_email: str
    channel: str
    score: float
    status: ReplayPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayPlanStatus) -> bool:
        match self.status:
            case ReplayPlanStatus.REQUESTED:
                match next_:
                    case ReplayPlanStatus.GRANTED | ReplayPlanStatus.EXPIRED:
                        return True
                return False
            case ReplayPlanStatus.GRANTED:
                return next_ == ReplayPlanStatus.REVOKED or next_ == ReplayPlanStatus.EXPIRED
            case ReplayPlanStatus.REVOKED:
                return next_ == ReplayPlanStatus.EXPIRED
        return False

    def move_to(self, next_: ReplayPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ReplayPlan:
        return ReplayPlan(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            unit=self.unit,
            phone=self.phone,
            model_id=self.model_id,
            contact_email=self.contact_email,
            channel=self.channel,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_replay_plan(code: str, title: str) -> ReplayPlan:
    """Starts a replay plan in status requested."""
    return ReplayPlan(
        code=code,
        title=title,
        pinned=False,
        unit="",
        phone="",
        model_id="",
        contact_email="",
        channel="",
        score=0.0,
        status=ReplayPlanStatus.REQUESTED,
    )


class ReplayPlanRule(Protocol):
    """A rule a replay plan must pass. Check returns its problems, or none."""

    def check(self, item: ReplayPlan) -> list[str]: ...


@dataclass
class ReplayPlanRequiredPhoneRule:
    message: str

    def check(self, item: ReplayPlan) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayPlanRequiredTitleRule:
    message: str

    def check(self, item: ReplayPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayPlanRequiredCodeRule:
    message: str

    def check(self, item: ReplayPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayPlanUnitLengthRule:
    max_length: int

    def check(self, item: ReplayPlan) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayPlanCodeLengthRule:
    max_length: int

    def check(self, item: ReplayPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayPlanValidator:
    """Runs every rule of a replay plan."""

    rules: list[ReplayPlanRule]

    def validate(self, item: ReplayPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_plan_validator() -> ReplayPlanValidator:
    return ReplayPlanValidator(
        rules=[ReplayPlanRequiredPhoneRule(message="replay plan needs this field"), ReplayPlanRequiredTitleRule(message="replay plan needs this field"), ReplayPlanRequiredCodeRule(message="replay plan needs an entry"), ReplayPlanUnitLengthRule(max_length=3600), ReplayPlanCodeLengthRule(max_length=1000)],
    )


class ReplayPlanStore(Protocol):
    """Keeps replay plans by code."""

    def find(self, code: str) -> ReplayPlan | None: ...

    def save(self, item: ReplayPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayPlan]: ...


@dataclass
class MemoryReplayPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayPlan]
    order: list[str]

    def find(self, code: str) -> ReplayPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayPlan) -> None:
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

    def list(self) -> list[ReplayPlan]:
        out: list[ReplayPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_plan_store() -> ReplayPlanStore:
    return MemoryReplayPlanStore(items={}, order=[])


@dataclass
class CachedReplayPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayPlanStore
    entries: dict[str, ReplayPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayPlan]:
        return self.inner.list()


def new_cached_replay_plan_store(inner: MemoryReplayPlanStore, ttl: int, clock: Clock) -> ReplayPlanStore:
    return CachedReplayPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayPlanQuery:
    """Selects replay plans. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayPlan) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayPlan]) -> list[ReplayPlan]:
        matched: list[ReplayPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_plans(store: ReplayPlanStore, query: ReplayPlanQuery) -> list[ReplayPlan]:
    return query.apply(store.list())


class ReplayPlanStep(Protocol):
    """One step of the replay plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayPlan, value: float) -> float: ...


@dataclass
class UnitReplayPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ReplayPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingReplayPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentReplayPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayPlanEngine:
    """Runs the replay plan steps in order and keeps a trace of each."""

    steps: list[ReplayPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayPlan) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ReplayPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_plan_engine() -> ReplayPlanEngine:
    return ReplayPlanEngine(
        steps=[UnitReplayPlanAdjuster(factors={"central": 0.72, "online": 1.28}), RoundingReplayPlanAdjuster(step=1.0), PercentReplayPlanAdjuster(percent=24.3)],
        trace=[],
        floor=0.8,
        ceiling=98013.2,
    )


@dataclass
class ReplayPlanView:
    """How screens and exports show a replay plan."""

    code: str
    title: str
    pinned_text: str
    unit: str
    phone: str
    model_id_text: str
    contact_email: str
    channel: str
    score: str
    status_label: str


def to_replay_plan_view(item: ReplayPlan) -> ReplayPlanView:
    return ReplayPlanView(
        code=item.code,
        title=truncate(item.title, 64),
        pinned_text=f"{item.pinned}",
        unit=item.unit,
        phone=item.phone,
        model_id_text=item.model_id,
        contact_email=item.contact_email,
        channel=item.channel,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_plan_views(items: list[ReplayPlan]) -> list[ReplayPlanView]:
    views: list[ReplayPlanView] = []
    for item in items:
        views.append(to_replay_plan_view(item))
    return views


def sum_replay_plan_view(view: ReplayPlanView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class ReplayPlanManager:
    """Moves replay plans through their life cycle and keeps a journal of what it did."""

    store: ReplayPlanStore
    validator: ReplayPlanValidator
    clock: Clock
    journal: list[str]
    engine: ReplayPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayPlanStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayPlanStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay plan {code} not found")
        result = self.engine.price(item)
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


def new_replay_plan_manager(store: ReplayPlanStore, clock: Clock) -> ReplayPlanManager:
    return ReplayPlanManager(
        store=store,
        validator=default_replay_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_plan_engine(),
    )


def merge_replay_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
