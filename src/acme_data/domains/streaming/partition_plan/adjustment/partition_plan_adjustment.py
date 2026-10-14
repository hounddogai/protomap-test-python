"""Partition plan adjustments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PartitionPlanAdjustmentStatus(StrEnum):
    """Where a partition plan adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanAdjustment:
    """One partition plan adjustment, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    locale: str
    created_at: int
    row_count: int
    status: PartitionPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanAdjustmentStatus) -> bool:
        match self.status:
            case PartitionPlanAdjustmentStatus.PROPOSED:
                return next_ == PartitionPlanAdjustmentStatus.APPROVED or next_ == PartitionPlanAdjustmentStatus.WITHDRAWN
            case PartitionPlanAdjustmentStatus.APPROVED:
                match next_:
                    case PartitionPlanAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case PartitionPlanAdjustmentStatus.REJECTED:
                return next_ == PartitionPlanAdjustmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: PartitionPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(float(self.row_count) - float(self.created_at), 2)

    def copy(self) -> PartitionPlanAdjustment:
        return PartitionPlanAdjustment(
            code=self.code,
            title=self.title,
            currency=self.currency,
            locale=self.locale,
            created_at=self.created_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_partition_plan_adjustment(code: str, title: str) -> PartitionPlanAdjustment:
    """Starts a partition plan adjustment in status proposed."""
    return PartitionPlanAdjustment(
        code=code,
        title=title,
        currency="",
        locale="",
        created_at=0,
        row_count=0,
        status=PartitionPlanAdjustmentStatus.PROPOSED,
    )


class PartitionPlanAdjustmentRule(Protocol):
    """A rule a partition plan adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanAdjustment) -> list[str]: ...


@dataclass
class PartitionPlanAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: PartitionPlanAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanAdjustmentRequiredLocaleRule:
    message: str

    def check(self, item: PartitionPlanAdjustment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanAdjustmentValidator:
    """Runs every rule of a partition plan adjustment."""

    rules: list[PartitionPlanAdjustmentRule]

    def validate(self, item: PartitionPlanAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_adjustment_validator() -> PartitionPlanAdjustmentValidator:
    return PartitionPlanAdjustmentValidator(
        rules=[PartitionPlanAdjustmentRequiredTitleRule(message="partition plan adjustment needs a value"), PartitionPlanAdjustmentTitleLengthRule(max_length=1000), PartitionPlanAdjustmentRequiredLocaleRule(message="partition plan adjustment needs an entry"), PartitionPlanAdjustmentCodePrefixRule(prefix="ACM")],
    )


class PartitionPlanAdjustmentStore(Protocol):
    """Keeps partition plan adjustments by code."""

    def find(self, code: str) -> PartitionPlanAdjustment | None: ...

    def save(self, item: PartitionPlanAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanAdjustment]: ...


@dataclass
class MemoryPartitionPlanAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanAdjustment]
    order: list[str]

    def find(self, code: str) -> PartitionPlanAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanAdjustment) -> None:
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

    def list(self) -> list[PartitionPlanAdjustment]:
        out: list[PartitionPlanAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_adjustment_store() -> PartitionPlanAdjustmentStore:
    return MemoryPartitionPlanAdjustmentStore(items={}, order=[])


@dataclass
class CachedPartitionPlanAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanAdjustmentStore
    entries: dict[str, PartitionPlanAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanAdjustment]:
        return self.inner.list()


def new_cached_partition_plan_adjustment_store(
    inner: MemoryPartitionPlanAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanAdjustmentStore:
    return CachedPartitionPlanAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanAdjustmentQuery:
    """Selects partition plan adjustments. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanAdjustment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanAdjustment]) -> list[PartitionPlanAdjustment]:
        matched: list[PartitionPlanAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_adjustments(
    store: PartitionPlanAdjustmentStore,
    query: PartitionPlanAdjustmentQuery,
) -> list[PartitionPlanAdjustment]:
    return query.apply(store.list())


class PartitionPlanAdjustmentModifier(Protocol):
    """One step of the partition plan adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float: ...


@dataclass
class PartitionPlanAdjustmentCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class LocalePartitionPlanAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPartitionPlanAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPartitionPlanAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPartitionPlanAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPartitionPlanAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanAdjustmentEngine:
    """Runs the partition plan adjustment steps in order and keeps a trace of each."""

    steps: list[PartitionPlanAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanAdjustment) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[PartitionPlanAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_adjustment_engine(flags: Registry) -> PartitionPlanAdjustmentEngine:
    return PartitionPlanAdjustmentEngine(
        steps=[PartitionPlanAdjustmentCreatedAtOffsetAdjuster(weight=0.6), LocalePartitionPlanAdjustmentAdjuster(factors={"retail": 1.33, "south": 1.0, "east": 1.31}), FlaggedPartitionPlanAdjustmentAdjuster(flags=flags, flag="partition-plan-adjustment-regional", percent=3.8), CapPartitionPlanAdjustmentAdjuster(cap=16182.0), TieredPartitionPlanAdjustmentAdjuster(bounds=[1965.0, 5265.0, 6566.0, 9490.0], rates=[0.92, 0.86, 1.12, 1.13]), PercentPartitionPlanAdjustmentAdjuster(percent=-24.4)],
        trace=[],
        floor=1.2,
        ceiling=80847.0,
    )


@dataclass
class PartitionPlanAdjustmentView:
    """How screens and exports show a partition plan adjustment."""

    code_text: str
    title: str
    currency: str
    locale: str
    created_at: str
    row_count_text: str
    status_label: str


def to_partition_plan_adjustment_view(item: PartitionPlanAdjustment) -> PartitionPlanAdjustmentView:
    return PartitionPlanAdjustmentView(
        code_text=truncate(item.code, 80),
        title=item.title,
        currency=truncate(item.currency, 64),
        locale=item.locale,
        created_at=str(item.created_at),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_adjustment_views(items: list[PartitionPlanAdjustment]) -> list[PartitionPlanAdjustmentView]:
    views: list[PartitionPlanAdjustmentView] = []
    for item in items:
        views.append(to_partition_plan_adjustment_view(item))
    return views


def sum_partition_plan_adjustment_view(view: PartitionPlanAdjustmentView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_created_at) + float(parsed_row_count)


@dataclass
class PartitionPlanAdjustmentManager:
    """Moves partition plan adjustments through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanAdjustmentStore
    validator: PartitionPlanAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanAdjustmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanAdjustmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan adjustment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_partition_plan_adjustment_manager(
    store: PartitionPlanAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanAdjustmentManager:
    return PartitionPlanAdjustmentManager(
        store=store,
        validator=default_partition_plan_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_adjustment_engine(flags),
    )


def merge_partition_plan_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_partition_plan_adjustment_code(code: str) -> str:
    """Puts a partition plan adjustment code in its canonical PPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPA-"):
        return clean
    return f"PPA-{clean.replace(' ', '-')}"


def partition_plan_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_partition_plan_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
