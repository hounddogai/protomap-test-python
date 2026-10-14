"""Pending view windows: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_claim.adaptive_query_plan_audit import AdaptiveQueryPlanAudit
from acme_data.domains.semantic.query_plan.plan_claim.scheduled_query_plan_notice import (
    classify_scheduled_query_plan_notice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingViewWindowStatus(StrEnum):
    """Where a pending view window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingViewWindow:
    """A pending view window. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    feature_name: str
    reviewer: str
    phone: str
    category: str
    quantity: int
    score: float
    owner_team: str
    status: PendingViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingViewWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingViewWindowStatus) -> bool:
        match self.status:
            case PendingViewWindowStatus.CREATED:
                return next_ == PendingViewWindowStatus.PUBLISHED
            case PendingViewWindowStatus.VALIDATED:
                match next_:
                    case PendingViewWindowStatus.PUBLISHED | PendingViewWindowStatus.RETIRED:
                        return True
                return False
            case PendingViewWindowStatus.PUBLISHED:
                return next_ == PendingViewWindowStatus.RETIRED
        return False

    def move_to(self, next_: PendingViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.quantity) * self.score, 2)

    def copy(self) -> PendingViewWindow:
        return PendingViewWindow(
            code=self.code,
            label=self.label,
            title=self.title,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            phone=self.phone,
            category=self.category,
            quantity=self.quantity,
            score=self.score,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_view_window(code: str, label: str) -> PendingViewWindow:
    """Starts a pending view window in status created."""
    return PendingViewWindow(
        code=code,
        label=label,
        title="",
        feature_name="",
        reviewer="",
        phone="",
        category="",
        quantity=0,
        score=0.0,
        owner_team="",
        status=PendingViewWindowStatus.CREATED,
    )


class PendingViewWindowRule(Protocol):
    """A rule a pending view window must pass. Check returns its problems, or none."""

    def check(self, item: PendingViewWindow) -> list[str]: ...


@dataclass
class PendingViewWindowAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: PendingViewWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is out of range"]
        return []


@dataclass
class PendingViewWindowRequiredTitleRule:
    message: str

    def check(self, item: PendingViewWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingViewWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PendingViewWindow) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingViewWindowRequiredLabelRule:
    message: str

    def check(self, item: PendingViewWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingViewWindowValidator:
    """Runs every rule of a pending view window."""

    rules: list[PendingViewWindowRule]

    def validate(self, item: PendingViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_view_window_validator() -> PendingViewWindowValidator:
    return PendingViewWindowValidator(
        rules=[PendingViewWindowAllowedReviewerRule(allowed=["fallback"]), PendingViewWindowRequiredTitleRule(message="pending view window needs an entry"), PendingViewWindowQuantityRangeRule(min=255, max=1000), PendingViewWindowRequiredLabelRule(message="pending view window needs a value")],
    )


class PendingViewWindowStore(Protocol):
    """Keeps pending view windows by code."""

    def find(self, code: str) -> PendingViewWindow | None: ...

    def save(self, item: PendingViewWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingViewWindow]: ...


@dataclass
class MemoryPendingViewWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingViewWindow]
    order: list[str]

    def find(self, code: str) -> PendingViewWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingViewWindow) -> None:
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

    def list(self) -> list[PendingViewWindow]:
        out: list[PendingViewWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_view_window_store() -> PendingViewWindowStore:
    return MemoryPendingViewWindowStore(items={}, order=[])


@dataclass
class CachedPendingViewWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingViewWindowStore
    entries: dict[str, PendingViewWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingViewWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingViewWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingViewWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingViewWindow]:
        return self.inner.list()


def new_cached_pending_view_window_store(
    inner: MemoryPendingViewWindowStore,
    ttl: int,
    clock: Clock,
) -> PendingViewWindowStore:
    return CachedPendingViewWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PendingViewWindowQuery:
    """Selects pending view windows. Empty fields match all."""

    category: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingViewWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingViewWindow]) -> list[PendingViewWindow]:
        matched: list[PendingViewWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_view_windows(
    store: PendingViewWindowStore,
    query: PendingViewWindowQuery,
) -> list[PendingViewWindow]:
    return query.apply(store.list())


class PendingViewWindowFactor(Protocol):
    """One step of the pending view window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingViewWindow, value: float) -> float: ...


@dataclass
class RoundingPendingViewWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingViewWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingViewWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingViewWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPendingViewWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingViewWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingViewWindowEngine:
    """Runs the pending view window steps in order and keeps a trace of each."""

    steps: list[PendingViewWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingViewWindow) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingViewWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_view_window_engine() -> PendingViewWindowEngine:
    return PendingViewWindowEngine(
        steps=[RoundingPendingViewWindowAdjuster(step=0.05), CapPendingViewWindowAdjuster(cap=18179.0), PercentPendingViewWindowAdjuster(percent=-22.5)],
        trace=[],
        floor=3.9,
        ceiling=63399.6,
    )


@dataclass
class PendingViewWindowView:
    """How screens and exports show a pending view window."""

    code: str
    label: str
    title: str
    feature_name_text: str
    reviewer_text: str
    phone: str
    category_text: str
    quantity: str
    score: str
    owner_team: str
    status_label: str


def to_pending_view_window_view(item: PendingViewWindow) -> PendingViewWindowView:
    return PendingViewWindowView(
        code=item.code,
        label=truncate(item.label, 80),
        title=item.title,
        feature_name_text=item.feature_name,
        reviewer_text=item.reviewer,
        phone=truncate(item.phone, 64),
        category_text=truncate(item.category, 64),
        quantity=str(item.quantity),
        score=format(item.score, ".2f"),
        owner_team=truncate(item.owner_team, 40),
        status_label=f"{item.status}".upper(),
    )


def to_pending_view_window_views(items: list[PendingViewWindow]) -> list[PendingViewWindowView]:
    views: list[PendingViewWindowView] = []
    for item in items:
        views.append(to_pending_view_window_view(item))
    return views


def sum_pending_view_window_view(view: PendingViewWindowView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_score = float(view.score)
    return float(parsed_quantity) + parsed_score


@dataclass
class PendingViewWindowDesk:
    """Moves pending view windows through their life cycle and keeps a journal of what it did."""

    store: PendingViewWindowStore
    validator: PendingViewWindowValidator
    clock: Clock
    journal: list[str]
    engine: PendingViewWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending view window {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingViewWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending view window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingViewWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending view window {code} not found")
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


def new_pending_view_window_desk(store: PendingViewWindowStore, clock: Clock) -> PendingViewWindowDesk:
    return PendingViewWindowDesk(
        store=store,
        validator=default_pending_view_window_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_view_window_engine(),
    )


def pending_view_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_pending_view_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_pending_view_window_code(code: str) -> str:
    """Puts a pending view window code in its canonical PVW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVW-"):
        return clean
    return f"PVW-{clean.replace(' ', '-')}"


def pending_view_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_query_plan_audits_for_window(items: list[AdaptiveQueryPlanAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_pending_view_windows_from_audit(items: list[AdaptiveQueryPlanAudit]) -> list[PendingViewWindow]:
    out: list[PendingViewWindow] = []
    for item in items:
        derived = new_pending_view_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_pending_view_window(item: PendingViewWindow) -> str:
    return classify_scheduled_query_plan_notice(item.net_total())
