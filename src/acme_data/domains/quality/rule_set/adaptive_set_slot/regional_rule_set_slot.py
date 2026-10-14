"""Regional rule set slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalRuleSetSlotStatus(StrEnum):
    """Where a regional rule set slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalRuleSetSlot:
    """One regional rule set slot, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    window_days: int
    active: bool
    label: str
    channel: str
    country: str
    segment: str
    status: RegionalRuleSetSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRuleSetSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalRuleSetSlotStatus) -> bool:
        match self.status:
            case RegionalRuleSetSlotStatus.IDLE:
                return next_ == RegionalRuleSetSlotStatus.READY or next_ == RegionalRuleSetSlotStatus.DRAINING
            case RegionalRuleSetSlotStatus.WARMING:
                match next_:
                    case RegionalRuleSetSlotStatus.READY:
                        return True
                return False
            case RegionalRuleSetSlotStatus.READY:
                return next_ == RegionalRuleSetSlotStatus.DRAINING or next_ == RegionalRuleSetSlotStatus.STOPPED
            case RegionalRuleSetSlotStatus.DRAINING:
                return next_ == RegionalRuleSetSlotStatus.STOPPED
        return False

    def move_to(self, next_: RegionalRuleSetSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rule set slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> RegionalRuleSetSlot:
        return RegionalRuleSetSlot(
            code=self.code,
            name=self.name,
            region=self.region,
            window_days=self.window_days,
            active=self.active,
            label=self.label,
            channel=self.channel,
            country=self.country,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_rule_set_slot(code: str, name: str) -> RegionalRuleSetSlot:
    """Starts a regional rule set slot in status idle."""
    return RegionalRuleSetSlot(
        code=code,
        name=name,
        region="",
        window_days=0,
        active=False,
        label="",
        channel="",
        country="",
        segment="",
        status=RegionalRuleSetSlotStatus.IDLE,
    )


class RegionalRuleSetSlotRule(Protocol):
    """A rule a regional rule set slot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRuleSetSlot) -> list[str]: ...


@dataclass
class RegionalRuleSetSlotRequiredCodeRule:
    message: str

    def check(self, item: RegionalRuleSetSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRuleSetSlotActiveGuardRule:
    limit: int

    def check(self, item: RegionalRuleSetSlot) -> list[str]:
        if item.active and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while active"]
        return []


@dataclass
class RegionalRuleSetSlotWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRuleSetSlot) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RegionalRuleSetSlotAllowedRegionRule:
    allowed: list[str]

    def check(self, item: RegionalRuleSetSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is inconsistent"]
        return []


@dataclass
class RegionalRuleSetSlotRequiredLabelRule:
    message: str

    def check(self, item: RegionalRuleSetSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRuleSetSlotValidator:
    """Runs every rule of a regional rule set slot."""

    rules: list[RegionalRuleSetSlotRule]

    def validate(self, item: RegionalRuleSetSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRuleSetSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRuleSetSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rule_set_slot_validator() -> RegionalRuleSetSlotValidator:
    return RegionalRuleSetSlotValidator(
        rules=[RegionalRuleSetSlotRequiredCodeRule(message="regional rule set slot needs a value"), RegionalRuleSetSlotActiveGuardRule(limit=3600), RegionalRuleSetSlotWindowDaysRangeRule(min=32, max=32), RegionalRuleSetSlotAllowedRegionRule(allowed=["manual", "legacy", "seasonal"]), RegionalRuleSetSlotRequiredLabelRule(message="regional rule set slot needs a value")],
    )


class RegionalRuleSetSlotStore(Protocol):
    """Keeps regional rule set slots by code."""

    def find(self, code: str) -> RegionalRuleSetSlot | None: ...

    def save(self, item: RegionalRuleSetSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRuleSetSlot]: ...


@dataclass
class MemoryRegionalRuleSetSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRuleSetSlot]
    order: list[str]

    def find(self, code: str) -> RegionalRuleSetSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRuleSetSlot) -> None:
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

    def list(self) -> list[RegionalRuleSetSlot]:
        out: list[RegionalRuleSetSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rule_set_slot_store() -> RegionalRuleSetSlotStore:
    return MemoryRegionalRuleSetSlotStore(items={}, order=[])


@dataclass
class CachedRegionalRuleSetSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRuleSetSlotStore
    entries: dict[str, RegionalRuleSetSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRuleSetSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRuleSetSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRuleSetSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRuleSetSlot]:
        return self.inner.list()


def new_cached_regional_rule_set_slot_store(
    inner: MemoryRegionalRuleSetSlotStore,
    ttl: int,
    clock: Clock,
) -> RegionalRuleSetSlotStore:
    return CachedRegionalRuleSetSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRuleSetSlotQuery:
    """Selects regional rule set slots. Empty fields match all."""

    region: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRuleSetSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRuleSetSlot]) -> list[RegionalRuleSetSlot]:
        matched: list[RegionalRuleSetSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rule_set_slots(
    store: RegionalRuleSetSlotStore,
    query: RegionalRuleSetSlotQuery,
) -> list[RegionalRuleSetSlot]:
    return query.apply(store.list())


@dataclass
class RegionalRuleSetSlotReport:
    """Totals of regional rule set slots by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_regional_rule_set_slot_report(
    title: str,
    items: list[RegionalRuleSetSlot],
    clock: Clock,
) -> RegionalRuleSetSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalRuleSetSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalRuleSetSlotDesk:
    """Moves regional rule set slots through their life cycle and keeps a journal of what it did."""

    store: RegionalRuleSetSlotStore
    validator: RegionalRuleSetSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rule set slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalRuleSetSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional rule set slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalRuleSetSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_regional_rule_set_slot_desk(store: RegionalRuleSetSlotStore, clock: Clock) -> RegionalRuleSetSlotDesk:
    return RegionalRuleSetSlotDesk(
        store=store,
        validator=default_regional_rule_set_slot_validator(),
        clock=clock,
        journal=[],
    )


def regional_rule_set_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def regional_rule_set_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
