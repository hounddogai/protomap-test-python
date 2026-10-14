"""Join path notices: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_forecast.capped_join_path_forecast import (
    CappedJoinPathForecast,
    classify_capped_join_path_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathNoticeStatus(StrEnum):
    """Where a join path notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class JoinPathNotice:
    """A join path notice as the join path team keeps it."""

    code: str
    title: str
    unit: str
    floor_value: float
    source: str
    score: float
    status: JoinPathNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: JoinPathNoticeStatus) -> bool:
        match self.status:
            case JoinPathNoticeStatus.IDLE:
                match next_:
                    case JoinPathNoticeStatus.WARMING | JoinPathNoticeStatus.DRAINING:
                        return True
                return False
            case JoinPathNoticeStatus.WARMING:
                match next_:
                    case JoinPathNoticeStatus.READY:
                        return True
                return False
            case JoinPathNoticeStatus.READY:
                match next_:
                    case JoinPathNoticeStatus.DRAINING | JoinPathNoticeStatus.STOPPED:
                        return True
                return False
            case JoinPathNoticeStatus.DRAINING:
                return next_ == JoinPathNoticeStatus.STOPPED
        return False

    def move_to(self, next_: JoinPathNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'join path notice'} {self.code}"

    def projected_load(self) -> float:
        return round(self.score - self.floor_value, 2)

    def copy(self) -> JoinPathNotice:
        return JoinPathNotice(
            code=self.code,
            title=self.title,
            unit=self.unit,
            floor_value=self.floor_value,
            source=self.source,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_notice(code: str, title: str) -> JoinPathNotice:
    """Starts a join path notice in status idle."""
    return JoinPathNotice(
        code=code,
        title=title,
        unit="",
        floor_value=0.0,
        source="",
        score=0.0,
        status=JoinPathNoticeStatus.IDLE,
    )


class JoinPathNoticeRule(Protocol):
    """A rule a join path notice must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathNotice) -> list[str]: ...


@dataclass
class JoinPathNoticeRequiredUnitRule:
    message: str

    def check(self, item: JoinPathNotice) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathNoticeFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathNotice) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathNoticeAllowedUnitRule:
    allowed: list[str]

    def check(self, item: JoinPathNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is above maximum"]
        return []


@dataclass
class JoinPathNoticeValidator:
    """Runs every rule of a join path notice."""

    rules: list[JoinPathNoticeRule]

    def validate(self, item: JoinPathNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_notice_validator() -> JoinPathNoticeValidator:
    return JoinPathNoticeValidator(
        rules=[JoinPathNoticeRequiredUnitRule(message="join path notice needs an entry"), JoinPathNoticeFloorValueRangeRule(min=0.9, max=717.6), JoinPathNoticeAllowedUnitRule(allowed=["weighted", "manual", "primary"])],
    )


class JoinPathNoticeStore(Protocol):
    """Keeps join path notices by code."""

    def find(self, code: str) -> JoinPathNotice | None: ...

    def save(self, item: JoinPathNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathNotice]: ...


@dataclass
class MemoryJoinPathNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathNotice]
    order: list[str]

    def find(self, code: str) -> JoinPathNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathNotice) -> None:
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

    def list(self) -> list[JoinPathNotice]:
        out: list[JoinPathNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_notice_store() -> JoinPathNoticeStore:
    return MemoryJoinPathNoticeStore(items={}, order=[])


@dataclass
class CachedJoinPathNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathNoticeStore
    entries: dict[str, JoinPathNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathNotice]:
        return self.inner.list()


def new_cached_join_path_notice_store(
    inner: MemoryJoinPathNoticeStore,
    ttl: int,
    clock: Clock,
) -> JoinPathNoticeStore:
    return CachedJoinPathNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathNoticeQuery:
    """Selects join path notices. Empty fields match all."""

    unit: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathNotice]) -> list[JoinPathNotice]:
        matched: list[JoinPathNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_notices(store: JoinPathNoticeStore, query: JoinPathNoticeQuery) -> list[JoinPathNotice]:
    return query.apply(store.list())


class JoinPathNoticeStep(Protocol):
    """One step of the join path notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathNotice, value: float) -> float: ...


@dataclass
class FlaggedJoinPathNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitJoinPathNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: JoinPathNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentJoinPathNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathNoticeScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: JoinPathNotice, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class JoinPathNoticeEngine:
    """Runs the join path notice steps in order and keeps a trace of each."""

    steps: list[JoinPathNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathNotice) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_notice_engine(flags: Registry) -> JoinPathNoticeEngine:
    return JoinPathNoticeEngine(
        steps=[FlaggedJoinPathNoticeAdjuster(flags=flags, flag="join-path-notice-capped", percent=2.5), UnitJoinPathNoticeAdjuster(factors={"online": 1.27, "central": 1.17, "north": 0.78}), PercentJoinPathNoticeAdjuster(percent=-7.2), JoinPathNoticeScoreOffsetAdjuster(weight=0.19)],
        trace=[],
        floor=1.1,
        ceiling=46040.6,
    )


@dataclass
class JoinPathNoticeView:
    """How screens and exports show a join path notice."""

    code_text: str
    title_text: str
    unit_text: str
    floor_value: str
    source: str
    score_text: str
    status_label: str


def to_join_path_notice_view(item: JoinPathNotice) -> JoinPathNoticeView:
    return JoinPathNoticeView(
        code_text=item.code,
        title_text=item.title,
        unit_text=item.unit,
        floor_value=format(item.floor_value, ".2f"),
        source=item.source,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_notice_views(items: list[JoinPathNotice]) -> list[JoinPathNoticeView]:
    views: list[JoinPathNoticeView] = []
    for item in items:
        views.append(to_join_path_notice_view(item))
    return views


def sum_join_path_notice_view(view: JoinPathNoticeView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_score = float(view.score_text)
    return parsed_floor_value + parsed_score


@dataclass
class JoinPathNoticeCoordinator:
    """Moves join path notices through their life cycle and keeps a journal of what it did."""

    store: JoinPathNoticeStore
    validator: JoinPathNoticeValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathNoticeStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathNoticeStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path notice {code} not found")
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


def new_join_path_notice_coordinator(
    store: JoinPathNoticeStore,
    clock: Clock,
    flags: Registry,
) -> JoinPathNoticeCoordinator:
    return JoinPathNoticeCoordinator(
        store=store,
        validator=default_join_path_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_notice_engine(flags),
    )


def join_path_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def join_path_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11675.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11675.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_join_path_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_join_path_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_join_path_forecasts_for_notice(items: list[CappedJoinPathForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_join_path_notices_from_forecast(items: list[CappedJoinPathForecast]) -> list[JoinPathNotice]:
    out: list[JoinPathNotice] = []
    for item in items:
        derived = new_join_path_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_join_path_notice(item: JoinPathNotice) -> str:
    return classify_capped_join_path_forecast(item.projected_load())
