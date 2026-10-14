"""View notices: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.mapping.manual_query_plan_preference import (
    ManualQueryPlanPreference,
    normalize_manual_query_plan_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ViewNoticeStatus(StrEnum):
    """Where a view notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewNotice:
    """A view notice as the view team keeps it."""

    code: str
    title: str
    country: str
    bytes_scanned: int
    weight: float
    status: ViewNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewNoticeStatus) -> bool:
        match self.status:
            case ViewNoticeStatus.REQUESTED:
                return next_ == ViewNoticeStatus.GRANTED or next_ == ViewNoticeStatus.EXPIRED
            case ViewNoticeStatus.GRANTED:
                match next_:
                    case ViewNoticeStatus.REVOKED:
                        return True
                return False
            case ViewNoticeStatus.REVOKED:
                match next_:
                    case ViewNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.bytes_scanned) * self.weight, 2)

    def copy(self) -> ViewNotice:
        return ViewNotice(
            code=self.code,
            title=self.title,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_view_notice(code: str, title: str) -> ViewNotice:
    """Starts a view notice in status requested."""
    return ViewNotice(
        code=code,
        title=title,
        country="",
        bytes_scanned=0,
        weight=0.0,
        status=ViewNoticeStatus.REQUESTED,
    )


class ViewNoticeRule(Protocol):
    """A rule a view notice must pass. Check returns its problems, or none."""

    def check(self, item: ViewNotice) -> list[str]: ...


@dataclass
class ViewNoticeBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ViewNotice) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ViewNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewNoticeWeightRangeRule:
    min: float
    max: float

    def check(self, item: ViewNotice) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewNoticeValidator:
    """Runs every rule of a view notice."""

    rules: list[ViewNoticeRule]

    def validate(self, item: ViewNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_notice_validator() -> ViewNoticeValidator:
    return ViewNoticeValidator(
        rules=[ViewNoticeBytesScannedRangeRule(min=32, max=1000), ViewNoticeCodeLengthRule(max_length=255), ViewNoticeWeightRangeRule(min=0.6, max=2848.3)],
    )


class ViewNoticeStore(Protocol):
    """Keeps view notices by code."""

    def find(self, code: str) -> ViewNotice | None: ...

    def save(self, item: ViewNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewNotice]: ...


@dataclass
class MemoryViewNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewNotice]
    order: list[str]

    def find(self, code: str) -> ViewNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewNotice) -> None:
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

    def list(self) -> list[ViewNotice]:
        out: list[ViewNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_notice_store() -> ViewNoticeStore:
    return MemoryViewNoticeStore(items={}, order=[])


@dataclass
class CachedViewNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewNoticeStore
    entries: dict[str, ViewNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewNotice]:
        return self.inner.list()


def new_cached_view_notice_store(inner: MemoryViewNoticeStore, ttl: int, clock: Clock) -> ViewNoticeStore:
    return CachedViewNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewNoticeQuery:
    """Selects view notices. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewNotice]) -> list[ViewNotice]:
        matched: list[ViewNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_notices(store: ViewNoticeStore, query: ViewNoticeQuery) -> list[ViewNotice]:
    return query.apply(store.list())


class ViewNoticeAdjuster(Protocol):
    """One step of the view notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewNotice, value: float) -> float: ...


@dataclass
class PercentViewNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingViewNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredViewNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumViewNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ViewNoticeEngine:
    """Runs the view notice steps in order and keeps a trace of each."""

    steps: list[ViewNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewNotice) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ViewNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_notice_engine() -> ViewNoticeEngine:
    return ViewNoticeEngine(
        steps=[PercentViewNoticeAdjuster(percent=-16.4), RoundingViewNoticeAdjuster(step=0.25), TieredViewNoticeAdjuster(bounds=[1682.0, 7390.0, 9419.0], rates=[1.19, 1.14, 1.17]), MinimumViewNoticeAdjuster(minimum=27.8)],
        trace=[],
        floor=0.2,
        ceiling=60845.8,
    )


@dataclass
class ViewNoticeService:
    """Moves view notices through their life cycle and keeps a journal of what it did."""

    store: ViewNoticeStore
    validator: ViewNoticeValidator
    clock: Clock
    journal: list[str]
    engine: ViewNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewNoticeStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewNoticeStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view notice {code} not found")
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


def new_view_notice_service(store: ViewNoticeStore, clock: Clock) -> ViewNoticeService:
    return ViewNoticeService(
        store=store,
        validator=default_view_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_view_notice_engine(),
    )


def merge_view_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def view_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31286.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31286.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_query_plan_preferences_for_notice(items: list[ManualQueryPlanPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_view_notices_from_preference(items: list[ManualQueryPlanPreference]) -> list[ViewNotice]:
    out: list[ViewNotice] = []
    for item in items:
        derived = new_view_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_view_notice(item: ViewNotice) -> str:
    return normalize_manual_query_plan_preference_code(item.code)
