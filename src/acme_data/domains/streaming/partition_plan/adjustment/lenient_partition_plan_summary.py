"""Lenient partition plan summaries: the record, its validation rules, stores, calculation, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.rollup.primary_replay_rollup import PrimaryReplayRollup
from acme_data.domains.streaming.replay.rollup.weighted_replay_exception import (
    normalize_weighted_replay_exception_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientPartitionPlanSummaryStatus(StrEnum):
    """Where a lenient partition plan summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientPartitionPlanSummary:
    """One lenient partition plan summary, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    grace_days: int
    owner_team: str
    contact_email: str
    window_days: int
    duration_minutes: int
    owner_id: str
    budget: float
    bytes_scanned: int
    status: LenientPartitionPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientPartitionPlanSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientPartitionPlanSummaryStatus) -> bool:
        match self.status:
            case LenientPartitionPlanSummaryStatus.REQUESTED:
                return next_ == LenientPartitionPlanSummaryStatus.GRANTED or next_ == LenientPartitionPlanSummaryStatus.REVOKED
            case LenientPartitionPlanSummaryStatus.GRANTED:
                return next_ == LenientPartitionPlanSummaryStatus.REVOKED or next_ == LenientPartitionPlanSummaryStatus.EXPIRED
            case LenientPartitionPlanSummaryStatus.REVOKED:
                return next_ == LenientPartitionPlanSummaryStatus.EXPIRED
        return False

    def move_to(self, next_: LenientPartitionPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient partition plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient partition plan summary'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.window_days), 2)

    def copy(self) -> LenientPartitionPlanSummary:
        return LenientPartitionPlanSummary(
            code=self.code,
            title=self.title,
            phone=self.phone,
            grace_days=self.grace_days,
            owner_team=self.owner_team,
            contact_email=self.contact_email,
            window_days=self.window_days,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_lenient_partition_plan_summary(code: str, title: str) -> LenientPartitionPlanSummary:
    """Starts a lenient partition plan summary in status requested."""
    return LenientPartitionPlanSummary(
        code=code,
        title=title,
        phone="",
        grace_days=0,
        owner_team="",
        contact_email="",
        window_days=0,
        duration_minutes=0,
        owner_id="",
        budget=0.0,
        bytes_scanned=0,
        status=LenientPartitionPlanSummaryStatus.REQUESTED,
    )


class LenientPartitionPlanSummaryRule(Protocol):
    """A rule a lenient partition plan summary must pass. Check returns its problems, or none."""

    def check(self, item: LenientPartitionPlanSummary) -> list[str]: ...


@dataclass
class LenientPartitionPlanSummaryRequiredOwnerTeamRule:
    message: str

    def check(self, item: LenientPartitionPlanSummary) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientPartitionPlanSummaryTitleLengthRule:
    max_length: int

    def check(self, item: LenientPartitionPlanSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientPartitionPlanSummaryRequiredTitleRule:
    message: str

    def check(self, item: LenientPartitionPlanSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientPartitionPlanSummaryAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: LenientPartitionPlanSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is missing"]
        return []


@dataclass
class LenientPartitionPlanSummaryCodePrefixRule:
    prefix: str

    def check(self, item: LenientPartitionPlanSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientPartitionPlanSummaryValidator:
    """Runs every rule of a lenient partition plan summary."""

    rules: list[LenientPartitionPlanSummaryRule]

    def validate(self, item: LenientPartitionPlanSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientPartitionPlanSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientPartitionPlanSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_partition_plan_summary_validator() -> LenientPartitionPlanSummaryValidator:
    return LenientPartitionPlanSummaryValidator(
        rules=[LenientPartitionPlanSummaryRequiredOwnerTeamRule(message="lenient partition plan summary needs an entry"), LenientPartitionPlanSummaryTitleLengthRule(max_length=86400), LenientPartitionPlanSummaryRequiredTitleRule(message="lenient partition plan summary needs a value"), LenientPartitionPlanSummaryAllowedOwnerTeamRule(allowed=[]), LenientPartitionPlanSummaryCodePrefixRule(prefix="ACM")],
    )


class LenientPartitionPlanSummaryStore(Protocol):
    """Keeps lenient partition plan summaries by code."""

    def find(self, code: str) -> LenientPartitionPlanSummary | None: ...

    def save(self, item: LenientPartitionPlanSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientPartitionPlanSummary]: ...


@dataclass
class MemoryLenientPartitionPlanSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientPartitionPlanSummary]
    order: list[str]

    def find(self, code: str) -> LenientPartitionPlanSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientPartitionPlanSummary) -> None:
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

    def list(self) -> list[LenientPartitionPlanSummary]:
        out: list[LenientPartitionPlanSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_partition_plan_summary_store() -> LenientPartitionPlanSummaryStore:
    return MemoryLenientPartitionPlanSummaryStore(items={}, order=[])


@dataclass
class CachedLenientPartitionPlanSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientPartitionPlanSummaryStore
    entries: dict[str, LenientPartitionPlanSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientPartitionPlanSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientPartitionPlanSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientPartitionPlanSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientPartitionPlanSummary]:
        return self.inner.list()


def new_cached_lenient_partition_plan_summary_store(
    inner: MemoryLenientPartitionPlanSummaryStore,
    ttl: int,
    clock: Clock,
) -> LenientPartitionPlanSummaryStore:
    return CachedLenientPartitionPlanSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientPartitionPlanSummaryQuery:
    """Selects lenient partition plan summaries. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientPartitionPlanSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientPartitionPlanSummary]) -> list[LenientPartitionPlanSummary]:
        matched: list[LenientPartitionPlanSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_partition_plan_summaries(
    store: LenientPartitionPlanSummaryStore,
    query: LenientPartitionPlanSummaryQuery,
) -> list[LenientPartitionPlanSummary]:
    return query.apply(store.list())


class LenientPartitionPlanSummaryModifier(Protocol):
    """One step of the lenient partition plan summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientPartitionPlanSummary, value: float) -> float: ...


@dataclass
class MinimumLenientPartitionPlanSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientPartitionPlanSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientPartitionPlanSummaryBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: LenientPartitionPlanSummary, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class RoundingLenientPartitionPlanSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientPartitionPlanSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientPartitionPlanSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientPartitionPlanSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientPartitionPlanSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientPartitionPlanSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientPartitionPlanSummaryEngine:
    """Runs the lenient partition plan summary steps in order and keeps a trace of each."""

    steps: list[LenientPartitionPlanSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientPartitionPlanSummary) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientPartitionPlanSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_partition_plan_summary_engine() -> LenientPartitionPlanSummaryEngine:
    return LenientPartitionPlanSummaryEngine(
        steps=[MinimumLenientPartitionPlanSummaryAdjuster(minimum=38.0), LenientPartitionPlanSummaryBytesScannedOffsetAdjuster(weight=0.38), RoundingLenientPartitionPlanSummaryAdjuster(step=0.5), CapLenientPartitionPlanSummaryAdjuster(cap=48847.0), PercentLenientPartitionPlanSummaryAdjuster(percent=-22.9)],
        trace=[],
        floor=0.3,
        ceiling=45392.1,
    )


@dataclass
class LenientPartitionPlanSummaryReport:
    """Totals of lenient partition plan summaries by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_lenient_partition_plan_summary_report(
    title: str,
    items: list[LenientPartitionPlanSummary],
    clock: Clock,
) -> LenientPartitionPlanSummaryReport:
    groups: dict[str, list[LenientPartitionPlanSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientPartitionPlanSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return LenientPartitionPlanSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientPartitionPlanSummaryService:
    """Moves lenient partition plan summaries through their life cycle and keeps a journal of what it did."""

    store: LenientPartitionPlanSummaryStore
    validator: LenientPartitionPlanSummaryValidator
    clock: Clock
    journal: list[str]
    engine: LenientPartitionPlanSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient partition plan summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientPartitionPlanSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient partition plan summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientPartitionPlanSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient partition plan summary {code} not found")
        result = self.engine.evaluate(item)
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


def new_lenient_partition_plan_summary_service(
    store: LenientPartitionPlanSummaryStore,
    clock: Clock,
) -> LenientPartitionPlanSummaryService:
    return LenientPartitionPlanSummaryService(
        store=store,
        validator=default_lenient_partition_plan_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_partition_plan_summary_engine(),
    )


def lenient_partition_plan_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def lenient_partition_plan_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8341.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8341.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_replay_rollups_for_summary(items: list[PrimaryReplayRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_lenient_partition_plan_summaries_from_rollup(
    items: list[PrimaryReplayRollup],
) -> list[LenientPartitionPlanSummary]:
    out: list[LenientPartitionPlanSummary] = []
    for item in items:
        derived = new_lenient_partition_plan_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_lenient_partition_plan_summary(item: LenientPartitionPlanSummary) -> str:
    return normalize_weighted_replay_exception_code(item.code)
