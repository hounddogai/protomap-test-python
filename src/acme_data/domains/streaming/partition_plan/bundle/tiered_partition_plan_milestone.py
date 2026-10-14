"""Tiered partition plan milestones: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.checkpoint.legacy_schema_policy import classify_legacy_schema_policy
from acme_data.domains.streaming.schema.checkpoint.manual_schema_checkpoint import ManualSchemaCheckpoint
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TieredPartitionPlanMilestoneStatus(StrEnum):
    """Where a tiered partition plan milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredPartitionPlanMilestone:
    """A tiered partition plan milestone. Its code is unique within a tenant."""

    code: str
    name: str
    timezone: str
    discount: float
    ratio: float
    status: TieredPartitionPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPartitionPlanMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredPartitionPlanMilestoneStatus) -> bool:
        match self.status:
            case TieredPartitionPlanMilestoneStatus.REQUESTED:
                match next_:
                    case TieredPartitionPlanMilestoneStatus.GRANTED | TieredPartitionPlanMilestoneStatus.REVOKED:
                        return True
                return False
            case TieredPartitionPlanMilestoneStatus.GRANTED:
                match next_:
                    case TieredPartitionPlanMilestoneStatus.REVOKED:
                        return True
                return False
            case TieredPartitionPlanMilestoneStatus.REVOKED:
                match next_:
                    case TieredPartitionPlanMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPartitionPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered partition plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(self.discount * self.ratio, 2)

    def copy(self) -> TieredPartitionPlanMilestone:
        return TieredPartitionPlanMilestone(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            discount=self.discount,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_partition_plan_milestone(code: str, name: str) -> TieredPartitionPlanMilestone:
    """Starts a tiered partition plan milestone in status requested."""
    return TieredPartitionPlanMilestone(
        code=code,
        name=name,
        timezone="",
        discount=0.0,
        ratio=0.0,
        status=TieredPartitionPlanMilestoneStatus.REQUESTED,
    )


class TieredPartitionPlanMilestoneRule(Protocol):
    """A rule a tiered partition plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]: ...


@dataclass
class TieredPartitionPlanMilestoneRequiredNameRule:
    message: str

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPartitionPlanMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredPartitionPlanMilestoneNameLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanMilestoneRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredPartitionPlanMilestoneTimezoneLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredPartitionPlanMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class TieredPartitionPlanMilestoneValidator:
    """Runs every rule of a tiered partition plan milestone."""

    rules: list[TieredPartitionPlanMilestoneRule]

    def validate(self, item: TieredPartitionPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPartitionPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPartitionPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_partition_plan_milestone_validator() -> TieredPartitionPlanMilestoneValidator:
    return TieredPartitionPlanMilestoneValidator(
        rules=[TieredPartitionPlanMilestoneRequiredNameRule(message="tiered partition plan milestone needs a value"), TieredPartitionPlanMilestoneCodePrefixRule(prefix="X"), TieredPartitionPlanMilestoneNameLengthRule(max_length=32), TieredPartitionPlanMilestoneRatioRangeRule(min=3.0, max=4362.9), TieredPartitionPlanMilestoneTimezoneLengthRule(max_length=16), TieredPartitionPlanMilestoneAllowedCodeRule(allowed=["rolling"])],
    )


class TieredPartitionPlanMilestoneStore(Protocol):
    """Keeps tiered partition plan milestones by code."""

    def find(self, code: str) -> TieredPartitionPlanMilestone | None: ...

    def save(self, item: TieredPartitionPlanMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredPartitionPlanMilestone]: ...


@dataclass
class MemoryTieredPartitionPlanMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredPartitionPlanMilestone]
    order: list[str]

    def find(self, code: str) -> TieredPartitionPlanMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredPartitionPlanMilestone) -> None:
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

    def list(self) -> list[TieredPartitionPlanMilestone]:
        out: list[TieredPartitionPlanMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_partition_plan_milestone_store() -> TieredPartitionPlanMilestoneStore:
    return MemoryTieredPartitionPlanMilestoneStore(items={}, order=[])


@dataclass
class CachedTieredPartitionPlanMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredPartitionPlanMilestoneStore
    entries: dict[str, TieredPartitionPlanMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredPartitionPlanMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredPartitionPlanMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredPartitionPlanMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredPartitionPlanMilestone]:
        return self.inner.list()


def new_cached_tiered_partition_plan_milestone_store(
    inner: MemoryTieredPartitionPlanMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TieredPartitionPlanMilestoneStore:
    return CachedTieredPartitionPlanMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredPartitionPlanMilestoneQuery:
    """Selects tiered partition plan milestones. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredPartitionPlanMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredPartitionPlanMilestone]) -> list[TieredPartitionPlanMilestone]:
        matched: list[TieredPartitionPlanMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_partition_plan_milestones(
    store: TieredPartitionPlanMilestoneStore,
    query: TieredPartitionPlanMilestoneQuery,
) -> list[TieredPartitionPlanMilestone]:
    return query.apply(store.list())


class TieredPartitionPlanMilestoneAdjuster(Protocol):
    """One step of the tiered partition plan milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredPartitionPlanMilestone, value: float) -> float: ...


@dataclass
class RoundingTieredPartitionPlanMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredPartitionPlanMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredPartitionPlanMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredPartitionPlanMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameTieredPartitionPlanMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredPartitionPlanMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPartitionPlanMilestoneEngine:
    """Runs the tiered partition plan milestone steps in order and keeps a trace of each."""

    steps: list[TieredPartitionPlanMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredPartitionPlanMilestone) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredPartitionPlanMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_partition_plan_milestone_engine(flags: Registry) -> TieredPartitionPlanMilestoneEngine:
    return TieredPartitionPlanMilestoneEngine(
        steps=[RoundingTieredPartitionPlanMilestoneAdjuster(step=0.05), FlaggedTieredPartitionPlanMilestoneAdjuster(flags=flags, flag="tiered-partition-plan-milestone-seasonal", percent=-9.5), NameTieredPartitionPlanMilestoneAdjuster(factors={"north": 0.97, "retail": 1.05, "online": 0.93})],
        trace=[],
        floor=0.4,
        ceiling=41745.9,
    )


@dataclass
class TieredPartitionPlanMilestoneView:
    """How screens and exports show a tiered partition plan milestone."""

    code_text: str
    name: str
    timezone_text: str
    discount: str
    ratio: str
    status_label: str


def to_tiered_partition_plan_milestone_view(item: TieredPartitionPlanMilestone) -> TieredPartitionPlanMilestoneView:
    return TieredPartitionPlanMilestoneView(
        code_text=item.code,
        name=truncate(item.name, 80),
        timezone_text=item.timezone,
        discount=format(item.discount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_partition_plan_milestone_views(
    items: list[TieredPartitionPlanMilestone],
) -> list[TieredPartitionPlanMilestoneView]:
    views: list[TieredPartitionPlanMilestoneView] = []
    for item in items:
        views.append(to_tiered_partition_plan_milestone_view(item))
    return views


def sum_tiered_partition_plan_milestone_view(view: TieredPartitionPlanMilestoneView) -> float:
    parsed_discount = float(view.discount)
    parsed_ratio = float(view.ratio)
    return parsed_discount + parsed_ratio


@dataclass
class TieredPartitionPlanMilestoneService:
    """Moves tiered partition plan milestones through their life cycle and keeps a journal of what it did."""

    store: TieredPartitionPlanMilestoneStore
    validator: TieredPartitionPlanMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: TieredPartitionPlanMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredPartitionPlanMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredPartitionPlanMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan milestone {code} not found")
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


def new_tiered_partition_plan_milestone_service(
    store: TieredPartitionPlanMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> TieredPartitionPlanMilestoneService:
    return TieredPartitionPlanMilestoneService(
        store=store,
        validator=default_tiered_partition_plan_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_partition_plan_milestone_engine(flags),
    )


def tiered_partition_plan_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_tiered_partition_plan_milestone_code(code: str) -> str:
    """Puts a tiered partition plan milestone code in its canonical TPPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPPM-"):
        return clean
    return f"TPPM-{clean.replace(' ', '-')}"


def summarize_manual_schema_checkpoints_for_milestone(items: list[ManualSchemaCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_partition_plan_milestones_from_checkpoint(
    items: list[ManualSchemaCheckpoint],
) -> list[TieredPartitionPlanMilestone]:
    out: list[TieredPartitionPlanMilestone] = []
    for item in items:
        derived = new_tiered_partition_plan_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_tiered_partition_plan_milestone(item: TieredPartitionPlanMilestone) -> str:
    return classify_legacy_schema_policy(item.net_exposure())
