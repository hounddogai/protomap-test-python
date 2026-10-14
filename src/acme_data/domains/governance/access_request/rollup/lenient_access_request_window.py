"""Lenient access request windows: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientAccessRequestWindowStatus(StrEnum):
    """Where a lenient access request window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientAccessRequestWindow:
    """A lenient access request window. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    owner_team: str
    owner_id: str
    quantity: int
    drift: float
    revision: int
    model_id: str
    feature_name: str
    status: LenientAccessRequestWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAccessRequestWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientAccessRequestWindowStatus) -> bool:
        match self.status:
            case LenientAccessRequestWindowStatus.OPEN:
                return next_ == LenientAccessRequestWindowStatus.ARCHIVED
            case LenientAccessRequestWindowStatus.IN_REVIEW:
                match next_:
                    case LenientAccessRequestWindowStatus.RESOLVED | LenientAccessRequestWindowStatus.ARCHIVED:
                        return True
                return False
            case LenientAccessRequestWindowStatus.RESOLVED:
                return next_ == LenientAccessRequestWindowStatus.ARCHIVED
            case LenientAccessRequestWindowStatus.REOPENED:
                match next_:
                    case LenientAccessRequestWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAccessRequestWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient access request window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(float(self.revision) * float(self.quantity), 2)

    def copy(self) -> LenientAccessRequestWindow:
        return LenientAccessRequestWindow(
            code=self.code,
            name=self.name,
            currency=self.currency,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            quantity=self.quantity,
            drift=self.drift,
            revision=self.revision,
            model_id=self.model_id,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_access_request_window(code: str, name: str) -> LenientAccessRequestWindow:
    """Starts a lenient access request window in status open."""
    return LenientAccessRequestWindow(
        code=code,
        name=name,
        currency="",
        owner_team="",
        owner_id="",
        quantity=0,
        drift=0.0,
        revision=0,
        model_id="",
        feature_name="",
        status=LenientAccessRequestWindowStatus.OPEN,
    )


class LenientAccessRequestWindowRule(Protocol):
    """A rule a lenient access request window must pass. Check returns its problems, or none."""

    def check(self, item: LenientAccessRequestWindow) -> list[str]: ...


@dataclass
class LenientAccessRequestWindowRevisionRangeRule:
    min: int
    max: int

    def check(self, item: LenientAccessRequestWindow) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAccessRequestWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientAccessRequestWindow) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAccessRequestWindowNameLengthRule:
    max_length: int

    def check(self, item: LenientAccessRequestWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAccessRequestWindowAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: LenientAccessRequestWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is blocked"]
        return []


@dataclass
class LenientAccessRequestWindowRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientAccessRequestWindow) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAccessRequestWindowValidator:
    """Runs every rule of a lenient access request window."""

    rules: list[LenientAccessRequestWindowRule]

    def validate(self, item: LenientAccessRequestWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAccessRequestWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAccessRequestWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_access_request_window_validator() -> LenientAccessRequestWindowValidator:
    return LenientAccessRequestWindowValidator(
        rules=[LenientAccessRequestWindowRevisionRangeRule(min=1000, max=3600), LenientAccessRequestWindowQuantityRangeRule(min=1000, max=3600), LenientAccessRequestWindowNameLengthRule(max_length=255), LenientAccessRequestWindowAllowedModelIdRule(allowed=["global", "rolling", "capped"]), LenientAccessRequestWindowRequiredOwnerTeamRule(message="lenient access request window needs this field")],
    )


class LenientAccessRequestWindowStore(Protocol):
    """Keeps lenient access request windows by code."""

    def find(self, code: str) -> LenientAccessRequestWindow | None: ...

    def save(self, item: LenientAccessRequestWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAccessRequestWindow]: ...


@dataclass
class MemoryLenientAccessRequestWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAccessRequestWindow]
    order: list[str]

    def find(self, code: str) -> LenientAccessRequestWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAccessRequestWindow) -> None:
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

    def list(self) -> list[LenientAccessRequestWindow]:
        out: list[LenientAccessRequestWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_access_request_window_store() -> LenientAccessRequestWindowStore:
    return MemoryLenientAccessRequestWindowStore(items={}, order=[])


@dataclass
class CachedLenientAccessRequestWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAccessRequestWindowStore
    entries: dict[str, LenientAccessRequestWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAccessRequestWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAccessRequestWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAccessRequestWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAccessRequestWindow]:
        return self.inner.list()


def new_cached_lenient_access_request_window_store(
    inner: MemoryLenientAccessRequestWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientAccessRequestWindowStore:
    return CachedLenientAccessRequestWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAccessRequestWindowQuery:
    """Selects lenient access request windows. Empty fields match all."""

    owner_team: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAccessRequestWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAccessRequestWindow]) -> list[LenientAccessRequestWindow]:
        matched: list[LenientAccessRequestWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_access_request_windows(
    store: LenientAccessRequestWindowStore,
    query: LenientAccessRequestWindowQuery,
) -> list[LenientAccessRequestWindow]:
    return query.apply(store.list())


class LenientAccessRequestWindowFactor(Protocol):
    """One step of the lenient access request window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAccessRequestWindow, value: float) -> float: ...


@dataclass
class PercentLenientAccessRequestWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAccessRequestWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientAccessRequestWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAccessRequestWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientAccessRequestWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientAccessRequestWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientAccessRequestWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAccessRequestWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientAccessRequestWindowQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LenientAccessRequestWindow, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class LenientAccessRequestWindowEngine:
    """Runs the lenient access request window steps in order and keeps a trace of each."""

    steps: list[LenientAccessRequestWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientAccessRequestWindow) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientAccessRequestWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_access_request_window_engine() -> LenientAccessRequestWindowEngine:
    return LenientAccessRequestWindowEngine(
        steps=[PercentLenientAccessRequestWindowAdjuster(percent=22.7), MinimumLenientAccessRequestWindowAdjuster(minimum=48.1), TieredLenientAccessRequestWindowAdjuster(bounds=[3112.0, 4044.0, 5675.0, 9037.0], rates=[1.19, 1.0, 1.0, 1.12]), RoundingLenientAccessRequestWindowAdjuster(step=5.0), LenientAccessRequestWindowQuantityOffsetAdjuster(weight=0.07)],
        trace=[],
        floor=1.7,
        ceiling=77979.7,
    )


@dataclass
class LenientAccessRequestWindowDesk:
    """Moves lenient access request windows through their life cycle and keeps a journal of what it did."""

    store: LenientAccessRequestWindowStore
    validator: LenientAccessRequestWindowValidator
    clock: Clock
    journal: list[str]
    engine: LenientAccessRequestWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAccessRequestWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAccessRequestWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request window {code} not found")
        result = self.engine.compute(item)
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


def new_lenient_access_request_window_desk(
    store: LenientAccessRequestWindowStore,
    clock: Clock,
) -> LenientAccessRequestWindowDesk:
    return LenientAccessRequestWindowDesk(
        store=store,
        validator=default_lenient_access_request_window_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_access_request_window_engine(),
    )


def lenient_access_request_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2083.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2083.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_access_request_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_access_request_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-access-request-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_access_request_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
