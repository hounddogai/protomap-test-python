"""Tag policy reservations: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.allocation.steward_allocation import (
    StewardAllocation,
    classify_steward_allocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyReservationStatus(StrEnum):
    """Where a tag policy reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TagPolicyReservation:
    """A tag policy reservation. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    amount: float
    archived: bool
    status: TagPolicyReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyReservationStatus) -> bool:
        match self.status:
            case TagPolicyReservationStatus.CREATED:
                return next_ == TagPolicyReservationStatus.PUBLISHED or next_ == TagPolicyReservationStatus.RETIRED
            case TagPolicyReservationStatus.VALIDATED:
                match next_:
                    case TagPolicyReservationStatus.PUBLISHED:
                        return True
                return False
            case TagPolicyReservationStatus.PUBLISHED:
                match next_:
                    case TagPolicyReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(self.cost + self.amount, 2)

    def copy(self) -> TagPolicyReservation:
        return TagPolicyReservation(
            code=self.code,
            label=self.label,
            cost=self.cost,
            amount=self.amount,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_reservation(code: str, label: str) -> TagPolicyReservation:
    """Starts a tag policy reservation in status created."""
    return TagPolicyReservation(
        code=code,
        label=label,
        cost=0.0,
        amount=0.0,
        archived=False,
        status=TagPolicyReservationStatus.CREATED,
    )


class TagPolicyReservationRule(Protocol):
    """A rule a tag policy reservation must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyReservation) -> list[str]: ...


@dataclass
class TagPolicyReservationAmountRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyReservation) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyReservationArchivedGuardRule:
    limit: float

    def check(self, item: TagPolicyReservation) -> list[str]:
        if item.archived and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while archived"]
        return []


@dataclass
class TagPolicyReservationCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyReservationRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyReservationValidator:
    """Runs every rule of a tag policy reservation."""

    rules: list[TagPolicyReservationRule]

    def validate(self, item: TagPolicyReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_reservation_validator() -> TagPolicyReservationValidator:
    return TagPolicyReservationValidator(
        rules=[TagPolicyReservationAmountRangeRule(min=5.5, max=2261.5), TagPolicyReservationArchivedGuardRule(limit=3.3), TagPolicyReservationCodePrefixRule(prefix="Q"), TagPolicyReservationRequiredCodeRule(message="tag policy reservation needs a value")],
    )


class TagPolicyReservationStore(Protocol):
    """Keeps tag policy reservations by code."""

    def find(self, code: str) -> TagPolicyReservation | None: ...

    def save(self, item: TagPolicyReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyReservation]: ...


@dataclass
class MemoryTagPolicyReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyReservation]
    order: list[str]

    def find(self, code: str) -> TagPolicyReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyReservation) -> None:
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

    def list(self) -> list[TagPolicyReservation]:
        out: list[TagPolicyReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_reservation_store() -> TagPolicyReservationStore:
    return MemoryTagPolicyReservationStore(items={}, order=[])


@dataclass
class CachedTagPolicyReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyReservationStore
    entries: dict[str, TagPolicyReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyReservation]:
        return self.inner.list()


def new_cached_tag_policy_reservation_store(
    inner: MemoryTagPolicyReservationStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyReservationStore:
    return CachedTagPolicyReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyReservationQuery:
    """Selects tag policy reservations. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyReservation]) -> list[TagPolicyReservation]:
        matched: list[TagPolicyReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_reservations(
    store: TagPolicyReservationStore,
    query: TagPolicyReservationQuery,
) -> list[TagPolicyReservation]:
    return query.apply(store.list())


class TagPolicyReservationAdjuster(Protocol):
    """One step of the tag policy reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyReservation, value: float) -> float: ...


@dataclass
class TieredTagPolicyReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTagPolicyReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTagPolicyReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTagPolicyReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TagPolicyReservationEngine:
    """Runs the tag policy reservation steps in order and keeps a trace of each."""

    steps: list[TagPolicyReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyReservation) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_reservation_engine() -> TagPolicyReservationEngine:
    return TagPolicyReservationEngine(
        steps=[TieredTagPolicyReservationAdjuster(bounds=[1310.0, 4865.0, 5079.0, 5832.0], rates=[1.14, 1.12, 0.81, 1.06]), PercentTagPolicyReservationAdjuster(percent=-19.3), RoundingTagPolicyReservationAdjuster(step=5.0), MinimumTagPolicyReservationAdjuster(minimum=1.9)],
        trace=[],
        floor=3.6,
        ceiling=40078.5,
    )


@dataclass
class TagPolicyReservationView:
    """How screens and exports show a tag policy reservation."""

    code: str
    label: str
    cost: str
    amount: str
    archived: str
    status_label: str


def to_tag_policy_reservation_view(item: TagPolicyReservation) -> TagPolicyReservationView:
    return TagPolicyReservationView(
        code=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        amount=format(item.amount, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_reservation_views(items: list[TagPolicyReservation]) -> list[TagPolicyReservationView]:
    views: list[TagPolicyReservationView] = []
    for item in items:
        views.append(to_tag_policy_reservation_view(item))
    return views


def sum_tag_policy_reservation_view(view: TagPolicyReservationView) -> float:
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount)
    return parsed_cost + parsed_amount


@dataclass
class TagPolicyReservationReport:
    """Totals of tag policy reservations by label."""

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


def build_tag_policy_reservation_report(
    title: str,
    items: list[TagPolicyReservation],
    clock: Clock,
) -> TagPolicyReservationReport:
    groups: dict[str, list[TagPolicyReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return TagPolicyReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def tag_policy_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53185.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53185.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_steward_allocations_for_reservation(items: list[StewardAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_tag_policy_reservations_from_allocation(items: list[StewardAllocation]) -> list[TagPolicyReservation]:
    out: list[TagPolicyReservation] = []
    for item in items:
        derived = new_tag_policy_reservation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_tag_policy_reservation(item: TagPolicyReservation) -> str:
    return classify_steward_allocation(item.projected_value())
