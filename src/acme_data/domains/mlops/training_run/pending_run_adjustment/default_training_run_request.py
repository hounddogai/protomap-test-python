"""Default training run requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultTrainingRunRequestStatus(StrEnum):
    """Where a default training run request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultTrainingRunRequest:
    """One default training run request, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    partition: str
    version: int
    category: str
    active: bool
    currency: str
    updated_at: int
    minimum: float
    budget: float
    status: DefaultTrainingRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTrainingRunRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultTrainingRunRequestStatus) -> bool:
        match self.status:
            case DefaultTrainingRunRequestStatus.NEW:
                return next_ == DefaultTrainingRunRequestStatus.RUNNING
            case DefaultTrainingRunRequestStatus.QUEUED:
                return next_ == DefaultTrainingRunRequestStatus.DONE or next_ == DefaultTrainingRunRequestStatus.FAILED
            case DefaultTrainingRunRequestStatus.RUNNING:
                match next_:
                    case DefaultTrainingRunRequestStatus.FAILED:
                        return True
                return False
            case DefaultTrainingRunRequestStatus.DONE:
                match next_:
                    case DefaultTrainingRunRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTrainingRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default training run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'default training run request'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.minimum * self.budget, 2)

    def copy(self) -> DefaultTrainingRunRequest:
        return DefaultTrainingRunRequest(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            partition=self.partition,
            version=self.version,
            category=self.category,
            active=self.active,
            currency=self.currency,
            updated_at=self.updated_at,
            minimum=self.minimum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_training_run_request(code: str, label: str) -> DefaultTrainingRunRequest:
    """Starts a default training run request in status new."""
    return DefaultTrainingRunRequest(
        code=code,
        label=label,
        job_id="",
        partition="",
        version=0,
        category="",
        active=False,
        currency="",
        updated_at=0,
        minimum=0.0,
        budget=0.0,
        status=DefaultTrainingRunRequestStatus.NEW,
    )


class DefaultTrainingRunRequestRule(Protocol):
    """A rule a default training run request must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTrainingRunRequest) -> list[str]: ...


@dataclass
class DefaultTrainingRunRequestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DefaultTrainingRunRequest) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class DefaultTrainingRunRequestAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: DefaultTrainingRunRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is too long"]
        return []


@dataclass
class DefaultTrainingRunRequestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultTrainingRunRequest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultTrainingRunRequestValidator:
    """Runs every rule of a default training run request."""

    rules: list[DefaultTrainingRunRequestRule]

    def validate(self, item: DefaultTrainingRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTrainingRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTrainingRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_training_run_request_validator() -> DefaultTrainingRunRequestValidator:
    return DefaultTrainingRunRequestValidator(
        rules=[DefaultTrainingRunRequestBudgetRangeRule(min=2.0, max=2407.2), DefaultTrainingRunRequestAllowedCategoryRule(allowed=["rolling", "fallback", "seasonal"]), DefaultTrainingRunRequestMinimumRangeRule(min=4.8, max=1373.9)],
    )


class DefaultTrainingRunRequestStore(Protocol):
    """Keeps default training run requests by code."""

    def find(self, code: str) -> DefaultTrainingRunRequest | None: ...

    def save(self, item: DefaultTrainingRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTrainingRunRequest]: ...


@dataclass
class MemoryDefaultTrainingRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTrainingRunRequest]
    order: list[str]

    def find(self, code: str) -> DefaultTrainingRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTrainingRunRequest) -> None:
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

    def list(self) -> list[DefaultTrainingRunRequest]:
        out: list[DefaultTrainingRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_training_run_request_store() -> DefaultTrainingRunRequestStore:
    return MemoryDefaultTrainingRunRequestStore(items={}, order=[])


@dataclass
class CachedDefaultTrainingRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTrainingRunRequestStore
    entries: dict[str, DefaultTrainingRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTrainingRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTrainingRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTrainingRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTrainingRunRequest]:
        return self.inner.list()


def new_cached_default_training_run_request_store(
    inner: MemoryDefaultTrainingRunRequestStore,
    ttl: int,
    clock: Clock,
) -> DefaultTrainingRunRequestStore:
    return CachedDefaultTrainingRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTrainingRunRequestQuery:
    """Selects default training run requests. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTrainingRunRequest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTrainingRunRequest]) -> list[DefaultTrainingRunRequest]:
        matched: list[DefaultTrainingRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_training_run_requests(
    store: DefaultTrainingRunRequestStore,
    query: DefaultTrainingRunRequestQuery,
) -> list[DefaultTrainingRunRequest]:
    return query.apply(store.list())


class DefaultTrainingRunRequestStep(Protocol):
    """One step of the default training run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTrainingRunRequest, value: float) -> float: ...


@dataclass
class MinimumDefaultTrainingRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultTrainingRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryDefaultTrainingRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: DefaultTrainingRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultTrainingRunRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultTrainingRunRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultTrainingRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTrainingRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTrainingRunRequestEngine:
    """Runs the default training run request steps in order and keeps a trace of each."""

    steps: list[DefaultTrainingRunRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultTrainingRunRequest) -> float:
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

    def evaluate_all(self, items: list[DefaultTrainingRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_training_run_request_engine() -> DefaultTrainingRunRequestEngine:
    return DefaultTrainingRunRequestEngine(
        steps=[MinimumDefaultTrainingRunRequestAdjuster(minimum=48.9), CategoryDefaultTrainingRunRequestAdjuster(factors={"online": 1.33}), CapDefaultTrainingRunRequestAdjuster(cap=31147.0), PercentDefaultTrainingRunRequestAdjuster(percent=20.8)],
        trace=[],
        floor=3.6,
        ceiling=31000.3,
    )


@dataclass
class DefaultTrainingRunRequestView:
    """How screens and exports show a default training run request."""

    code: str
    label: str
    job_id: str
    partition: str
    version_text: str
    category: str
    active_text: str
    currency: str
    updated_at: str
    minimum: str
    budget_text: str
    status_label: str


def to_default_training_run_request_view(item: DefaultTrainingRunRequest) -> DefaultTrainingRunRequestView:
    return DefaultTrainingRunRequestView(
        code=item.code,
        label=item.label,
        job_id=truncate(item.job_id, 120),
        partition=truncate(item.partition, 80),
        version_text=str(item.version),
        category=truncate(item.category, 64),
        active_text=f"{item.active}",
        currency=item.currency,
        updated_at=str(item.updated_at),
        minimum=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_training_run_request_views(
    items: list[DefaultTrainingRunRequest],
) -> list[DefaultTrainingRunRequestView]:
    views: list[DefaultTrainingRunRequestView] = []
    for item in items:
        views.append(to_default_training_run_request_view(item))
    return views


def sum_default_training_run_request_view(view: DefaultTrainingRunRequestView) -> float:
    parsed_version = int(view.version_text)
    parsed_updated_at = int(view.updated_at)
    parsed_minimum = float(view.minimum)
    return float(parsed_version) + float(parsed_updated_at) + parsed_minimum


@dataclass
class DefaultTrainingRunRequestReport:
    """Totals of default training run requests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_training_run_request_report(
    title: str,
    items: list[DefaultTrainingRunRequest],
    clock: Clock,
) -> DefaultTrainingRunRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultTrainingRunRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultTrainingRunRequestWorkflow:
    """Moves default training run requests through their life cycle and keeps a journal of what it did."""

    store: DefaultTrainingRunRequestStore
    validator: DefaultTrainingRunRequestValidator
    clock: Clock
    journal: list[str]
    engine: DefaultTrainingRunRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run request {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTrainingRunRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTrainingRunRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default training run request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_training_run_request_workflow(
    store: DefaultTrainingRunRequestStore,
    clock: Clock,
) -> DefaultTrainingRunRequestWorkflow:
    return DefaultTrainingRunRequestWorkflow(
        store=store,
        validator=default_default_training_run_request_validator(),
        clock=clock,
        journal=[],
        engine=default_default_training_run_request_engine(),
    )


def normalize_default_training_run_request_code(code: str) -> str:
    """Puts a default training run request code in its canonical DTRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DTRR-"):
        return clean
    return f"DTRR-{clean.replace(' ', '-')}"


def probe_default_training_run_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-training-run-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def default_training_run_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10046.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10046.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_training_run_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
