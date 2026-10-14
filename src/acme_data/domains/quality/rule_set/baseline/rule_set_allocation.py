"""Rule set allocations: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.metric.incident_baseline import IncidentBaseline
from acme_data.domains.quality.incident.metric.manual_incident_metric import normalize_manual_incident_metric_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetAllocationStatus(StrEnum):
    """Where a rule set allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RuleSetAllocation:
    """A rule set allocation. Its code is unique within a tenant."""

    code: str
    label: str
    watermark: int
    bytes_scanned: int
    description: str
    contact_email: str
    active: bool
    status: RuleSetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RuleSetAllocationStatus) -> bool:
        match self.status:
            case RuleSetAllocationStatus.DRAFT:
                match next_:
                    case RuleSetAllocationStatus.CLOSED:
                        return True
                return False
            case RuleSetAllocationStatus.PENDING:
                match next_:
                    case RuleSetAllocationStatus.ACTIVE | RuleSetAllocationStatus.SUSPENDED:
                        return True
                return False
            case RuleSetAllocationStatus.ACTIVE:
                return next_ == RuleSetAllocationStatus.SUSPENDED or next_ == RuleSetAllocationStatus.CLOSED
            case RuleSetAllocationStatus.SUSPENDED:
                return next_ == RuleSetAllocationStatus.CLOSED
        return False

    def move_to(self, next_: RuleSetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.watermark) + float(self.bytes_scanned), 2)

    def copy(self) -> RuleSetAllocation:
        return RuleSetAllocation(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            contact_email=self.contact_email,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_allocation(code: str, label: str) -> RuleSetAllocation:
    """Starts a rule set allocation in status draft."""
    return RuleSetAllocation(
        code=code,
        label=label,
        watermark=0,
        bytes_scanned=0,
        description="",
        contact_email="",
        active=False,
        status=RuleSetAllocationStatus.DRAFT,
    )


class RuleSetAllocationRule(Protocol):
    """A rule a rule set allocation must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetAllocation) -> list[str]: ...


@dataclass
class RuleSetAllocationRequiredContactEmailRule:
    message: str

    def check(self, item: RuleSetAllocation) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAllocationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetAllocation) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class RuleSetAllocationLabelLengthRule:
    max_length: int

    def check(self, item: RuleSetAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAllocationActiveGuardRule:
    limit: int

    def check(self, item: RuleSetAllocation) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class RuleSetAllocationRequiredDescriptionRule:
    message: str

    def check(self, item: RuleSetAllocation) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetAllocationContactEmailLengthRule:
    max_length: int

    def check(self, item: RuleSetAllocation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetAllocationValidator:
    """Runs every rule of a rule set allocation."""

    rules: list[RuleSetAllocationRule]

    def validate(self, item: RuleSetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_allocation_validator() -> RuleSetAllocationValidator:
    return RuleSetAllocationValidator(
        rules=[RuleSetAllocationRequiredContactEmailRule(message="rule set allocation needs an entry"), RuleSetAllocationBytesScannedRangeRule(min=1000, max=86400), RuleSetAllocationLabelLengthRule(max_length=120), RuleSetAllocationActiveGuardRule(limit=120), RuleSetAllocationRequiredDescriptionRule(message="rule set allocation needs an entry"), RuleSetAllocationContactEmailLengthRule(max_length=64)],
    )


class RuleSetAllocationStore(Protocol):
    """Keeps rule set allocations by code."""

    def find(self, code: str) -> RuleSetAllocation | None: ...

    def save(self, item: RuleSetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetAllocation]: ...


@dataclass
class MemoryRuleSetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetAllocation]
    order: list[str]

    def find(self, code: str) -> RuleSetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetAllocation) -> None:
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

    def list(self) -> list[RuleSetAllocation]:
        out: list[RuleSetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_allocation_store() -> RuleSetAllocationStore:
    return MemoryRuleSetAllocationStore(items={}, order=[])


@dataclass
class CachedRuleSetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetAllocationStore
    entries: dict[str, RuleSetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetAllocation]:
        return self.inner.list()


def new_cached_rule_set_allocation_store(
    inner: MemoryRuleSetAllocationStore,
    ttl: int,
    clock: Clock,
) -> RuleSetAllocationStore:
    return CachedRuleSetAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetAllocationQuery:
    """Selects rule set allocations. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetAllocation]) -> list[RuleSetAllocation]:
        matched: list[RuleSetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_allocations(
    store: RuleSetAllocationStore,
    query: RuleSetAllocationQuery,
) -> list[RuleSetAllocation]:
    return query.apply(store.list())


class RuleSetAllocationStep(Protocol):
    """One step of the rule set allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetAllocation, value: float) -> float: ...


@dataclass
class LabelRuleSetAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RuleSetAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRuleSetAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRuleSetAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetAllocationWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: RuleSetAllocation, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class CapRuleSetAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RuleSetAllocationEngine:
    """Runs the rule set allocation steps in order and keeps a trace of each."""

    steps: list[RuleSetAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetAllocation) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_allocation_engine(flags: Registry) -> RuleSetAllocationEngine:
    return RuleSetAllocationEngine(
        steps=[LabelRuleSetAllocationAdjuster(factors={"retail": 0.81, "west": 1.01, "south": 1.17}), RoundingRuleSetAllocationAdjuster(step=0.25), FlaggedRuleSetAllocationAdjuster(flags=flags, flag="rule-set-allocation-scheduled", percent=-8.2), RuleSetAllocationWatermarkOffsetAdjuster(weight=0.85), CapRuleSetAllocationAdjuster(cap=42987.0)],
        trace=[],
        floor=2.5,
        ceiling=79831.7,
    )


@dataclass
class RuleSetAllocationReport:
    """Totals of rule set allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rule_set_allocation_report(
    title: str,
    items: list[RuleSetAllocation],
    clock: Clock,
) -> RuleSetAllocationReport:
    groups: dict[str, list[RuleSetAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RuleSetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetAllocationDesk:
    """Moves rule set allocations through their life cycle and keeps a journal of what it did."""

    store: RuleSetAllocationStore
    validator: RuleSetAllocationValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set allocation {code} not found")
        result = self.engine.run(item)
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


def new_rule_set_allocation_desk(
    store: RuleSetAllocationStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetAllocationDesk:
    return RuleSetAllocationDesk(
        store=store,
        validator=default_rule_set_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_allocation_engine(flags),
    )


def rule_set_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_rule_set_allocation(score: float) -> str:
    """Names the band a rule set allocation score falls in."""
    if score < 4.2:
        return "low"
    if score < 29.2:
        return "minimal"
    if score < 81.9:
        return "ok"
    if score < 90.8:
        return "elevated"
    return "watch"


def summarize_incident_baselines_for_allocation(items: list[IncidentBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rule_set_allocations_from_baseline(items: list[IncidentBaseline]) -> list[RuleSetAllocation]:
    out: list[RuleSetAllocation] = []
    for item in items:
        derived = new_rule_set_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_rule_set_allocation_extra(item: RuleSetAllocation) -> str:
    return normalize_manual_incident_metric_code(item.code)
