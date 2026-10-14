"""Weighted tag policy slots: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedTagPolicySlotStatus(StrEnum):
    """Where a weighted tag policy slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedTagPolicySlot:
    """The record of a weighted tag policy slot and its current status."""

    code: str
    name: str
    active: bool
    revision: int
    freshness_hours: int
    discount: float
    status: WeightedTagPolicySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTagPolicySlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedTagPolicySlotStatus) -> bool:
        match self.status:
            case WeightedTagPolicySlotStatus.PLANNED:
                return next_ == WeightedTagPolicySlotStatus.CANCELLED
            case WeightedTagPolicySlotStatus.SCHEDULED:
                match next_:
                    case WeightedTagPolicySlotStatus.COMPLETED:
                        return True
                return False
            case WeightedTagPolicySlotStatus.IN_PROGRESS:
                return next_ == WeightedTagPolicySlotStatus.COMPLETED or next_ == WeightedTagPolicySlotStatus.CANCELLED
            case WeightedTagPolicySlotStatus.COMPLETED:
                return next_ == WeightedTagPolicySlotStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedTagPolicySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted tag policy slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'weighted tag policy slot'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.revision), 2)

    def copy(self) -> WeightedTagPolicySlot:
        return WeightedTagPolicySlot(
            code=self.code,
            name=self.name,
            active=self.active,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_tag_policy_slot(code: str, name: str) -> WeightedTagPolicySlot:
    """Starts a weighted tag policy slot in status planned."""
    return WeightedTagPolicySlot(
        code=code,
        name=name,
        active=False,
        revision=0,
        freshness_hours=0,
        discount=0.0,
        status=WeightedTagPolicySlotStatus.PLANNED,
    )


class WeightedTagPolicySlotRule(Protocol):
    """A rule a weighted tag policy slot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTagPolicySlot) -> list[str]: ...


@dataclass
class WeightedTagPolicySlotActiveGuardRule:
    limit: int

    def check(self, item: WeightedTagPolicySlot) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedTagPolicySlotRevisionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTagPolicySlot) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTagPolicySlotRequiredNameRule:
    message: str

    def check(self, item: WeightedTagPolicySlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTagPolicySlotRequiredCodeRule:
    message: str

    def check(self, item: WeightedTagPolicySlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTagPolicySlotNameLengthRule:
    max_length: int

    def check(self, item: WeightedTagPolicySlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTagPolicySlotValidator:
    """Runs every rule of a weighted tag policy slot."""

    rules: list[WeightedTagPolicySlotRule]

    def validate(self, item: WeightedTagPolicySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedTagPolicySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTagPolicySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_tag_policy_slot_validator() -> WeightedTagPolicySlotValidator:
    return WeightedTagPolicySlotValidator(
        rules=[WeightedTagPolicySlotActiveGuardRule(limit=80), WeightedTagPolicySlotRevisionRangeRule(min=32, max=80), WeightedTagPolicySlotRequiredNameRule(message="weighted tag policy slot needs an entry"), WeightedTagPolicySlotRequiredCodeRule(message="weighted tag policy slot needs a value"), WeightedTagPolicySlotNameLengthRule(max_length=80)],
    )


class WeightedTagPolicySlotStore(Protocol):
    """Keeps weighted tag policy slots by code."""

    def find(self, code: str) -> WeightedTagPolicySlot | None: ...

    def save(self, item: WeightedTagPolicySlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTagPolicySlot]: ...


@dataclass
class MemoryWeightedTagPolicySlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTagPolicySlot]
    order: list[str]

    def find(self, code: str) -> WeightedTagPolicySlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTagPolicySlot) -> None:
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

    def list(self) -> list[WeightedTagPolicySlot]:
        out: list[WeightedTagPolicySlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_tag_policy_slot_store() -> WeightedTagPolicySlotStore:
    return MemoryWeightedTagPolicySlotStore(items={}, order=[])


@dataclass
class CachedWeightedTagPolicySlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTagPolicySlotStore
    entries: dict[str, WeightedTagPolicySlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTagPolicySlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTagPolicySlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTagPolicySlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTagPolicySlot]:
        return self.inner.list()


def new_cached_weighted_tag_policy_slot_store(
    inner: MemoryWeightedTagPolicySlotStore,
    ttl: int,
    clock: Clock,
) -> WeightedTagPolicySlotStore:
    return CachedWeightedTagPolicySlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTagPolicySlotQuery:
    """Selects weighted tag policy slots. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTagPolicySlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTagPolicySlot]) -> list[WeightedTagPolicySlot]:
        matched: list[WeightedTagPolicySlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_tag_policy_slots(
    store: WeightedTagPolicySlotStore,
    query: WeightedTagPolicySlotQuery,
) -> list[WeightedTagPolicySlot]:
    return query.apply(store.list())


@dataclass
class WeightedTagPolicySlotView:
    """How screens and exports show a weighted tag policy slot."""

    code: str
    name: str
    active: str
    revision: str
    freshness_hours_text: str
    discount: str
    status_label: str


def to_weighted_tag_policy_slot_view(item: WeightedTagPolicySlot) -> WeightedTagPolicySlotView:
    return WeightedTagPolicySlotView(
        code=item.code,
        name=item.name,
        active=f"{item.active}",
        revision=str(item.revision),
        freshness_hours_text=str(item.freshness_hours),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_tag_policy_slot_views(items: list[WeightedTagPolicySlot]) -> list[WeightedTagPolicySlotView]:
    views: list[WeightedTagPolicySlotView] = []
    for item in items:
        views.append(to_weighted_tag_policy_slot_view(item))
    return views


def sum_weighted_tag_policy_slot_view(view: WeightedTagPolicySlotView) -> float:
    parsed_revision = int(view.revision)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_discount = float(view.discount)
    return float(parsed_revision) + float(parsed_freshness_hours) + parsed_discount


@dataclass
class WeightedTagPolicySlotReport:
    """Totals of weighted tag policy slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_weighted_tag_policy_slot_report(
    title: str,
    items: list[WeightedTagPolicySlot],
    clock: Clock,
) -> WeightedTagPolicySlotReport:
    groups: dict[str, list[WeightedTagPolicySlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedTagPolicySlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return WeightedTagPolicySlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedTagPolicySlotService:
    """Moves weighted tag policy slots through their life cycle and keeps a journal of what it did."""

    store: WeightedTagPolicySlotStore
    validator: WeightedTagPolicySlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted tag policy slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedTagPolicySlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted tag policy slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedTagPolicySlotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_weighted_tag_policy_slot_service(
    store: WeightedTagPolicySlotStore,
    clock: Clock,
) -> WeightedTagPolicySlotService:
    return WeightedTagPolicySlotService(
        store=store,
        validator=default_weighted_tag_policy_slot_validator(),
        clock=clock,
        journal=[],
    )


def weighted_tag_policy_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def weighted_tag_policy_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_tag_policy_slot(score: float) -> str:
    """Names the band a weighted tag policy slot score falls in."""
    if score < 84.3:
        return "medium"
    if score < 84.8:
        return "minimal"
    if score < 85.2:
        return "ok"
    return "high"


def weighted_tag_policy_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89663.0:
            break
        spent += amount
        accepted += 1
    return accepted
