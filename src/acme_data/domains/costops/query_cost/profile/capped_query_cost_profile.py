"""Capped query cost profiles: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_baseline.scheduled_warehouse_credit_baseline import (
    ScheduledWarehouseCreditBaseline,
    classify_scheduled_warehouse_credit_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedQueryCostProfileStatus(StrEnum):
    """Where a capped query cost profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedQueryCostProfile:
    """A capped query cost profile as the query cost team keeps it."""

    code: str
    name: str
    checksum: str
    summary: str
    partition: str
    limit: int
    visible: bool
    capacity: int
    model_id: str
    source: str
    updated_at: int
    status: CappedQueryCostProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryCostProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryCostProfileStatus) -> bool:
        match self.status:
            case CappedQueryCostProfileStatus.CREATED:
                match next_:
                    case CappedQueryCostProfileStatus.PUBLISHED | CappedQueryCostProfileStatus.RETIRED:
                        return True
                return False
            case CappedQueryCostProfileStatus.VALIDATED:
                return next_ == CappedQueryCostProfileStatus.PUBLISHED
            case CappedQueryCostProfileStatus.PUBLISHED:
                match next_:
                    case CappedQueryCostProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedQueryCostProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query cost profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(float(self.limit) * float(self.updated_at), 2)

    def copy(self) -> CappedQueryCostProfile:
        return CappedQueryCostProfile(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            summary=self.summary,
            partition=self.partition,
            limit=self.limit,
            visible=self.visible,
            capacity=self.capacity,
            model_id=self.model_id,
            source=self.source,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_query_cost_profile(code: str, name: str) -> CappedQueryCostProfile:
    """Starts a capped query cost profile in status created."""
    return CappedQueryCostProfile(
        code=code,
        name=name,
        checksum="",
        summary="",
        partition="",
        limit=0,
        visible=False,
        capacity=0,
        model_id="",
        source="",
        updated_at=0,
        status=CappedQueryCostProfileStatus.CREATED,
    )


class CappedQueryCostProfileRule(Protocol):
    """A rule a capped query cost profile must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryCostProfile) -> list[str]: ...


@dataclass
class CappedQueryCostProfileRequiredNameRule:
    message: str

    def check(self, item: CappedQueryCostProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryCostProfileLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedQueryCostProfile) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class CappedQueryCostProfileNameLengthRule:
    max_length: int

    def check(self, item: CappedQueryCostProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryCostProfileCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedQueryCostProfile) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryCostProfileRequiredChecksumRule:
    message: str

    def check(self, item: CappedQueryCostProfile) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryCostProfileValidator:
    """Runs every rule of a capped query cost profile."""

    rules: list[CappedQueryCostProfileRule]

    def validate(self, item: CappedQueryCostProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedQueryCostProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryCostProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_cost_profile_validator() -> CappedQueryCostProfileValidator:
    return CappedQueryCostProfileValidator(
        rules=[CappedQueryCostProfileRequiredNameRule(message="capped query cost profile needs an entry"), CappedQueryCostProfileLimitRangeRule(min=32, max=86400), CappedQueryCostProfileNameLengthRule(max_length=16), CappedQueryCostProfileCapacityRangeRule(min=16, max=32), CappedQueryCostProfileRequiredChecksumRule(message="capped query cost profile needs a value")],
    )


class CappedQueryCostProfileStore(Protocol):
    """Keeps capped query cost profiles by code."""

    def find(self, code: str) -> CappedQueryCostProfile | None: ...

    def save(self, item: CappedQueryCostProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQueryCostProfile]: ...


@dataclass
class MemoryCappedQueryCostProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQueryCostProfile]
    order: list[str]

    def find(self, code: str) -> CappedQueryCostProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQueryCostProfile) -> None:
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

    def list(self) -> list[CappedQueryCostProfile]:
        out: list[CappedQueryCostProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_query_cost_profile_store() -> CappedQueryCostProfileStore:
    return MemoryCappedQueryCostProfileStore(items={}, order=[])


@dataclass
class CachedCappedQueryCostProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQueryCostProfileStore
    entries: dict[str, CappedQueryCostProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQueryCostProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQueryCostProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQueryCostProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQueryCostProfile]:
        return self.inner.list()


def new_cached_capped_query_cost_profile_store(
    inner: MemoryCappedQueryCostProfileStore,
    ttl: int,
    clock: Clock,
) -> CappedQueryCostProfileStore:
    return CachedCappedQueryCostProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQueryCostProfileQuery:
    """Selects capped query cost profiles. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQueryCostProfile) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQueryCostProfile]) -> list[CappedQueryCostProfile]:
        matched: list[CappedQueryCostProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_query_cost_profiles(
    store: CappedQueryCostProfileStore,
    query: CappedQueryCostProfileQuery,
) -> list[CappedQueryCostProfile]:
    return query.apply(store.list())


class CappedQueryCostProfileFactor(Protocol):
    """One step of the capped query cost profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQueryCostProfile, value: float) -> float: ...


@dataclass
class CappedQueryCostProfileLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: CappedQueryCostProfile, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class CapCappedQueryCostProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedQueryCostProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedQueryCostProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQueryCostProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedQueryCostProfileEngine:
    """Runs the capped query cost profile steps in order and keeps a trace of each."""

    steps: list[CappedQueryCostProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedQueryCostProfile) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedQueryCostProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_query_cost_profile_engine() -> CappedQueryCostProfileEngine:
    return CappedQueryCostProfileEngine(
        steps=[CappedQueryCostProfileLimitOffsetAdjuster(weight=0.13), CapCappedQueryCostProfileAdjuster(cap=5826.0), RoundingCappedQueryCostProfileAdjuster(step=5.0)],
        trace=[],
        floor=1.0,
        ceiling=43331.7,
    )


@dataclass
class CappedQueryCostProfileView:
    """How screens and exports show a capped query cost profile."""

    code: str
    name_text: str
    checksum: str
    summary: str
    partition: str
    limit_text: str
    visible_text: str
    capacity_text: str
    model_id: str
    source: str
    updated_at_text: str
    status_label: str


def to_capped_query_cost_profile_view(item: CappedQueryCostProfile) -> CappedQueryCostProfileView:
    return CappedQueryCostProfileView(
        code=item.code,
        name_text=item.name,
        checksum=item.checksum,
        summary=item.summary,
        partition=item.partition,
        limit_text=str(item.limit),
        visible_text=f"{item.visible}",
        capacity_text=str(item.capacity),
        model_id=item.model_id,
        source=item.source,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_query_cost_profile_views(items: list[CappedQueryCostProfile]) -> list[CappedQueryCostProfileView]:
    views: list[CappedQueryCostProfileView] = []
    for item in items:
        views.append(to_capped_query_cost_profile_view(item))
    return views


def sum_capped_query_cost_profile_view(view: CappedQueryCostProfileView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_capacity = int(view.capacity_text)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_limit) + float(parsed_capacity) + float(parsed_updated_at)


@dataclass
class CappedQueryCostProfileReport:
    """Totals of capped query cost profiles by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_capped_query_cost_profile_report(
    title: str,
    items: list[CappedQueryCostProfile],
    clock: Clock,
) -> CappedQueryCostProfileReport:
    groups: dict[str, list[CappedQueryCostProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedQueryCostProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return CappedQueryCostProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedQueryCostProfileService:
    """Moves capped query cost profiles through their life cycle and keeps a journal of what it did."""

    store: CappedQueryCostProfileStore
    validator: CappedQueryCostProfileValidator
    clock: Clock
    journal: list[str]
    engine: CappedQueryCostProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedQueryCostProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedQueryCostProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_query_cost_profile_service(
    store: CappedQueryCostProfileStore,
    clock: Clock,
) -> CappedQueryCostProfileService:
    return CappedQueryCostProfileService(
        store=store,
        validator=default_capped_query_cost_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_query_cost_profile_engine(),
    )


def merge_capped_query_cost_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_query_cost_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_query_cost_profile_code(code: str) -> str:
    """Puts a capped query cost profile code in its canonical CQCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQCP-"):
        return clean
    return f"CQCP-{clean.replace(' ', '-')}"


def summarize_scheduled_warehouse_credit_baselines_for_profile(
    items: list[ScheduledWarehouseCreditBaseline],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_capped_query_cost_profiles_from_baseline(
    items: list[ScheduledWarehouseCreditBaseline],
) -> list[CappedQueryCostProfile]:
    out: list[CappedQueryCostProfile] = []
    for item in items:
        derived = new_capped_query_cost_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_capped_query_cost_profile(item: CappedQueryCostProfile) -> str:
    return classify_scheduled_warehouse_credit_baseline(item.effective_total())
