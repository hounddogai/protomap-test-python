"""Batched cell run reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedCellRunReviewStatus(StrEnum):
    """Where a batched cell run review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedCellRunReview:
    """A batched cell run review as the cell run team keeps it."""

    code: str
    name: str
    external_ref: str
    cost: float
    revision: int
    margin: float
    status: BatchedCellRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCellRunReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedCellRunReviewStatus) -> bool:
        match self.status:
            case BatchedCellRunReviewStatus.OPEN:
                return next_ == BatchedCellRunReviewStatus.RESOLVED or next_ == BatchedCellRunReviewStatus.REOPENED
            case BatchedCellRunReviewStatus.IN_REVIEW:
                return next_ == BatchedCellRunReviewStatus.ARCHIVED
            case BatchedCellRunReviewStatus.RESOLVED:
                return next_ == BatchedCellRunReviewStatus.ARCHIVED
            case BatchedCellRunReviewStatus.REOPENED:
                match next_:
                    case BatchedCellRunReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedCellRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cell run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(self.cost + self.margin, 2)

    def copy(self) -> BatchedCellRunReview:
        return BatchedCellRunReview(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            cost=self.cost,
            revision=self.revision,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_cell_run_review(code: str, name: str) -> BatchedCellRunReview:
    """Starts a batched cell run review in status open."""
    return BatchedCellRunReview(
        code=code,
        name=name,
        external_ref="",
        cost=0.0,
        revision=0,
        margin=0.0,
        status=BatchedCellRunReviewStatus.OPEN,
    )


class BatchedCellRunReviewRule(Protocol):
    """A rule a batched cell run review must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCellRunReview) -> list[str]: ...


@dataclass
class BatchedCellRunReviewCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCellRunReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCellRunReviewNameLengthRule:
    max_length: int

    def check(self, item: BatchedCellRunReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCellRunReviewRequiredExternalRefRule:
    message: str

    def check(self, item: BatchedCellRunReview) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunReviewValidator:
    """Runs every rule of a batched cell run review."""

    rules: list[BatchedCellRunReviewRule]

    def validate(self, item: BatchedCellRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCellRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCellRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cell_run_review_validator() -> BatchedCellRunReviewValidator:
    return BatchedCellRunReviewValidator(
        rules=[BatchedCellRunReviewCodePrefixRule(prefix="X"), BatchedCellRunReviewNameLengthRule(max_length=80), BatchedCellRunReviewRequiredExternalRefRule(message="batched cell run review needs this field")],
    )


class BatchedCellRunReviewStore(Protocol):
    """Keeps batched cell run reviews by code."""

    def find(self, code: str) -> BatchedCellRunReview | None: ...

    def save(self, item: BatchedCellRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCellRunReview]: ...


@dataclass
class MemoryBatchedCellRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCellRunReview]
    order: list[str]

    def find(self, code: str) -> BatchedCellRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCellRunReview) -> None:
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

    def list(self) -> list[BatchedCellRunReview]:
        out: list[BatchedCellRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cell_run_review_store() -> BatchedCellRunReviewStore:
    return MemoryBatchedCellRunReviewStore(items={}, order=[])


@dataclass
class CachedBatchedCellRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCellRunReviewStore
    entries: dict[str, BatchedCellRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCellRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCellRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCellRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCellRunReview]:
        return self.inner.list()


def new_cached_batched_cell_run_review_store(
    inner: MemoryBatchedCellRunReviewStore,
    ttl: int,
    clock: Clock,
) -> BatchedCellRunReviewStore:
    return CachedBatchedCellRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCellRunReviewQuery:
    """Selects batched cell run reviews. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCellRunReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCellRunReview]) -> list[BatchedCellRunReview]:
        matched: list[BatchedCellRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cell_run_reviews(
    store: BatchedCellRunReviewStore,
    query: BatchedCellRunReviewQuery,
) -> list[BatchedCellRunReview]:
    return query.apply(store.list())


class BatchedCellRunReviewStep(Protocol):
    """One step of the batched cell run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCellRunReview, value: float) -> float: ...


@dataclass
class FlaggedBatchedCellRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCellRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedCellRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedCellRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedCellRunReviewCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: BatchedCellRunReview, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class BatchedCellRunReviewEngine:
    """Runs the batched cell run review steps in order and keeps a trace of each."""

    steps: list[BatchedCellRunReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedCellRunReview) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCellRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_cell_run_review_engine(flags: Registry) -> BatchedCellRunReviewEngine:
    return BatchedCellRunReviewEngine(
        steps=[FlaggedBatchedCellRunReviewAdjuster(flags=flags, flag="batched-cell-run-review-pending", percent=1.8), NameBatchedCellRunReviewAdjuster(factors={"west": 0.96, "online": 1.23, "north": 0.89}), BatchedCellRunReviewCostOffsetAdjuster(weight=1.5)],
        trace=[],
        floor=1.7,
        ceiling=33087.9,
    )


@dataclass
class BatchedCellRunReviewView:
    """How screens and exports show a batched cell run review."""

    code_text: str
    name: str
    external_ref_text: str
    cost_text: str
    revision_text: str
    margin: str
    status_label: str


def to_batched_cell_run_review_view(item: BatchedCellRunReview) -> BatchedCellRunReviewView:
    return BatchedCellRunReviewView(
        code_text=truncate(item.code, 64),
        name=item.name,
        external_ref_text=truncate(item.external_ref, 64),
        cost_text=format(item.cost, ".2f"),
        revision_text=str(item.revision),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cell_run_review_views(items: list[BatchedCellRunReview]) -> list[BatchedCellRunReviewView]:
    views: list[BatchedCellRunReviewView] = []
    for item in items:
        views.append(to_batched_cell_run_review_view(item))
    return views


def sum_batched_cell_run_review_view(view: BatchedCellRunReviewView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_revision = int(view.revision_text)
    parsed_margin = float(view.margin)
    return parsed_cost + float(parsed_revision) + parsed_margin


@dataclass
class BatchedCellRunReviewReport:
    """Totals of batched cell run reviews by name."""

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


def build_batched_cell_run_review_report(
    title: str,
    items: list[BatchedCellRunReview],
    clock: Clock,
) -> BatchedCellRunReviewReport:
    groups: dict[str, list[BatchedCellRunReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCellRunReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return BatchedCellRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedCellRunReviewService:
    """Moves batched cell run reviews through their life cycle and keeps a journal of what it did."""

    store: BatchedCellRunReviewStore
    validator: BatchedCellRunReviewValidator
    clock: Clock
    journal: list[str]
    engine: BatchedCellRunReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCellRunReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCellRunReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_cell_run_review_service(
    store: BatchedCellRunReviewStore,
    clock: Clock,
    flags: Registry,
) -> BatchedCellRunReviewService:
    return BatchedCellRunReviewService(
        store=store,
        validator=default_batched_cell_run_review_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_cell_run_review_engine(flags),
    )


def probe_batched_cell_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-cell-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_cell_run_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_cell_run_review_code(code: str) -> str:
    """Puts a batched cell run review code in its canonical BCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCRR-"):
        return clean
    return f"BCRR-{clean.replace(' ', '-')}"


def batched_cell_run_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
