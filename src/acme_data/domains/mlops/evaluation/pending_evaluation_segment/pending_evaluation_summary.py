"""Pending evaluation summaries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_rollup.global_deployment_segment import GlobalDeploymentSegment
from acme_data.domains.mlops.deployment.deployment_rollup.weighted_deployment_batch import (
    normalize_weighted_deployment_batch_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingEvaluationSummaryStatus(StrEnum):
    """Where a pending evaluation summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingEvaluationSummary:
    """A pending evaluation summary. Its code is unique within a tenant."""

    code: str
    title: str
    owner_team: str
    drift: float
    attempts: int
    feature_name: str
    notes: str
    budget: float
    partition: str
    ratio: float
    status: PendingEvaluationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingEvaluationSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingEvaluationSummaryStatus) -> bool:
        match self.status:
            case PendingEvaluationSummaryStatus.PLANNED:
                return next_ == PendingEvaluationSummaryStatus.SCHEDULED or next_ == PendingEvaluationSummaryStatus.IN_PROGRESS
            case PendingEvaluationSummaryStatus.SCHEDULED:
                return next_ == PendingEvaluationSummaryStatus.CANCELLED
            case PendingEvaluationSummaryStatus.IN_PROGRESS:
                match next_:
                    case PendingEvaluationSummaryStatus.COMPLETED | PendingEvaluationSummaryStatus.CANCELLED:
                        return True
                return False
            case PendingEvaluationSummaryStatus.COMPLETED:
                return next_ == PendingEvaluationSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: PendingEvaluationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending evaluation summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending evaluation summary'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.attempts) * self.ratio, 2)

    def copy(self) -> PendingEvaluationSummary:
        return PendingEvaluationSummary(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            drift=self.drift,
            attempts=self.attempts,
            feature_name=self.feature_name,
            notes=self.notes,
            budget=self.budget,
            partition=self.partition,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_evaluation_summary(code: str, title: str) -> PendingEvaluationSummary:
    """Starts a pending evaluation summary in status planned."""
    return PendingEvaluationSummary(
        code=code,
        title=title,
        owner_team="",
        drift=0.0,
        attempts=0,
        feature_name="",
        notes="",
        budget=0.0,
        partition="",
        ratio=0.0,
        status=PendingEvaluationSummaryStatus.PLANNED,
    )


class PendingEvaluationSummaryRule(Protocol):
    """A rule a pending evaluation summary must pass. Check returns its problems, or none."""

    def check(self, item: PendingEvaluationSummary) -> list[str]: ...


@dataclass
class PendingEvaluationSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingEvaluationSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class PendingEvaluationSummaryTitleLengthRule:
    max_length: int

    def check(self, item: PendingEvaluationSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingEvaluationSummaryRequiredTitleRule:
    message: str

    def check(self, item: PendingEvaluationSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingEvaluationSummaryValidator:
    """Runs every rule of a pending evaluation summary."""

    rules: list[PendingEvaluationSummaryRule]

    def validate(self, item: PendingEvaluationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingEvaluationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingEvaluationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_evaluation_summary_validator() -> PendingEvaluationSummaryValidator:
    return PendingEvaluationSummaryValidator(
        rules=[PendingEvaluationSummaryAllowedCodeRule(allowed=["fallback", "global", "seasonal"]), PendingEvaluationSummaryTitleLengthRule(max_length=64), PendingEvaluationSummaryRequiredTitleRule(message="pending evaluation summary needs this field")],
    )


class PendingEvaluationSummaryStore(Protocol):
    """Keeps pending evaluation summaries by code."""

    def find(self, code: str) -> PendingEvaluationSummary | None: ...

    def save(self, item: PendingEvaluationSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingEvaluationSummary]: ...


@dataclass
class MemoryPendingEvaluationSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingEvaluationSummary]
    order: list[str]

    def find(self, code: str) -> PendingEvaluationSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingEvaluationSummary) -> None:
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

    def list(self) -> list[PendingEvaluationSummary]:
        out: list[PendingEvaluationSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_evaluation_summary_store() -> PendingEvaluationSummaryStore:
    return MemoryPendingEvaluationSummaryStore(items={}, order=[])


@dataclass
class CachedPendingEvaluationSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingEvaluationSummaryStore
    entries: dict[str, PendingEvaluationSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingEvaluationSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingEvaluationSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingEvaluationSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingEvaluationSummary]:
        return self.inner.list()


def new_cached_pending_evaluation_summary_store(
    inner: MemoryPendingEvaluationSummaryStore,
    ttl: int,
    clock: Clock,
) -> PendingEvaluationSummaryStore:
    return CachedPendingEvaluationSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingEvaluationSummaryQuery:
    """Selects pending evaluation summaries. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingEvaluationSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingEvaluationSummary]) -> list[PendingEvaluationSummary]:
        matched: list[PendingEvaluationSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_evaluation_summaries(
    store: PendingEvaluationSummaryStore,
    query: PendingEvaluationSummaryQuery,
) -> list[PendingEvaluationSummary]:
    return query.apply(store.list())


class PendingEvaluationSummaryAdjuster(Protocol):
    """One step of the pending evaluation summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingEvaluationSummary, value: float) -> float: ...


@dataclass
class PercentPendingEvaluationSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingEvaluationSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingEvaluationSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingEvaluationSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamPendingEvaluationSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PendingEvaluationSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingEvaluationSummaryEngine:
    """Runs the pending evaluation summary steps in order and keeps a trace of each."""

    steps: list[PendingEvaluationSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingEvaluationSummary) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingEvaluationSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_evaluation_summary_engine() -> PendingEvaluationSummaryEngine:
    return PendingEvaluationSummaryEngine(
        steps=[PercentPendingEvaluationSummaryAdjuster(percent=22.8), RoundingPendingEvaluationSummaryAdjuster(step=5.0), OwnerTeamPendingEvaluationSummaryAdjuster(factors={"east": 0.82, "retail": 1.17, "online": 0.72})],
        trace=[],
        floor=2.6,
        ceiling=69678.8,
    )


@dataclass
class PendingEvaluationSummaryView:
    """How screens and exports show a pending evaluation summary."""

    code: str
    title_text: str
    owner_team: str
    drift_text: str
    attempts_text: str
    feature_name: str
    notes_text: str
    budget: str
    partition: str
    ratio_text: str
    status_label: str


def to_pending_evaluation_summary_view(item: PendingEvaluationSummary) -> PendingEvaluationSummaryView:
    return PendingEvaluationSummaryView(
        code=item.code,
        title_text=item.title,
        owner_team=truncate(item.owner_team, 120),
        drift_text=format(item.drift, ".2f"),
        attempts_text=str(item.attempts),
        feature_name=item.feature_name,
        notes_text=truncate(item.notes, 64),
        budget=format(item.budget, ".2f"),
        partition=truncate(item.partition, 80),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_evaluation_summary_views(
    items: list[PendingEvaluationSummary],
) -> list[PendingEvaluationSummaryView]:
    views: list[PendingEvaluationSummaryView] = []
    for item in items:
        views.append(to_pending_evaluation_summary_view(item))
    return views


def sum_pending_evaluation_summary_view(view: PendingEvaluationSummaryView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_attempts = int(view.attempts_text)
    parsed_budget = float(view.budget)
    return parsed_drift + float(parsed_attempts) + parsed_budget


@dataclass
class PendingEvaluationSummaryReport:
    """Totals of pending evaluation summaries by owner team."""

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


def build_pending_evaluation_summary_report(
    title: str,
    items: list[PendingEvaluationSummary],
    clock: Clock,
) -> PendingEvaluationSummaryReport:
    groups: dict[str, list[PendingEvaluationSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingEvaluationSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PendingEvaluationSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingEvaluationSummaryService:
    """Moves pending evaluation summaries through their life cycle and keeps a journal of what it did."""

    store: PendingEvaluationSummaryStore
    validator: PendingEvaluationSummaryValidator
    clock: Clock
    journal: list[str]
    engine: PendingEvaluationSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingEvaluationSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingEvaluationSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending evaluation summary {code} not found")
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


def new_pending_evaluation_summary_service(
    store: PendingEvaluationSummaryStore,
    clock: Clock,
) -> PendingEvaluationSummaryService:
    return PendingEvaluationSummaryService(
        store=store,
        validator=default_pending_evaluation_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_evaluation_summary_engine(),
    )


def pending_evaluation_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47487.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47487.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_pending_evaluation_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-evaluation-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_evaluation_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_global_deployment_segments_for_summary(items: list[GlobalDeploymentSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_pending_evaluation_summaries_from_segment(
    items: list[GlobalDeploymentSegment],
) -> list[PendingEvaluationSummary]:
    out: list[PendingEvaluationSummary] = []
    for item in items:
        derived = new_pending_evaluation_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_pending_evaluation_summary(item: PendingEvaluationSummary) -> str:
    return normalize_weighted_deployment_batch_code(item.code)
