"""Warehouse credit groups: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.summary.global_warehouse_credit_forecast import (
    GlobalWarehouseCreditForecast,
)
from acme_data.domains.costops.warehouse_credit.summary.rolling_warehouse_credit_summary import (
    rolling_warehouse_credit_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WarehouseCreditGroupStatus(StrEnum):
    """Where a warehouse credit group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WarehouseCreditGroup:
    """A warehouse credit group. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    limit: int
    region: str
    margin: float
    discount: float
    name: str
    status: WarehouseCreditGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditGroupStatus) -> bool:
        match self.status:
            case WarehouseCreditGroupStatus.OPEN:
                match next_:
                    case WarehouseCreditGroupStatus.REOPENED | WarehouseCreditGroupStatus.ARCHIVED:
                        return True
                return False
            case WarehouseCreditGroupStatus.IN_REVIEW:
                return next_ == WarehouseCreditGroupStatus.ARCHIVED
            case WarehouseCreditGroupStatus.RESOLVED:
                match next_:
                    case WarehouseCreditGroupStatus.REOPENED | WarehouseCreditGroupStatus.ARCHIVED:
                        return True
                return False
            case WarehouseCreditGroupStatus.REOPENED:
                match next_:
                    case WarehouseCreditGroupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'warehouse credit group'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.priority) + self.margin, 2)

    def copy(self) -> WarehouseCreditGroup:
        return WarehouseCreditGroup(
            code=self.code,
            title=self.title,
            priority=self.priority,
            limit=self.limit,
            region=self.region,
            margin=self.margin,
            discount=self.discount,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_warehouse_credit_group(code: str, title: str) -> WarehouseCreditGroup:
    """Starts a warehouse credit group in status open."""
    return WarehouseCreditGroup(
        code=code,
        title=title,
        priority=0,
        limit=0,
        region="",
        margin=0.0,
        discount=0.0,
        name="",
        status=WarehouseCreditGroupStatus.OPEN,
    )


class WarehouseCreditGroupRule(Protocol):
    """A rule a warehouse credit group must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditGroup) -> list[str]: ...


@dataclass
class WarehouseCreditGroupMarginRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditGroup) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditGroupNameLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditGroupRequiredNameRule:
    message: str

    def check(self, item: WarehouseCreditGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditGroupRequiredTitleRule:
    message: str

    def check(self, item: WarehouseCreditGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditGroupValidator:
    """Runs every rule of a warehouse credit group."""

    rules: list[WarehouseCreditGroupRule]

    def validate(self, item: WarehouseCreditGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_group_validator() -> WarehouseCreditGroupValidator:
    return WarehouseCreditGroupValidator(
        rules=[WarehouseCreditGroupMarginRangeRule(min=2.1, max=3374.7), WarehouseCreditGroupNameLengthRule(max_length=120), WarehouseCreditGroupRequiredNameRule(message="warehouse credit group needs an entry"), WarehouseCreditGroupRequiredTitleRule(message="warehouse credit group needs this field")],
    )


class WarehouseCreditGroupStore(Protocol):
    """Keeps warehouse credit groups by code."""

    def find(self, code: str) -> WarehouseCreditGroup | None: ...

    def save(self, item: WarehouseCreditGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditGroup]: ...


@dataclass
class MemoryWarehouseCreditGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditGroup]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditGroup) -> None:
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

    def list(self) -> list[WarehouseCreditGroup]:
        out: list[WarehouseCreditGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_group_store() -> WarehouseCreditGroupStore:
    return MemoryWarehouseCreditGroupStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditGroupStore
    entries: dict[str, WarehouseCreditGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditGroup]:
        return self.inner.list()


def new_cached_warehouse_credit_group_store(
    inner: MemoryWarehouseCreditGroupStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditGroupStore:
    return CachedWarehouseCreditGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditGroupQuery:
    """Selects warehouse credit groups. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditGroup]) -> list[WarehouseCreditGroup]:
        matched: list[WarehouseCreditGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_groups(
    store: WarehouseCreditGroupStore,
    query: WarehouseCreditGroupQuery,
) -> list[WarehouseCreditGroup]:
    return query.apply(store.list())


class WarehouseCreditGroupModifier(Protocol):
    """One step of the warehouse credit group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditGroup, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWarehouseCreditGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWarehouseCreditGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionWarehouseCreditGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WarehouseCreditGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WarehouseCreditGroupEngine:
    """Runs the warehouse credit group steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditGroup) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[WarehouseCreditGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_group_engine(flags: Registry) -> WarehouseCreditGroupEngine:
    return WarehouseCreditGroupEngine(
        steps=[MinimumWarehouseCreditGroupAdjuster(minimum=29.9), PercentWarehouseCreditGroupAdjuster(percent=-21.8), FlaggedWarehouseCreditGroupAdjuster(flags=flags, flag="warehouse-credit-group-tiered", percent=-2.7), RegionWarehouseCreditGroupAdjuster(factors={"online": 0.74, "north": 1.06, "central": 1.18})],
        trace=[],
        floor=3.2,
        ceiling=31400.9,
    )


@dataclass
class WarehouseCreditGroupView:
    """How screens and exports show a warehouse credit group."""

    code: str
    title: str
    priority: str
    limit_text: str
    region: str
    margin: str
    discount: str
    name_text: str
    status_label: str


def to_warehouse_credit_group_view(item: WarehouseCreditGroup) -> WarehouseCreditGroupView:
    return WarehouseCreditGroupView(
        code=item.code,
        title=item.title,
        priority=str(item.priority),
        limit_text=str(item.limit),
        region=truncate(item.region, 40),
        margin=format(item.margin, ".2f"),
        discount=format(item.discount, ".2f"),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_group_views(items: list[WarehouseCreditGroup]) -> list[WarehouseCreditGroupView]:
    views: list[WarehouseCreditGroupView] = []
    for item in items:
        views.append(to_warehouse_credit_group_view(item))
    return views


def sum_warehouse_credit_group_view(view: WarehouseCreditGroupView) -> float:
    parsed_priority = int(view.priority)
    parsed_limit = int(view.limit_text)
    parsed_margin = float(view.margin)
    return float(parsed_priority) + float(parsed_limit) + parsed_margin


@dataclass
class WarehouseCreditGroupWorkflow:
    """Moves warehouse credit groups through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditGroupStore
    validator: WarehouseCreditGroupValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit group {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit group {code} not found")
        result = self.engine.compute(item)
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


def new_warehouse_credit_group_workflow(
    store: WarehouseCreditGroupStore,
    clock: Clock,
    flags: Registry,
) -> WarehouseCreditGroupWorkflow:
    return WarehouseCreditGroupWorkflow(
        store=store,
        validator=default_warehouse_credit_group_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_group_engine(flags),
    )


def classify_warehouse_credit_group(score: float) -> str:
    """Names the band a warehouse credit group score falls in."""
    if score < 60.7:
        return "critical"
    if score < 86.0:
        return "high"
    return "watch"


def probe_warehouse_credit_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_warehouse_credit_group_code(code: str) -> str:
    """Puts a warehouse credit group code in its canonical WCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCG-"):
        return clean
    return f"WCG-{clean.replace(' ', '-')}"


def summarize_global_warehouse_credit_forecasts_for_group(
    items: list[GlobalWarehouseCreditForecast],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_warehouse_credit_groups_from_forecast(
    items: list[GlobalWarehouseCreditForecast],
) -> list[WarehouseCreditGroup]:
    out: list[WarehouseCreditGroup] = []
    for item in items:
        derived = new_warehouse_credit_group(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_warehouse_credit_group(item: WarehouseCreditGroup) -> str:
    return rolling_warehouse_credit_summary_bucket(item.projected_load())
