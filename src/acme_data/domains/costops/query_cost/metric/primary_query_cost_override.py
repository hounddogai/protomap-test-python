"""Primary query cost overrides: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.policy.idle_cluster_policy import IdleClusterPolicy
from acme_data.domains.costops.idle_cluster.policy.lenient_idle_cluster_snapshot import (
    classify_lenient_idle_cluster_snapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryQueryCostOverrideStatus(StrEnum):
    """Where a primary query cost override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryQueryCostOverride:
    """A primary query cost override. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    locale: str
    owner_team: str
    freshness_hours: int
    contact_email: str
    threshold: float
    status: PrimaryQueryCostOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryCostOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryCostOverrideStatus) -> bool:
        match self.status:
            case PrimaryQueryCostOverrideStatus.IDLE:
                match next_:
                    case PrimaryQueryCostOverrideStatus.READY:
                        return True
                return False
            case PrimaryQueryCostOverrideStatus.WARMING:
                return next_ == PrimaryQueryCostOverrideStatus.DRAINING
            case PrimaryQueryCostOverrideStatus.READY:
                return next_ == PrimaryQueryCostOverrideStatus.DRAINING or next_ == PrimaryQueryCostOverrideStatus.STOPPED
            case PrimaryQueryCostOverrideStatus.DRAINING:
                match next_:
                    case PrimaryQueryCostOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQueryCostOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query cost override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(self.threshold + float(self.duration_minutes), 2)

    def copy(self) -> PrimaryQueryCostOverride:
        return PrimaryQueryCostOverride(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            locale=self.locale,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_query_cost_override(code: str, title: str) -> PrimaryQueryCostOverride:
    """Starts a primary query cost override in status idle."""
    return PrimaryQueryCostOverride(
        code=code,
        title=title,
        duration_minutes=0,
        locale="",
        owner_team="",
        freshness_hours=0,
        contact_email="",
        threshold=0.0,
        status=PrimaryQueryCostOverrideStatus.IDLE,
    )


class PrimaryQueryCostOverrideRule(Protocol):
    """A rule a primary query cost override must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryCostOverride) -> list[str]: ...


@dataclass
class PrimaryQueryCostOverrideDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostOverride) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryCostOverrideRequiredTitleRule:
    message: str

    def check(self, item: PrimaryQueryCostOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostOverrideOwnerTeamLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryCostOverride) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryCostOverrideRequiredOwnerTeamRule:
    message: str

    def check(self, item: PrimaryQueryCostOverride) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostOverrideThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryQueryCostOverride) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryCostOverrideRequiredLocaleRule:
    message: str

    def check(self, item: PrimaryQueryCostOverride) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostOverrideValidator:
    """Runs every rule of a primary query cost override."""

    rules: list[PrimaryQueryCostOverrideRule]

    def validate(self, item: PrimaryQueryCostOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryCostOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryCostOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_cost_override_validator() -> PrimaryQueryCostOverrideValidator:
    return PrimaryQueryCostOverrideValidator(
        rules=[PrimaryQueryCostOverrideDurationMinutesRangeRule(min=255, max=3600), PrimaryQueryCostOverrideRequiredTitleRule(message="primary query cost override needs an entry"), PrimaryQueryCostOverrideOwnerTeamLengthRule(max_length=80), PrimaryQueryCostOverrideRequiredOwnerTeamRule(message="primary query cost override needs an entry"), PrimaryQueryCostOverrideThresholdRangeRule(min=8.5, max=83.5), PrimaryQueryCostOverrideRequiredLocaleRule(message="primary query cost override needs an entry")],
    )


class PrimaryQueryCostOverrideStore(Protocol):
    """Keeps primary query cost overrides by code."""

    def find(self, code: str) -> PrimaryQueryCostOverride | None: ...

    def save(self, item: PrimaryQueryCostOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQueryCostOverride]: ...


@dataclass
class MemoryPrimaryQueryCostOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQueryCostOverride]
    order: list[str]

    def find(self, code: str) -> PrimaryQueryCostOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQueryCostOverride) -> None:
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

    def list(self) -> list[PrimaryQueryCostOverride]:
        out: list[PrimaryQueryCostOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_query_cost_override_store() -> PrimaryQueryCostOverrideStore:
    return MemoryPrimaryQueryCostOverrideStore(items={}, order=[])


@dataclass
class CachedPrimaryQueryCostOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQueryCostOverrideStore
    entries: dict[str, PrimaryQueryCostOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQueryCostOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQueryCostOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQueryCostOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQueryCostOverride]:
        return self.inner.list()


def new_cached_primary_query_cost_override_store(
    inner: MemoryPrimaryQueryCostOverrideStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQueryCostOverrideStore:
    return CachedPrimaryQueryCostOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQueryCostOverrideQuery:
    """Selects primary query cost overrides. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQueryCostOverride) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQueryCostOverride]) -> list[PrimaryQueryCostOverride]:
        matched: list[PrimaryQueryCostOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_query_cost_overrides(
    store: PrimaryQueryCostOverrideStore,
    query: PrimaryQueryCostOverrideQuery,
) -> list[PrimaryQueryCostOverride]:
    return query.apply(store.list())


class PrimaryQueryCostOverrideModifier(Protocol):
    """One step of the primary query cost override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryCostOverride, value: float) -> float: ...


@dataclass
class CapPrimaryQueryCostOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryQueryCostOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryQueryCostOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryQueryCostOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryQueryCostOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryQueryCostOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryQueryCostOverrideEngine:
    """Runs the primary query cost override steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryCostOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryQueryCostOverride) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PrimaryQueryCostOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_query_cost_override_engine() -> PrimaryQueryCostOverrideEngine:
    return PrimaryQueryCostOverrideEngine(
        steps=[CapPrimaryQueryCostOverrideAdjuster(cap=17767.0), MinimumPrimaryQueryCostOverrideAdjuster(minimum=29.7), RoundingPrimaryQueryCostOverrideAdjuster(step=5.0)],
        trace=[],
        floor=1.1,
        ceiling=20989.5,
    )


@dataclass
class PrimaryQueryCostOverrideView:
    """How screens and exports show a primary query cost override."""

    code: str
    title: str
    duration_minutes: str
    locale: str
    owner_team: str
    freshness_hours_text: str
    contact_email_text: str
    threshold: str
    status_label: str


def to_primary_query_cost_override_view(item: PrimaryQueryCostOverride) -> PrimaryQueryCostOverrideView:
    return PrimaryQueryCostOverrideView(
        code=item.code,
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        locale=item.locale,
        owner_team=truncate(item.owner_team, 64),
        freshness_hours_text=str(item.freshness_hours),
        contact_email_text=item.contact_email,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_query_cost_override_views(
    items: list[PrimaryQueryCostOverride],
) -> list[PrimaryQueryCostOverrideView]:
    views: list[PrimaryQueryCostOverrideView] = []
    for item in items:
        views.append(to_primary_query_cost_override_view(item))
    return views


def sum_primary_query_cost_override_view(view: PrimaryQueryCostOverrideView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_duration_minutes) + float(parsed_freshness_hours) + parsed_threshold


@dataclass
class PrimaryQueryCostOverrideReport:
    """Totals of primary query cost overrides by locale."""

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


def build_primary_query_cost_override_report(
    title: str,
    items: list[PrimaryQueryCostOverride],
    clock: Clock,
) -> PrimaryQueryCostOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryQueryCostOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryQueryCostOverrideService:
    """Moves primary query cost overrides through their life cycle and keeps a journal of what it did."""

    store: PrimaryQueryCostOverrideStore
    validator: PrimaryQueryCostOverrideValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryQueryCostOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost override {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryQueryCostOverrideStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryQueryCostOverrideStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost override {code} not found")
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


def new_primary_query_cost_override_service(
    store: PrimaryQueryCostOverrideStore,
    clock: Clock,
) -> PrimaryQueryCostOverrideService:
    return PrimaryQueryCostOverrideService(
        store=store,
        validator=default_primary_query_cost_override_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_query_cost_override_engine(),
    )


def probe_primary_query_cost_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-query-cost-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_query_cost_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_query_cost_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_query_cost_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56963.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56963.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_idle_cluster_policies_for_override(items: list[IdleClusterPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_query_cost_overrides_from_policy(
    items: list[IdleClusterPolicy],
) -> list[PrimaryQueryCostOverride]:
    out: list[PrimaryQueryCostOverride] = []
    for item in items:
        derived = new_primary_query_cost_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_primary_query_cost_override(item: PrimaryQueryCostOverride) -> str:
    return classify_lenient_idle_cluster_snapshot(item.weighted_exposure())
