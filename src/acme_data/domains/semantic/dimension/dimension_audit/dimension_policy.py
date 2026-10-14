"""Dimension policies: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.cycle.view_cycle import ViewCycle, view_cycle_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionPolicyStatus(StrEnum):
    """Where a dimension policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DimensionPolicy:
    """The record of a dimension policy and its current status."""

    code: str
    title: str
    weight: float
    dataset_id: str
    partition: str
    schema_version: int
    floor_value: float
    minimum: float
    window_days: int
    cost: float
    status: DimensionPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DimensionPolicyStatus) -> bool:
        match self.status:
            case DimensionPolicyStatus.OPEN:
                return next_ == DimensionPolicyStatus.RESOLVED or next_ == DimensionPolicyStatus.ARCHIVED
            case DimensionPolicyStatus.IN_REVIEW:
                match next_:
                    case DimensionPolicyStatus.REOPENED | DimensionPolicyStatus.ARCHIVED:
                        return True
                return False
            case DimensionPolicyStatus.RESOLVED:
                match next_:
                    case DimensionPolicyStatus.REOPENED:
                        return True
                return False
            case DimensionPolicyStatus.REOPENED:
                match next_:
                    case DimensionPolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) * self.minimum, 2)

    def copy(self) -> DimensionPolicy:
        return DimensionPolicy(
            code=self.code,
            title=self.title,
            weight=self.weight,
            dataset_id=self.dataset_id,
            partition=self.partition,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            minimum=self.minimum,
            window_days=self.window_days,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dimension_policy(code: str, title: str) -> DimensionPolicy:
    """Starts a dimension policy in status open."""
    return DimensionPolicy(
        code=code,
        title=title,
        weight=0.0,
        dataset_id="",
        partition="",
        schema_version=0,
        floor_value=0.0,
        minimum=0.0,
        window_days=0,
        cost=0.0,
        status=DimensionPolicyStatus.OPEN,
    )


class DimensionPolicyRule(Protocol):
    """A rule a dimension policy must pass. Check returns its problems, or none."""

    def check(self, item: DimensionPolicy) -> list[str]: ...


@dataclass
class DimensionPolicyTitleLengthRule:
    max_length: int

    def check(self, item: DimensionPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionPolicyDatasetIdLengthRule:
    max_length: int

    def check(self, item: DimensionPolicy) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionPolicyRequiredTitleRule:
    message: str

    def check(self, item: DimensionPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionPolicyCodeLengthRule:
    max_length: int

    def check(self, item: DimensionPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionPolicyWeightRangeRule:
    min: float
    max: float

    def check(self, item: DimensionPolicy) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DimensionPolicyValidator:
    """Runs every rule of a dimension policy."""

    rules: list[DimensionPolicyRule]

    def validate(self, item: DimensionPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_policy_validator() -> DimensionPolicyValidator:
    return DimensionPolicyValidator(
        rules=[DimensionPolicyTitleLengthRule(max_length=80), DimensionPolicyDatasetIdLengthRule(max_length=86400), DimensionPolicyRequiredTitleRule(message="dimension policy needs a value"), DimensionPolicyCodeLengthRule(max_length=3600), DimensionPolicyWeightRangeRule(min=1.5, max=2287.6)],
    )


class DimensionPolicyStore(Protocol):
    """Keeps dimension policies by code."""

    def find(self, code: str) -> DimensionPolicy | None: ...

    def save(self, item: DimensionPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionPolicy]: ...


@dataclass
class MemoryDimensionPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionPolicy]
    order: list[str]

    def find(self, code: str) -> DimensionPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionPolicy) -> None:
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

    def list(self) -> list[DimensionPolicy]:
        out: list[DimensionPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_policy_store() -> DimensionPolicyStore:
    return MemoryDimensionPolicyStore(items={}, order=[])


@dataclass
class CachedDimensionPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionPolicyStore
    entries: dict[str, DimensionPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionPolicy]:
        return self.inner.list()


def new_cached_dimension_policy_store(
    inner: MemoryDimensionPolicyStore,
    ttl: int,
    clock: Clock,
) -> DimensionPolicyStore:
    return CachedDimensionPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionPolicyQuery:
    """Selects dimension policies. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionPolicy]) -> list[DimensionPolicy]:
        matched: list[DimensionPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_policies(store: DimensionPolicyStore, query: DimensionPolicyQuery) -> list[DimensionPolicy]:
    return query.apply(store.list())


class DimensionPolicyFactor(Protocol):
    """One step of the dimension policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionPolicy, value: float) -> float: ...


@dataclass
class PercentDimensionPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDimensionPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DimensionPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDimensionPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionPolicyMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: DimensionPolicy, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class DimensionPolicyEngine:
    """Runs the dimension policy steps in order and keeps a trace of each."""

    steps: list[DimensionPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DimensionPolicy) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[DimensionPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dimension_policy_engine() -> DimensionPolicyEngine:
    return DimensionPolicyEngine(
        steps=[PercentDimensionPolicyAdjuster(percent=-5.8), TitleDimensionPolicyAdjuster(factors={"east": 1.26, "online": 0.76, "south": 0.87}), MinimumDimensionPolicyAdjuster(minimum=29.1), DimensionPolicyMinimumOffsetAdjuster(weight=1.26)],
        trace=[],
        floor=2.6,
        ceiling=52680.4,
    )


@dataclass
class DimensionPolicyView:
    """How screens and exports show a dimension policy."""

    code: str
    title: str
    weight: str
    dataset_id: str
    partition: str
    schema_version: str
    floor_value: str
    minimum: str
    window_days: str
    cost: str
    status_label: str


def to_dimension_policy_view(item: DimensionPolicy) -> DimensionPolicyView:
    return DimensionPolicyView(
        code=truncate(item.code, 120),
        title=item.title,
        weight=format(item.weight, ".2f"),
        dataset_id=item.dataset_id,
        partition=truncate(item.partition, 40),
        schema_version=str(item.schema_version),
        floor_value=format(item.floor_value, ".2f"),
        minimum=format(item.minimum, ".2f"),
        window_days=str(item.window_days),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_policy_views(items: list[DimensionPolicy]) -> list[DimensionPolicyView]:
    views: list[DimensionPolicyView] = []
    for item in items:
        views.append(to_dimension_policy_view(item))
    return views


def sum_dimension_policy_view(view: DimensionPolicyView) -> float:
    parsed_weight = float(view.weight)
    parsed_schema_version = int(view.schema_version)
    parsed_floor_value = float(view.floor_value)
    return parsed_weight + float(parsed_schema_version) + parsed_floor_value


@dataclass
class DimensionPolicyReport:
    """Totals of dimension policies by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_dimension_policy_report(title: str, items: list[DimensionPolicy], clock: Clock) -> DimensionPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return DimensionPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionPolicyCoordinator:
    """Moves dimension policies through their life cycle and keeps a journal of what it did."""

    store: DimensionPolicyStore
    validator: DimensionPolicyValidator
    clock: Clock
    journal: list[str]
    engine: DimensionPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionPolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionPolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension policy {code} not found")
        result = self.engine.price(item)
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


def new_dimension_policy_coordinator(store: DimensionPolicyStore, clock: Clock) -> DimensionPolicyCoordinator:
    return DimensionPolicyCoordinator(
        store=store,
        validator=default_dimension_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_policy_engine(),
    )


def probe_dimension_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def dimension_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_dimension_policy_code(code: str) -> str:
    """Puts a dimension policy code in its canonical DP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DP-"):
        return clean
    return f"DP-{clean.replace(' ', '-')}"


def merge_dimension_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_view_cycles_for_policy(items: list[ViewCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_dimension_policies_from_cycle(items: list[ViewCycle]) -> list[DimensionPolicy]:
    out: list[DimensionPolicy] = []
    for item in items:
        derived = new_dimension_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_dimension_policy(item: DimensionPolicy) -> float:
    return view_cycle_weight(6, True)
