"""Weighted join path proposals: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.exception.capped_query_plan_exception import (
    CappedQueryPlanException,
    capped_query_plan_exception_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedJoinPathProposalStatus(StrEnum):
    """Where a weighted join path proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedJoinPathProposal:
    """A weighted join path proposal as the join path team keeps it."""

    code: str
    title: str
    freshness_hours: int
    timezone: str
    locale: str
    created_at: int
    archived: bool
    ceiling: float
    window_days: int
    status: WeightedJoinPathProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedJoinPathProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedJoinPathProposalStatus) -> bool:
        match self.status:
            case WeightedJoinPathProposalStatus.REQUESTED:
                match next_:
                    case WeightedJoinPathProposalStatus.REVOKED | WeightedJoinPathProposalStatus.EXPIRED:
                        return True
                return False
            case WeightedJoinPathProposalStatus.GRANTED:
                return next_ == WeightedJoinPathProposalStatus.EXPIRED
            case WeightedJoinPathProposalStatus.REVOKED:
                match next_:
                    case WeightedJoinPathProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedJoinPathProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted join path proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted join path proposal'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.created_at) * self.ceiling, 2)

    def copy(self) -> WeightedJoinPathProposal:
        return WeightedJoinPathProposal(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            locale=self.locale,
            created_at=self.created_at,
            archived=self.archived,
            ceiling=self.ceiling,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_join_path_proposal(code: str, title: str) -> WeightedJoinPathProposal:
    """Starts a weighted join path proposal in status requested."""
    return WeightedJoinPathProposal(
        code=code,
        title=title,
        freshness_hours=0,
        timezone="",
        locale="",
        created_at=0,
        archived=False,
        ceiling=0.0,
        window_days=0,
        status=WeightedJoinPathProposalStatus.REQUESTED,
    )


class WeightedJoinPathProposalRule(Protocol):
    """A rule a weighted join path proposal must pass. Check returns its problems, or none."""

    def check(self, item: WeightedJoinPathProposal) -> list[str]: ...


@dataclass
class WeightedJoinPathProposalRequiredLocaleRule:
    message: str

    def check(self, item: WeightedJoinPathProposal) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedJoinPathProposalCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedJoinPathProposal) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class WeightedJoinPathProposalTitleLengthRule:
    max_length: int

    def check(self, item: WeightedJoinPathProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedJoinPathProposalRequiredCodeRule:
    message: str

    def check(self, item: WeightedJoinPathProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedJoinPathProposalCodePrefixRule:
    prefix: str

    def check(self, item: WeightedJoinPathProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedJoinPathProposalAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: WeightedJoinPathProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is blocked"]
        return []


@dataclass
class WeightedJoinPathProposalValidator:
    """Runs every rule of a weighted join path proposal."""

    rules: list[WeightedJoinPathProposalRule]

    def validate(self, item: WeightedJoinPathProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedJoinPathProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedJoinPathProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_join_path_proposal_validator() -> WeightedJoinPathProposalValidator:
    return WeightedJoinPathProposalValidator(
        rules=[WeightedJoinPathProposalRequiredLocaleRule(message="weighted join path proposal needs an entry"), WeightedJoinPathProposalCreatedAtRangeRule(min=16, max=86400), WeightedJoinPathProposalTitleLengthRule(max_length=64), WeightedJoinPathProposalRequiredCodeRule(message="weighted join path proposal needs this field"), WeightedJoinPathProposalCodePrefixRule(prefix="REF"), WeightedJoinPathProposalAllowedLocaleRule(allowed=["default", "legacy", "pending"])],
    )


class WeightedJoinPathProposalStore(Protocol):
    """Keeps weighted join path proposals by code."""

    def find(self, code: str) -> WeightedJoinPathProposal | None: ...

    def save(self, item: WeightedJoinPathProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedJoinPathProposal]: ...


@dataclass
class MemoryWeightedJoinPathProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedJoinPathProposal]
    order: list[str]

    def find(self, code: str) -> WeightedJoinPathProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedJoinPathProposal) -> None:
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

    def list(self) -> list[WeightedJoinPathProposal]:
        out: list[WeightedJoinPathProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_join_path_proposal_store() -> WeightedJoinPathProposalStore:
    return MemoryWeightedJoinPathProposalStore(items={}, order=[])


@dataclass
class CachedWeightedJoinPathProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedJoinPathProposalStore
    entries: dict[str, WeightedJoinPathProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedJoinPathProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedJoinPathProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedJoinPathProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedJoinPathProposal]:
        return self.inner.list()


def new_cached_weighted_join_path_proposal_store(
    inner: MemoryWeightedJoinPathProposalStore,
    ttl: int,
    clock: Clock,
) -> WeightedJoinPathProposalStore:
    return CachedWeightedJoinPathProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedJoinPathProposalQuery:
    """Selects weighted join path proposals. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedJoinPathProposal) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedJoinPathProposal]) -> list[WeightedJoinPathProposal]:
        matched: list[WeightedJoinPathProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_join_path_proposals(
    store: WeightedJoinPathProposalStore,
    query: WeightedJoinPathProposalQuery,
) -> list[WeightedJoinPathProposal]:
    return query.apply(store.list())


class WeightedJoinPathProposalStep(Protocol):
    """One step of the weighted join path proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedJoinPathProposal, value: float) -> float: ...


@dataclass
class RoundingWeightedJoinPathProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedJoinPathProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedJoinPathProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedJoinPathProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedJoinPathProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedJoinPathProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedJoinPathProposalCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: WeightedJoinPathProposal, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class LocaleWeightedJoinPathProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WeightedJoinPathProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedJoinPathProposalEngine:
    """Runs the weighted join path proposal steps in order and keeps a trace of each."""

    steps: list[WeightedJoinPathProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedJoinPathProposal) -> float:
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

    def evaluate_all(self, items: list[WeightedJoinPathProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_join_path_proposal_engine(flags: Registry) -> WeightedJoinPathProposalEngine:
    return WeightedJoinPathProposalEngine(
        steps=[RoundingWeightedJoinPathProposalAdjuster(step=0.5), PercentWeightedJoinPathProposalAdjuster(percent=-7.5), FlaggedWeightedJoinPathProposalAdjuster(flags=flags, flag="weighted-join-path-proposal-tiered", percent=6.3), WeightedJoinPathProposalCeilingOffsetAdjuster(weight=1.0), LocaleWeightedJoinPathProposalAdjuster(factors={"retail": 1.11})],
        trace=[],
        floor=2.4,
        ceiling=39511.8,
    )


@dataclass
class WeightedJoinPathProposalView:
    """How screens and exports show a weighted join path proposal."""

    code: str
    title_text: str
    freshness_hours: str
    timezone: str
    locale: str
    created_at_text: str
    archived: str
    ceiling: str
    window_days: str
    status_label: str


def to_weighted_join_path_proposal_view(item: WeightedJoinPathProposal) -> WeightedJoinPathProposalView:
    return WeightedJoinPathProposalView(
        code=truncate(item.code, 64),
        title_text=item.title,
        freshness_hours=str(item.freshness_hours),
        timezone=item.timezone,
        locale=item.locale,
        created_at_text=str(item.created_at),
        archived=f"{item.archived}",
        ceiling=format(item.ceiling, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_join_path_proposal_views(
    items: list[WeightedJoinPathProposal],
) -> list[WeightedJoinPathProposalView]:
    views: list[WeightedJoinPathProposalView] = []
    for item in items:
        views.append(to_weighted_join_path_proposal_view(item))
    return views


def sum_weighted_join_path_proposal_view(view: WeightedJoinPathProposalView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_created_at = int(view.created_at_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_freshness_hours) + float(parsed_created_at) + parsed_ceiling


@dataclass
class WeightedJoinPathProposalReport:
    """Totals of weighted join path proposals by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_weighted_join_path_proposal_report(
    title: str,
    items: list[WeightedJoinPathProposal],
    clock: Clock,
) -> WeightedJoinPathProposalReport:
    groups: dict[str, list[WeightedJoinPathProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedJoinPathProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return WeightedJoinPathProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedJoinPathProposalDesk:
    """Moves weighted join path proposals through their life cycle and keeps a journal of what it did."""

    store: WeightedJoinPathProposalStore
    validator: WeightedJoinPathProposalValidator
    clock: Clock
    journal: list[str]
    engine: WeightedJoinPathProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted join path proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedJoinPathProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted join path proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedJoinPathProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted join path proposal {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_weighted_join_path_proposal_desk(
    store: WeightedJoinPathProposalStore,
    clock: Clock,
    flags: Registry,
) -> WeightedJoinPathProposalDesk:
    return WeightedJoinPathProposalDesk(
        store=store,
        validator=default_weighted_join_path_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_join_path_proposal_engine(flags),
    )


def weighted_join_path_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_join_path_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_weighted_join_path_proposal(score: float) -> str:
    """Names the band a weighted join path proposal score falls in."""
    if score < 3.2:
        return "high"
    if score < 7.5:
        return "watch"
    return "low"


def weighted_join_path_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46862.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46862.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_query_plan_exceptions_for_proposal(items: list[CappedQueryPlanException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_weighted_join_path_proposals_from_exception(
    items: list[CappedQueryPlanException],
) -> list[WeightedJoinPathProposal]:
    out: list[WeightedJoinPathProposal] = []
    for item in items:
        derived = new_weighted_join_path_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_weighted_join_path_proposal(item: WeightedJoinPathProposal) -> float:
    return capped_query_plan_exception_weight(4, True)
