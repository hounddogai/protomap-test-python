"""Pending glossary term estimates: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.policy_entry.default_tag_policy_snapshot import (
    DefaultTagPolicySnapshot,
    default_tag_policy_snapshot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingGlossaryTermEstimateStatus(StrEnum):
    """Where a pending glossary term estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingGlossaryTermEstimate:
    """A pending glossary term estimate. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    revision: int
    reviewer: str
    status: PendingGlossaryTermEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGlossaryTermEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingGlossaryTermEstimateStatus) -> bool:
        match self.status:
            case PendingGlossaryTermEstimateStatus.PROPOSED:
                return next_ == PendingGlossaryTermEstimateStatus.APPROVED or next_ == PendingGlossaryTermEstimateStatus.REJECTED
            case PendingGlossaryTermEstimateStatus.APPROVED:
                match next_:
                    case PendingGlossaryTermEstimateStatus.REJECTED | PendingGlossaryTermEstimateStatus.WITHDRAWN:
                        return True
                return False
            case PendingGlossaryTermEstimateStatus.REJECTED:
                match next_:
                    case PendingGlossaryTermEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGlossaryTermEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending glossary term estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'pending glossary term estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> PendingGlossaryTermEstimate:
        return PendingGlossaryTermEstimate(
            code=self.code,
            title=self.title,
            category=self.category,
            revision=self.revision,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_glossary_term_estimate(code: str, title: str) -> PendingGlossaryTermEstimate:
    """Starts a pending glossary term estimate in status proposed."""
    return PendingGlossaryTermEstimate(
        code=code,
        title=title,
        category="",
        revision=0,
        reviewer="",
        status=PendingGlossaryTermEstimateStatus.PROPOSED,
    )


class PendingGlossaryTermEstimateRule(Protocol):
    """A rule a pending glossary term estimate must pass. Check returns its problems, or none."""

    def check(self, item: PendingGlossaryTermEstimate) -> list[str]: ...


@dataclass
class PendingGlossaryTermEstimateRequiredReviewerRule:
    message: str

    def check(self, item: PendingGlossaryTermEstimate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGlossaryTermEstimateRequiredCodeRule:
    message: str

    def check(self, item: PendingGlossaryTermEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGlossaryTermEstimateRequiredTitleRule:
    message: str

    def check(self, item: PendingGlossaryTermEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGlossaryTermEstimateReviewerLengthRule:
    max_length: int

    def check(self, item: PendingGlossaryTermEstimate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGlossaryTermEstimateValidator:
    """Runs every rule of a pending glossary term estimate."""

    rules: list[PendingGlossaryTermEstimateRule]

    def validate(self, item: PendingGlossaryTermEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingGlossaryTermEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingGlossaryTermEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_glossary_term_estimate_validator() -> PendingGlossaryTermEstimateValidator:
    return PendingGlossaryTermEstimateValidator(
        rules=[PendingGlossaryTermEstimateRequiredReviewerRule(message="pending glossary term estimate needs an entry"), PendingGlossaryTermEstimateRequiredCodeRule(message="pending glossary term estimate needs this field"), PendingGlossaryTermEstimateRequiredTitleRule(message="pending glossary term estimate needs a value"), PendingGlossaryTermEstimateReviewerLengthRule(max_length=3600)],
    )


class PendingGlossaryTermEstimateStore(Protocol):
    """Keeps pending glossary term estimates by code."""

    def find(self, code: str) -> PendingGlossaryTermEstimate | None: ...

    def save(self, item: PendingGlossaryTermEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGlossaryTermEstimate]: ...


@dataclass
class MemoryPendingGlossaryTermEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGlossaryTermEstimate]
    order: list[str]

    def find(self, code: str) -> PendingGlossaryTermEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGlossaryTermEstimate) -> None:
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

    def list(self) -> list[PendingGlossaryTermEstimate]:
        out: list[PendingGlossaryTermEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_glossary_term_estimate_store() -> PendingGlossaryTermEstimateStore:
    return MemoryPendingGlossaryTermEstimateStore(items={}, order=[])


@dataclass
class CachedPendingGlossaryTermEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGlossaryTermEstimateStore
    entries: dict[str, PendingGlossaryTermEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGlossaryTermEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGlossaryTermEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGlossaryTermEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGlossaryTermEstimate]:
        return self.inner.list()


def new_cached_pending_glossary_term_estimate_store(
    inner: MemoryPendingGlossaryTermEstimateStore,
    ttl: int,
    clock: Clock,
) -> PendingGlossaryTermEstimateStore:
    return CachedPendingGlossaryTermEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGlossaryTermEstimateQuery:
    """Selects pending glossary term estimates. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGlossaryTermEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGlossaryTermEstimate]) -> list[PendingGlossaryTermEstimate]:
        matched: list[PendingGlossaryTermEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_glossary_term_estimates(
    store: PendingGlossaryTermEstimateStore,
    query: PendingGlossaryTermEstimateQuery,
) -> list[PendingGlossaryTermEstimate]:
    return query.apply(store.list())


class PendingGlossaryTermEstimateStep(Protocol):
    """One step of the pending glossary term estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingGlossaryTermEstimate, value: float) -> float: ...


@dataclass
class CapPendingGlossaryTermEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingGlossaryTermEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingGlossaryTermEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingGlossaryTermEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingGlossaryTermEstimateRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PendingGlossaryTermEstimate, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CategoryPendingGlossaryTermEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PendingGlossaryTermEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingGlossaryTermEstimateEngine:
    """Runs the pending glossary term estimate steps in order and keeps a trace of each."""

    steps: list[PendingGlossaryTermEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingGlossaryTermEstimate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingGlossaryTermEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_glossary_term_estimate_engine() -> PendingGlossaryTermEstimateEngine:
    return PendingGlossaryTermEstimateEngine(
        steps=[CapPendingGlossaryTermEstimateAdjuster(cap=7784.0), RoundingPendingGlossaryTermEstimateAdjuster(step=0.25), PendingGlossaryTermEstimateRevisionOffsetAdjuster(weight=1.83), CategoryPendingGlossaryTermEstimateAdjuster(factors={"central": 0.96, "north": 1.03, "online": 1.09})],
        trace=[],
        floor=2.1,
        ceiling=45809.1,
    )


@dataclass
class PendingGlossaryTermEstimateView:
    """How screens and exports show a pending glossary term estimate."""

    code_text: str
    title: str
    category_text: str
    revision: str
    reviewer_text: str
    status_label: str


def to_pending_glossary_term_estimate_view(item: PendingGlossaryTermEstimate) -> PendingGlossaryTermEstimateView:
    return PendingGlossaryTermEstimateView(
        code_text=item.code,
        title=truncate(item.title, 80),
        category_text=truncate(item.category, 80),
        revision=str(item.revision),
        reviewer_text=truncate(item.reviewer, 80),
        status_label=f"{item.status}".upper(),
    )


def to_pending_glossary_term_estimate_views(
    items: list[PendingGlossaryTermEstimate],
) -> list[PendingGlossaryTermEstimateView]:
    views: list[PendingGlossaryTermEstimateView] = []
    for item in items:
        views.append(to_pending_glossary_term_estimate_view(item))
    return views


def sum_pending_glossary_term_estimate_view(view: PendingGlossaryTermEstimateView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class PendingGlossaryTermEstimateReport:
    """Totals of pending glossary term estimates by category."""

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


def build_pending_glossary_term_estimate_report(
    title: str,
    items: list[PendingGlossaryTermEstimate],
    clock: Clock,
) -> PendingGlossaryTermEstimateReport:
    groups: dict[str, list[PendingGlossaryTermEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingGlossaryTermEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingGlossaryTermEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingGlossaryTermEstimateWorkflow:
    """Moves pending glossary term estimates through their life cycle and keeps a journal of what it did."""

    store: PendingGlossaryTermEstimateStore
    validator: PendingGlossaryTermEstimateValidator
    clock: Clock
    journal: list[str]
    engine: PendingGlossaryTermEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingGlossaryTermEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingGlossaryTermEstimateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term estimate {code} not found")
        result = self.engine.price(item)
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


def new_pending_glossary_term_estimate_workflow(
    store: PendingGlossaryTermEstimateStore,
    clock: Clock,
) -> PendingGlossaryTermEstimateWorkflow:
    return PendingGlossaryTermEstimateWorkflow(
        store=store,
        validator=default_pending_glossary_term_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_glossary_term_estimate_engine(),
    )


def pending_glossary_term_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_pending_glossary_term_estimate_code(code: str) -> str:
    """Puts a pending glossary term estimate code in its canonical PGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PGTE-"):
        return clean
    return f"PGTE-{clean.replace(' ', '-')}"


def pending_glossary_term_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50968.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50968.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_tag_policy_snapshots_for_estimate(items: list[DefaultTagPolicySnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_pending_glossary_term_estimates_from_snapshot(
    items: list[DefaultTagPolicySnapshot],
) -> list[PendingGlossaryTermEstimate]:
    out: list[PendingGlossaryTermEstimate] = []
    for item in items:
        derived = new_pending_glossary_term_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_pending_glossary_term_estimate(item: PendingGlossaryTermEstimate) -> str:
    return default_tag_policy_snapshot_bucket(item.measured_value())
