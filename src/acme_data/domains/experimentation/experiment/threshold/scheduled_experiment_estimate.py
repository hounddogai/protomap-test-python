"""Scheduled experiment estimates: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExperimentEstimateStatus(StrEnum):
    """Where a scheduled experiment estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledExperimentEstimate:
    """A scheduled experiment estimate as the experiment team keeps it."""

    code: str
    title: str
    job_id: str
    model_id: str
    starts_at: int
    feature_name: str
    locale: str
    updated_at: int
    limit: int
    status: ScheduledExperimentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExperimentEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExperimentEstimateStatus) -> bool:
        match self.status:
            case ScheduledExperimentEstimateStatus.DRAFT:
                match next_:
                    case ScheduledExperimentEstimateStatus.ACTIVE | ScheduledExperimentEstimateStatus.SUSPENDED:
                        return True
                return False
            case ScheduledExperimentEstimateStatus.PENDING:
                return next_ == ScheduledExperimentEstimateStatus.CLOSED
            case ScheduledExperimentEstimateStatus.ACTIVE:
                return next_ == ScheduledExperimentEstimateStatus.SUSPENDED
            case ScheduledExperimentEstimateStatus.SUSPENDED:
                return next_ == ScheduledExperimentEstimateStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledExperimentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled experiment estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled experiment estimate'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.starts_at) * float(self.updated_at), 2)

    def copy(self) -> ScheduledExperimentEstimate:
        return ScheduledExperimentEstimate(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            model_id=self.model_id,
            starts_at=self.starts_at,
            feature_name=self.feature_name,
            locale=self.locale,
            updated_at=self.updated_at,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_experiment_estimate(code: str, title: str) -> ScheduledExperimentEstimate:
    """Starts a scheduled experiment estimate in status draft."""
    return ScheduledExperimentEstimate(
        code=code,
        title=title,
        job_id="",
        model_id="",
        starts_at=0,
        feature_name="",
        locale="",
        updated_at=0,
        limit=0,
        status=ScheduledExperimentEstimateStatus.DRAFT,
    )


class ScheduledExperimentEstimateRule(Protocol):
    """A rule a scheduled experiment estimate must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExperimentEstimate) -> list[str]: ...


@dataclass
class ScheduledExperimentEstimateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExperimentEstimate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExperimentEstimateRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledExperimentEstimate) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExperimentEstimateLimitRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExperimentEstimate) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExperimentEstimateJobIdLengthRule:
    max_length: int

    def check(self, item: ScheduledExperimentEstimate) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExperimentEstimateModelIdLengthRule:
    max_length: int

    def check(self, item: ScheduledExperimentEstimate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExperimentEstimateTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledExperimentEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExperimentEstimateValidator:
    """Runs every rule of a scheduled experiment estimate."""

    rules: list[ScheduledExperimentEstimateRule]

    def validate(self, item: ScheduledExperimentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExperimentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExperimentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_experiment_estimate_validator() -> ScheduledExperimentEstimateValidator:
    return ScheduledExperimentEstimateValidator(
        rules=[ScheduledExperimentEstimateUpdatedAtRangeRule(min=64, max=1000), ScheduledExperimentEstimateRequiredModelIdRule(message="scheduled experiment estimate needs a value"), ScheduledExperimentEstimateLimitRangeRule(min=32, max=32), ScheduledExperimentEstimateJobIdLengthRule(max_length=3600), ScheduledExperimentEstimateModelIdLengthRule(max_length=80), ScheduledExperimentEstimateTitleLengthRule(max_length=120)],
    )


class ScheduledExperimentEstimateStore(Protocol):
    """Keeps scheduled experiment estimates by code."""

    def find(self, code: str) -> ScheduledExperimentEstimate | None: ...

    def save(self, item: ScheduledExperimentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExperimentEstimate]: ...


@dataclass
class MemoryScheduledExperimentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExperimentEstimate]
    order: list[str]

    def find(self, code: str) -> ScheduledExperimentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExperimentEstimate) -> None:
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

    def list(self) -> list[ScheduledExperimentEstimate]:
        out: list[ScheduledExperimentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_experiment_estimate_store() -> ScheduledExperimentEstimateStore:
    return MemoryScheduledExperimentEstimateStore(items={}, order=[])


@dataclass
class CachedScheduledExperimentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExperimentEstimateStore
    entries: dict[str, ScheduledExperimentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExperimentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExperimentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExperimentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExperimentEstimate]:
        return self.inner.list()


def new_cached_scheduled_experiment_estimate_store(
    inner: MemoryScheduledExperimentEstimateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExperimentEstimateStore:
    return CachedScheduledExperimentEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExperimentEstimateQuery:
    """Selects scheduled experiment estimates. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExperimentEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExperimentEstimate]) -> list[ScheduledExperimentEstimate]:
        matched: list[ScheduledExperimentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_experiment_estimates(
    store: ScheduledExperimentEstimateStore,
    query: ScheduledExperimentEstimateQuery,
) -> list[ScheduledExperimentEstimate]:
    return query.apply(store.list())


@dataclass
class ScheduledExperimentEstimateView:
    """How screens and exports show a scheduled experiment estimate."""

    code: str
    title_text: str
    job_id: str
    model_id_text: str
    starts_at: str
    feature_name: str
    locale: str
    updated_at: str
    limit: str
    status_label: str


def to_scheduled_experiment_estimate_view(item: ScheduledExperimentEstimate) -> ScheduledExperimentEstimateView:
    return ScheduledExperimentEstimateView(
        code=item.code,
        title_text=item.title,
        job_id=item.job_id,
        model_id_text=item.model_id,
        starts_at=str(item.starts_at),
        feature_name=truncate(item.feature_name, 80),
        locale=item.locale,
        updated_at=str(item.updated_at),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_experiment_estimate_views(
    items: list[ScheduledExperimentEstimate],
) -> list[ScheduledExperimentEstimateView]:
    views: list[ScheduledExperimentEstimateView] = []
    for item in items:
        views.append(to_scheduled_experiment_estimate_view(item))
    return views


def sum_scheduled_experiment_estimate_view(view: ScheduledExperimentEstimateView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_updated_at = int(view.updated_at)
    parsed_limit = int(view.limit)
    return float(parsed_starts_at) + float(parsed_updated_at) + float(parsed_limit)


@dataclass
class ScheduledExperimentEstimateReport:
    """Totals of scheduled experiment estimates by locale."""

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


def build_scheduled_experiment_estimate_report(
    title: str,
    items: list[ScheduledExperimentEstimate],
    clock: Clock,
) -> ScheduledExperimentEstimateReport:
    groups: dict[str, list[ScheduledExperimentEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExperimentEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ScheduledExperimentEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledExperimentEstimateService:
    """Moves scheduled experiment estimates through their life cycle and keeps a journal of what it did."""

    store: ScheduledExperimentEstimateStore
    validator: ScheduledExperimentEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExperimentEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled experiment estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExperimentEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_experiment_estimate_service(
    store: ScheduledExperimentEstimateStore,
    clock: Clock,
) -> ScheduledExperimentEstimateService:
    return ScheduledExperimentEstimateService(
        store=store,
        validator=default_scheduled_experiment_estimate_validator(),
        clock=clock,
        journal=[],
    )


def probe_scheduled_experiment_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-experiment-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_experiment_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def scheduled_experiment_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70737.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70737.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_experiment_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
