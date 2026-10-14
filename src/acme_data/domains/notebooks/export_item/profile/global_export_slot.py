"""Global export slots: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalExportSlotStatus(StrEnum):
    """Where a global export slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalExportSlot:
    """A global export slot. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    budget: float
    phone: str
    owner_team: str
    attributes: dict[str, str]
    source: str
    notes: str
    status: GlobalExportSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExportSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExportSlotStatus) -> bool:
        match self.status:
            case GlobalExportSlotStatus.CREATED:
                return next_ == GlobalExportSlotStatus.RETIRED
            case GlobalExportSlotStatus.VALIDATED:
                return next_ == GlobalExportSlotStatus.PUBLISHED or next_ == GlobalExportSlotStatus.RETIRED
            case GlobalExportSlotStatus.PUBLISHED:
                match next_:
                    case GlobalExportSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExportSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global export slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.budget - float(self.quantity), 2)

    def copy(self) -> GlobalExportSlot:
        return GlobalExportSlot(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            budget=self.budget,
            phone=self.phone,
            owner_team=self.owner_team,
            attributes=self.attributes,
            source=self.source,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_export_slot(code: str, label: str) -> GlobalExportSlot:
    """Starts a global export slot in status created."""
    return GlobalExportSlot(
        code=code,
        label=label,
        quantity=0,
        budget=0.0,
        phone="",
        owner_team="",
        attributes={},
        source="",
        notes="",
        status=GlobalExportSlotStatus.CREATED,
    )


class GlobalExportSlotRule(Protocol):
    """A rule a global export slot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExportSlot) -> list[str]: ...


@dataclass
class GlobalExportSlotRequiredPhoneRule:
    message: str

    def check(self, item: GlobalExportSlot) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExportSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExportSlot) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class GlobalExportSlotPhoneLengthRule:
    max_length: int

    def check(self, item: GlobalExportSlot) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExportSlotLabelLengthRule:
    max_length: int

    def check(self, item: GlobalExportSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExportSlotRequiredCodeRule:
    message: str

    def check(self, item: GlobalExportSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExportSlotCodeLengthRule:
    max_length: int

    def check(self, item: GlobalExportSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExportSlotValidator:
    """Runs every rule of a global export slot."""

    rules: list[GlobalExportSlotRule]

    def validate(self, item: GlobalExportSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalExportSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExportSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_export_slot_validator() -> GlobalExportSlotValidator:
    return GlobalExportSlotValidator(
        rules=[GlobalExportSlotRequiredPhoneRule(message="global export slot needs a value"), GlobalExportSlotQuantityRangeRule(min=80, max=3600), GlobalExportSlotPhoneLengthRule(max_length=3600), GlobalExportSlotLabelLengthRule(max_length=120), GlobalExportSlotRequiredCodeRule(message="global export slot needs this field"), GlobalExportSlotCodeLengthRule(max_length=1000)],
    )


class GlobalExportSlotStore(Protocol):
    """Keeps global export slots by code."""

    def find(self, code: str) -> GlobalExportSlot | None: ...

    def save(self, item: GlobalExportSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExportSlot]: ...


@dataclass
class MemoryGlobalExportSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExportSlot]
    order: list[str]

    def find(self, code: str) -> GlobalExportSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExportSlot) -> None:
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

    def list(self) -> list[GlobalExportSlot]:
        out: list[GlobalExportSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_export_slot_store() -> GlobalExportSlotStore:
    return MemoryGlobalExportSlotStore(items={}, order=[])


@dataclass
class CachedGlobalExportSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExportSlotStore
    entries: dict[str, GlobalExportSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExportSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExportSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExportSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExportSlot]:
        return self.inner.list()


def new_cached_global_export_slot_store(
    inner: MemoryGlobalExportSlotStore,
    ttl: int,
    clock: Clock,
) -> GlobalExportSlotStore:
    return CachedGlobalExportSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalExportSlotQuery:
    """Selects global export slots. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExportSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExportSlot]) -> list[GlobalExportSlot]:
        matched: list[GlobalExportSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_export_slots(store: GlobalExportSlotStore, query: GlobalExportSlotQuery) -> list[GlobalExportSlot]:
    return query.apply(store.list())


class GlobalExportSlotStep(Protocol):
    """One step of the global export slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExportSlot, value: float) -> float: ...


@dataclass
class GlobalExportSlotQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: GlobalExportSlot, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class OwnerTeamGlobalExportSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: GlobalExportSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalExportSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalExportSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalExportSlotEngine:
    """Runs the global export slot steps in order and keeps a trace of each."""

    steps: list[GlobalExportSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalExportSlot) -> float:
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

    def evaluate_all(self, items: list[GlobalExportSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_export_slot_engine(flags: Registry) -> GlobalExportSlotEngine:
    return GlobalExportSlotEngine(
        steps=[GlobalExportSlotQuantityOffsetAdjuster(weight=0.42), OwnerTeamGlobalExportSlotAdjuster(factors={"retail": 1.02, "west": 1.23}), FlaggedGlobalExportSlotAdjuster(flags=flags, flag="global-export-slot-strict", percent=3.3)],
        trace=[],
        floor=1.4,
        ceiling=57185.4,
    )


@dataclass
class GlobalExportSlotReport:
    """Totals of global export slots by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_global_export_slot_report(
    title: str,
    items: list[GlobalExportSlot],
    clock: Clock,
) -> GlobalExportSlotReport:
    groups: dict[str, list[GlobalExportSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalExportSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalExportSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_export_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27144.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27144.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_export_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_export_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-export-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
