"""Weighted idle cluster notices: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class WeightedIdleClusterNoticeStatus(StrEnum):
    """Where a weighted idle cluster notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedIdleClusterNotice:
    """The record of a weighted idle cluster notice and its current status."""

    code: str
    label: str
    priority: int
    ceiling: float
    amount: float
    budget: float
    dataset_id: str
    watermark: int
    active: bool
    status: WeightedIdleClusterNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIdleClusterNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedIdleClusterNoticeStatus) -> bool:
        match self.status:
            case WeightedIdleClusterNoticeStatus.PROPOSED:
                return next_ == WeightedIdleClusterNoticeStatus.APPROVED or next_ == WeightedIdleClusterNoticeStatus.WITHDRAWN
            case WeightedIdleClusterNoticeStatus.APPROVED:
                return next_ == WeightedIdleClusterNoticeStatus.REJECTED or next_ == WeightedIdleClusterNoticeStatus.WITHDRAWN
            case WeightedIdleClusterNoticeStatus.REJECTED:
                match next_:
                    case WeightedIdleClusterNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedIdleClusterNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted idle cluster notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(self.ceiling * float(self.watermark), 2)

    def copy(self) -> WeightedIdleClusterNotice:
        return WeightedIdleClusterNotice(
            code=self.code,
            label=self.label,
            priority=self.priority,
            ceiling=self.ceiling,
            amount=self.amount,
            budget=self.budget,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_idle_cluster_notice(code: str, label: str) -> WeightedIdleClusterNotice:
    """Starts a weighted idle cluster notice in status proposed."""
    return WeightedIdleClusterNotice(
        code=code,
        label=label,
        priority=0,
        ceiling=0.0,
        amount=0.0,
        budget=0.0,
        dataset_id="",
        watermark=0,
        active=False,
        status=WeightedIdleClusterNoticeStatus.PROPOSED,
    )


class WeightedIdleClusterNoticeRule(Protocol):
    """A rule a weighted idle cluster notice must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIdleClusterNotice) -> list[str]: ...


@dataclass
class WeightedIdleClusterNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIdleClusterNotice) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedIdleClusterNoticeCodePrefixRule:
    prefix: str

    def check(self, item: WeightedIdleClusterNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedIdleClusterNoticeBudgetRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIdleClusterNotice) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedIdleClusterNoticePriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedIdleClusterNotice) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class WeightedIdleClusterNoticeValidator:
    """Runs every rule of a weighted idle cluster notice."""

    rules: list[WeightedIdleClusterNoticeRule]

    def validate(self, item: WeightedIdleClusterNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedIdleClusterNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIdleClusterNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_idle_cluster_notice_validator() -> WeightedIdleClusterNoticeValidator:
    return WeightedIdleClusterNoticeValidator(
        rules=[WeightedIdleClusterNoticeAmountRangeRule(min=2.5, max=1149.3), WeightedIdleClusterNoticeCodePrefixRule(prefix="OPS"), WeightedIdleClusterNoticeBudgetRangeRule(min=8.6, max=1777.0), WeightedIdleClusterNoticePriorityRangeRule(min=64, max=1000)],
    )


class WeightedIdleClusterNoticeStore(Protocol):
    """Keeps weighted idle cluster notices by code."""

    def find(self, code: str) -> WeightedIdleClusterNotice | None: ...

    def save(self, item: WeightedIdleClusterNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIdleClusterNotice]: ...


@dataclass
class MemoryWeightedIdleClusterNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIdleClusterNotice]
    order: list[str]

    def find(self, code: str) -> WeightedIdleClusterNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIdleClusterNotice) -> None:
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

    def list(self) -> list[WeightedIdleClusterNotice]:
        out: list[WeightedIdleClusterNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_idle_cluster_notice_store() -> WeightedIdleClusterNoticeStore:
    return MemoryWeightedIdleClusterNoticeStore(items={}, order=[])


@dataclass
class CachedWeightedIdleClusterNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIdleClusterNoticeStore
    entries: dict[str, WeightedIdleClusterNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIdleClusterNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIdleClusterNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIdleClusterNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIdleClusterNotice]:
        return self.inner.list()


def new_cached_weighted_idle_cluster_notice_store(
    inner: MemoryWeightedIdleClusterNoticeStore,
    ttl: int,
    clock: Clock,
) -> WeightedIdleClusterNoticeStore:
    return CachedWeightedIdleClusterNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIdleClusterNoticeQuery:
    """Selects weighted idle cluster notices. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIdleClusterNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIdleClusterNotice]) -> list[WeightedIdleClusterNotice]:
        matched: list[WeightedIdleClusterNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_idle_cluster_notices(
    store: WeightedIdleClusterNoticeStore,
    query: WeightedIdleClusterNoticeQuery,
) -> list[WeightedIdleClusterNotice]:
    return query.apply(store.list())


@dataclass
class WeightedIdleClusterNoticeView:
    """How screens and exports show a weighted idle cluster notice."""

    code: str
    label: str
    priority_text: str
    ceiling: str
    amount_text: str
    budget_text: str
    dataset_id: str
    watermark: str
    active: str
    status_label: str


def to_weighted_idle_cluster_notice_view(item: WeightedIdleClusterNotice) -> WeightedIdleClusterNoticeView:
    return WeightedIdleClusterNoticeView(
        code=item.code,
        label=truncate(item.label, 80),
        priority_text=str(item.priority),
        ceiling=format(item.ceiling, ".2f"),
        amount_text=format(item.amount, ".2f"),
        budget_text=format(item.budget, ".2f"),
        dataset_id=item.dataset_id,
        watermark=str(item.watermark),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_idle_cluster_notice_views(
    items: list[WeightedIdleClusterNotice],
) -> list[WeightedIdleClusterNoticeView]:
    views: list[WeightedIdleClusterNoticeView] = []
    for item in items:
        views.append(to_weighted_idle_cluster_notice_view(item))
    return views


def sum_weighted_idle_cluster_notice_view(view: WeightedIdleClusterNoticeView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_ceiling = float(view.ceiling)
    parsed_amount = float(view.amount_text)
    return float(parsed_priority) + parsed_ceiling + parsed_amount


@dataclass
class WeightedIdleClusterNoticeCoordinator:
    """Moves weighted idle cluster notices through their life cycle and keeps a journal of what it did."""

    store: WeightedIdleClusterNoticeStore
    validator: WeightedIdleClusterNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedIdleClusterNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedIdleClusterNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_weighted_idle_cluster_notice_coordinator(
    store: WeightedIdleClusterNoticeStore,
    clock: Clock,
) -> WeightedIdleClusterNoticeCoordinator:
    return WeightedIdleClusterNoticeCoordinator(
        store=store,
        validator=default_weighted_idle_cluster_notice_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_idle_cluster_notice(score: float) -> str:
    """Names the band a weighted idle cluster notice score falls in."""
    if score < 15.2:
        return "ok"
    if score < 45.5:
        return "critical"
    if score < 58.0:
        return "high"
    return "watch"


def weighted_idle_cluster_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def weighted_idle_cluster_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
