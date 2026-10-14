"""View plans: the record, its validation rules, stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.rollup.dimension_target import DimensionTarget, classify_dimension_target
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewPlanStatus(StrEnum):
    """Where a view plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewPlan:
    """A view plan as the view team keeps it."""

    code: str
    name: str
    margin: float
    rate: float
    phone: str
    duration_minutes: int
    external_ref: str
    status: ViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewPlanStatus) -> bool:
        match self.status:
            case ViewPlanStatus.REQUESTED:
                match next_:
                    case ViewPlanStatus.EXPIRED:
                        return True
                return False
            case ViewPlanStatus.GRANTED:
                return next_ == ViewPlanStatus.REVOKED or next_ == ViewPlanStatus.EXPIRED
            case ViewPlanStatus.REVOKED:
                match next_:
                    case ViewPlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(self.rate * float(self.duration_minutes), 2)

    def copy(self) -> ViewPlan:
        return ViewPlan(
            code=self.code,
            name=self.name,
            margin=self.margin,
            rate=self.rate,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_plan(code: str, name: str) -> ViewPlan:
    """Starts a view plan in status requested."""
    return ViewPlan(
        code=code,
        name=name,
        margin=0.0,
        rate=0.0,
        phone="",
        duration_minutes=0,
        external_ref="",
        status=ViewPlanStatus.REQUESTED,
    )


class ViewPlanRule(Protocol):
    """A rule a view plan must pass. Check returns its problems, or none."""

    def check(self, item: ViewPlan) -> list[str]: ...


@dataclass
class ViewPlanCodeLengthRule:
    max_length: int

    def check(self, item: ViewPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewPlanRequiredPhoneRule:
    message: str

    def check(self, item: ViewPlan) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewPlanExternalRefLengthRule:
    max_length: int

    def check(self, item: ViewPlan) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewPlanRateRangeRule:
    min: float
    max: float

    def check(self, item: ViewPlan) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewPlanRequiredNameRule:
    message: str

    def check(self, item: ViewPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewPlanDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ViewPlan) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ViewPlanValidator:
    """Runs every rule of a view plan."""

    rules: list[ViewPlanRule]

    def validate(self, item: ViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_plan_validator() -> ViewPlanValidator:
    return ViewPlanValidator(
        rules=[ViewPlanCodeLengthRule(max_length=64), ViewPlanRequiredPhoneRule(message="view plan needs this field"), ViewPlanExternalRefLengthRule(max_length=64), ViewPlanRateRangeRule(min=9.4, max=4471.7), ViewPlanRequiredNameRule(message="view plan needs this field"), ViewPlanDurationMinutesRangeRule(min=120, max=120)],
    )


class ViewPlanStore(Protocol):
    """Keeps view plans by code."""

    def find(self, code: str) -> ViewPlan | None: ...

    def save(self, item: ViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewPlan]: ...


@dataclass
class MemoryViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewPlan]
    order: list[str]

    def find(self, code: str) -> ViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewPlan) -> None:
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

    def list(self) -> list[ViewPlan]:
        out: list[ViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_plan_store() -> ViewPlanStore:
    return MemoryViewPlanStore(items={}, order=[])


@dataclass
class CachedViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewPlanStore
    entries: dict[str, ViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewPlan]:
        return self.inner.list()


def new_cached_view_plan_store(inner: MemoryViewPlanStore, ttl: int, clock: Clock) -> ViewPlanStore:
    return CachedViewPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewPlanQuery:
    """Selects view plans. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewPlan]) -> list[ViewPlan]:
        matched: list[ViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_plans(store: ViewPlanStore, query: ViewPlanQuery) -> list[ViewPlan]:
    return query.apply(store.list())


@dataclass
class ViewPlanReport:
    """Totals of view plans by name."""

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


def build_view_plan_report(title: str, items: list[ViewPlan], clock: Clock) -> ViewPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ViewPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_view_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_view_plan_code(code: str) -> str:
    """Puts a view plan code in its canonical VP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VP-"):
        return clean
    return f"VP-{clean.replace(' ', '-')}"


def view_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_view_plan(score: float) -> str:
    """Names the band a view plan score falls in."""
    if score < 5.2:
        return "watch"
    if score < 12.3:
        return "elevated"
    if score < 84.6:
        return "minimal"
    return "low"


def summarize_dimension_targets_for_plan(items: list[DimensionTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_view_plans_from_target(items: list[DimensionTarget]) -> list[ViewPlan]:
    out: list[ViewPlan] = []
    for item in items:
        derived = new_view_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_view_plan(item: ViewPlan) -> str:
    return classify_dimension_target(item.projected_exposure())
