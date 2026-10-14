"""Lenient notebook milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientNotebookMilestoneStatus(StrEnum):
    """Where a lenient notebook milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientNotebookMilestone:
    """The record of a lenient notebook milestone and its current status."""

    code: str
    title: str
    source: str
    description: str
    notes: str
    row_count: int
    job_id: str
    column: str
    score: float
    owner_team: str
    status: LenientNotebookMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientNotebookMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientNotebookMilestoneStatus) -> bool:
        match self.status:
            case LenientNotebookMilestoneStatus.OPEN:
                return next_ == LenientNotebookMilestoneStatus.RESOLVED or next_ == LenientNotebookMilestoneStatus.ARCHIVED
            case LenientNotebookMilestoneStatus.IN_REVIEW:
                match next_:
                    case LenientNotebookMilestoneStatus.RESOLVED | LenientNotebookMilestoneStatus.REOPENED:
                        return True
                return False
            case LenientNotebookMilestoneStatus.RESOLVED:
                match next_:
                    case LenientNotebookMilestoneStatus.ARCHIVED:
                        return True
                return False
            case LenientNotebookMilestoneStatus.REOPENED:
                match next_:
                    case LenientNotebookMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientNotebookMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient notebook milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient notebook milestone'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.row_count) - self.score, 2)

    def copy(self) -> LenientNotebookMilestone:
        return LenientNotebookMilestone(
            code=self.code,
            title=self.title,
            source=self.source,
            description=self.description,
            notes=self.notes,
            row_count=self.row_count,
            job_id=self.job_id,
            column=self.column,
            score=self.score,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_notebook_milestone(code: str, title: str) -> LenientNotebookMilestone:
    """Starts a lenient notebook milestone in status open."""
    return LenientNotebookMilestone(
        code=code,
        title=title,
        source="",
        description="",
        notes="",
        row_count=0,
        job_id="",
        column="",
        score=0.0,
        owner_team="",
        status=LenientNotebookMilestoneStatus.OPEN,
    )


class LenientNotebookMilestoneRule(Protocol):
    """A rule a lenient notebook milestone must pass. Check returns its problems, or none."""

    def check(self, item: LenientNotebookMilestone) -> list[str]: ...


@dataclass
class LenientNotebookMilestoneRequiredSourceRule:
    message: str

    def check(self, item: LenientNotebookMilestone) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookMilestoneDescriptionLengthRule:
    max_length: int

    def check(self, item: LenientNotebookMilestone) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientNotebookMilestoneRequiredCodeRule:
    message: str

    def check(self, item: LenientNotebookMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookMilestoneAllowedSourceRule:
    allowed: list[str]

    def check(self, item: LenientNotebookMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class LenientNotebookMilestoneRequiredTitleRule:
    message: str

    def check(self, item: LenientNotebookMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: LenientNotebookMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientNotebookMilestoneValidator:
    """Runs every rule of a lenient notebook milestone."""

    rules: list[LenientNotebookMilestoneRule]

    def validate(self, item: LenientNotebookMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientNotebookMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientNotebookMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_notebook_milestone_validator() -> LenientNotebookMilestoneValidator:
    return LenientNotebookMilestoneValidator(
        rules=[LenientNotebookMilestoneRequiredSourceRule(message="lenient notebook milestone needs a value"), LenientNotebookMilestoneDescriptionLengthRule(max_length=3600), LenientNotebookMilestoneRequiredCodeRule(message="lenient notebook milestone needs this field"), LenientNotebookMilestoneAllowedSourceRule(allowed=["strict"]), LenientNotebookMilestoneRequiredTitleRule(message="lenient notebook milestone needs a value"), LenientNotebookMilestoneCodeLengthRule(max_length=86400)],
    )


class LenientNotebookMilestoneStore(Protocol):
    """Keeps lenient notebook milestones by code."""

    def find(self, code: str) -> LenientNotebookMilestone | None: ...

    def save(self, item: LenientNotebookMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientNotebookMilestone]: ...


@dataclass
class MemoryLenientNotebookMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientNotebookMilestone]
    order: list[str]

    def find(self, code: str) -> LenientNotebookMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientNotebookMilestone) -> None:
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

    def list(self) -> list[LenientNotebookMilestone]:
        out: list[LenientNotebookMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_notebook_milestone_store() -> LenientNotebookMilestoneStore:
    return MemoryLenientNotebookMilestoneStore(items={}, order=[])


@dataclass
class CachedLenientNotebookMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientNotebookMilestoneStore
    entries: dict[str, LenientNotebookMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientNotebookMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientNotebookMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientNotebookMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientNotebookMilestone]:
        return self.inner.list()


def new_cached_lenient_notebook_milestone_store(
    inner: MemoryLenientNotebookMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LenientNotebookMilestoneStore:
    return CachedLenientNotebookMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientNotebookMilestoneQuery:
    """Selects lenient notebook milestones. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientNotebookMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientNotebookMilestone]) -> list[LenientNotebookMilestone]:
        matched: list[LenientNotebookMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_notebook_milestones(
    store: LenientNotebookMilestoneStore,
    query: LenientNotebookMilestoneQuery,
) -> list[LenientNotebookMilestone]:
    return query.apply(store.list())


class LenientNotebookMilestoneModifier(Protocol):
    """One step of the lenient notebook milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientNotebookMilestone, value: float) -> float: ...


@dataclass
class SourceLenientNotebookMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LenientNotebookMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientNotebookMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientNotebookMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientNotebookMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientNotebookMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLenientNotebookMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientNotebookMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientNotebookMilestoneEngine:
    """Runs the lenient notebook milestone steps in order and keeps a trace of each."""

    steps: list[LenientNotebookMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientNotebookMilestone) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientNotebookMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_notebook_milestone_engine(flags: Registry) -> LenientNotebookMilestoneEngine:
    return LenientNotebookMilestoneEngine(
        steps=[SourceLenientNotebookMilestoneAdjuster(factors={"retail": 1.35}), FlaggedLenientNotebookMilestoneAdjuster(flags=flags, flag="lenient-notebook-milestone-pending", percent=5.0), CapLenientNotebookMilestoneAdjuster(cap=20204.0), MinimumLenientNotebookMilestoneAdjuster(minimum=49.3)],
        trace=[],
        floor=2.9,
        ceiling=95867.8,
    )


@dataclass
class LenientNotebookMilestoneReport:
    """Totals of lenient notebook milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_lenient_notebook_milestone_report(
    title: str,
    items: list[LenientNotebookMilestone],
    clock: Clock,
) -> LenientNotebookMilestoneReport:
    groups: dict[str, list[LenientNotebookMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientNotebookMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return LenientNotebookMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientNotebookMilestoneService:
    """Moves lenient notebook milestones through their life cycle and keeps a journal of what it did."""

    store: LenientNotebookMilestoneStore
    validator: LenientNotebookMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: LenientNotebookMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientNotebookMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientNotebookMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_lenient_notebook_milestone_service(
    store: LenientNotebookMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> LenientNotebookMilestoneService:
    return LenientNotebookMilestoneService(
        store=store,
        validator=default_lenient_notebook_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_notebook_milestone_engine(flags),
    )


def lenient_notebook_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_lenient_notebook_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-notebook-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_notebook_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
