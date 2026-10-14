"""Lenient dead letter proposals: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientDeadLetterProposalStatus(StrEnum):
    """Where a lenient dead letter proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientDeadLetterProposal:
    """The record of a lenient dead letter proposal and its current status."""

    code: str
    title: str
    null_ratio: float
    window_days: int
    minimum: float
    owner_id: str
    schema_version: int
    row_count: int
    batch_size: int
    status: LenientDeadLetterProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeadLetterProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientDeadLetterProposalStatus) -> bool:
        match self.status:
            case LenientDeadLetterProposalStatus.PROPOSED:
                return next_ == LenientDeadLetterProposalStatus.REJECTED or next_ == LenientDeadLetterProposalStatus.WITHDRAWN
            case LenientDeadLetterProposalStatus.APPROVED:
                match next_:
                    case LenientDeadLetterProposalStatus.REJECTED:
                        return True
                return False
            case LenientDeadLetterProposalStatus.REJECTED:
                return next_ == LenientDeadLetterProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientDeadLetterProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dead letter proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.row_count) - self.minimum, 2)

    def copy(self) -> LenientDeadLetterProposal:
        return LenientDeadLetterProposal(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            minimum=self.minimum,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            row_count=self.row_count,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_dead_letter_proposal(code: str, title: str) -> LenientDeadLetterProposal:
    """Starts a lenient dead letter proposal in status proposed."""
    return LenientDeadLetterProposal(
        code=code,
        title=title,
        null_ratio=0.0,
        window_days=0,
        minimum=0.0,
        owner_id="",
        schema_version=0,
        row_count=0,
        batch_size=0,
        status=LenientDeadLetterProposalStatus.PROPOSED,
    )


class LenientDeadLetterProposalRule(Protocol):
    """A rule a lenient dead letter proposal must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeadLetterProposal) -> list[str]: ...


@dataclass
class LenientDeadLetterProposalWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeadLetterProposal) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class LenientDeadLetterProposalRequiredOwnerIdRule:
    message: str

    def check(self, item: LenientDeadLetterProposal) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterProposalSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeadLetterProposal) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeadLetterProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientDeadLetterProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class LenientDeadLetterProposalMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientDeadLetterProposal) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientDeadLetterProposalTitleLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterProposalValidator:
    """Runs every rule of a lenient dead letter proposal."""

    rules: list[LenientDeadLetterProposalRule]

    def validate(self, item: LenientDeadLetterProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDeadLetterProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeadLetterProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dead_letter_proposal_validator() -> LenientDeadLetterProposalValidator:
    return LenientDeadLetterProposalValidator(
        rules=[LenientDeadLetterProposalWindowDaysRangeRule(min=64, max=255), LenientDeadLetterProposalRequiredOwnerIdRule(message="lenient dead letter proposal needs an entry"), LenientDeadLetterProposalSchemaVersionRangeRule(min=32, max=86400), LenientDeadLetterProposalAllowedTitleRule(allowed=["batched", "weighted"]), LenientDeadLetterProposalMinimumRangeRule(min=3.0, max=4632.4), LenientDeadLetterProposalTitleLengthRule(max_length=32)],
    )


class LenientDeadLetterProposalStore(Protocol):
    """Keeps lenient dead letter proposals by code."""

    def find(self, code: str) -> LenientDeadLetterProposal | None: ...

    def save(self, item: LenientDeadLetterProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeadLetterProposal]: ...


@dataclass
class MemoryLenientDeadLetterProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeadLetterProposal]
    order: list[str]

    def find(self, code: str) -> LenientDeadLetterProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeadLetterProposal) -> None:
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

    def list(self) -> list[LenientDeadLetterProposal]:
        out: list[LenientDeadLetterProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dead_letter_proposal_store() -> LenientDeadLetterProposalStore:
    return MemoryLenientDeadLetterProposalStore(items={}, order=[])


@dataclass
class CachedLenientDeadLetterProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeadLetterProposalStore
    entries: dict[str, LenientDeadLetterProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeadLetterProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeadLetterProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeadLetterProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeadLetterProposal]:
        return self.inner.list()


def new_cached_lenient_dead_letter_proposal_store(
    inner: MemoryLenientDeadLetterProposalStore,
    ttl: int,
    clock: Clock,
) -> LenientDeadLetterProposalStore:
    return CachedLenientDeadLetterProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeadLetterProposalQuery:
    """Selects lenient dead letter proposals. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeadLetterProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeadLetterProposal]) -> list[LenientDeadLetterProposal]:
        matched: list[LenientDeadLetterProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dead_letter_proposals(
    store: LenientDeadLetterProposalStore,
    query: LenientDeadLetterProposalQuery,
) -> list[LenientDeadLetterProposal]:
    return query.apply(store.list())


class LenientDeadLetterProposalModifier(Protocol):
    """One step of the lenient dead letter proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float: ...


@dataclass
class PercentLenientDeadLetterProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientDeadLetterProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientDeadLetterProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleLenientDeadLetterProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientDeadLetterProposalMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingLenientDeadLetterProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientDeadLetterProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientDeadLetterProposalEngine:
    """Runs the lenient dead letter proposal steps in order and keeps a trace of each."""

    steps: list[LenientDeadLetterProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientDeadLetterProposal) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDeadLetterProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_dead_letter_proposal_engine() -> LenientDeadLetterProposalEngine:
    return LenientDeadLetterProposalEngine(
        steps=[PercentLenientDeadLetterProposalAdjuster(percent=22.7), TieredLenientDeadLetterProposalAdjuster(bounds=[343.0, 1491.0, 4038.0], rates=[1.16, 0.98, 0.87]), MinimumLenientDeadLetterProposalAdjuster(minimum=10.2), TitleLenientDeadLetterProposalAdjuster(factors={"north": 1.32}), LenientDeadLetterProposalMinimumOffsetAdjuster(weight=1.28), RoundingLenientDeadLetterProposalAdjuster(step=0.25)],
        trace=[],
        floor=0.2,
        ceiling=37644.0,
    )


@dataclass
class LenientDeadLetterProposalView:
    """How screens and exports show a lenient dead letter proposal."""

    code: str
    title_text: str
    null_ratio: str
    window_days: str
    minimum: str
    owner_id: str
    schema_version_text: str
    row_count: str
    batch_size_text: str
    status_label: str


def to_lenient_dead_letter_proposal_view(item: LenientDeadLetterProposal) -> LenientDeadLetterProposalView:
    return LenientDeadLetterProposalView(
        code=item.code,
        title_text=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        window_days=str(item.window_days),
        minimum=format(item.minimum, ".2f"),
        owner_id=truncate(item.owner_id, 40),
        schema_version_text=str(item.schema_version),
        row_count=str(item.row_count),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_dead_letter_proposal_views(
    items: list[LenientDeadLetterProposal],
) -> list[LenientDeadLetterProposalView]:
    views: list[LenientDeadLetterProposalView] = []
    for item in items:
        views.append(to_lenient_dead_letter_proposal_view(item))
    return views


def sum_lenient_dead_letter_proposal_view(view: LenientDeadLetterProposalView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_window_days = int(view.window_days)
    parsed_minimum = float(view.minimum)
    return parsed_null_ratio + float(parsed_window_days) + parsed_minimum


@dataclass
class LenientDeadLetterProposalReport:
    """Totals of lenient dead letter proposals by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_dead_letter_proposal_report(
    title: str,
    items: list[LenientDeadLetterProposal],
    clock: Clock,
) -> LenientDeadLetterProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientDeadLetterProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_dead_letter_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_dead_letter_proposal_code(code: str) -> str:
    """Puts a lenient dead letter proposal code in its canonical LDLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDLP-"):
        return clean
    return f"LDLP-{clean.replace(' ', '-')}"


def lenient_dead_letter_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13969.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13969.0:
            break
        spent += amount
        accepted += 1
    return accepted
