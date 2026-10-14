"""Strict glossary term proposals: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictGlossaryTermProposalStatus(StrEnum):
    """Where a strict glossary term proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictGlossaryTermProposal:
    """The record of a strict glossary term proposal and its current status."""

    code: str
    title: str
    cost: float
    drift: float
    active: bool
    bytes_scanned: int
    ceiling: float
    row_count: int
    status: StrictGlossaryTermProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGlossaryTermProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictGlossaryTermProposalStatus) -> bool:
        match self.status:
            case StrictGlossaryTermProposalStatus.PLANNED:
                match next_:
                    case StrictGlossaryTermProposalStatus.CANCELLED:
                        return True
                return False
            case StrictGlossaryTermProposalStatus.SCHEDULED:
                return next_ == StrictGlossaryTermProposalStatus.COMPLETED
            case StrictGlossaryTermProposalStatus.IN_PROGRESS:
                match next_:
                    case StrictGlossaryTermProposalStatus.CANCELLED:
                        return True
                return False
            case StrictGlossaryTermProposalStatus.COMPLETED:
                match next_:
                    case StrictGlossaryTermProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGlossaryTermProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict glossary term proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(self.drift - float(self.row_count), 2)

    def copy(self) -> StrictGlossaryTermProposal:
        return StrictGlossaryTermProposal(
            code=self.code,
            title=self.title,
            cost=self.cost,
            drift=self.drift,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_glossary_term_proposal(code: str, title: str) -> StrictGlossaryTermProposal:
    """Starts a strict glossary term proposal in status planned."""
    return StrictGlossaryTermProposal(
        code=code,
        title=title,
        cost=0.0,
        drift=0.0,
        active=False,
        bytes_scanned=0,
        ceiling=0.0,
        row_count=0,
        status=StrictGlossaryTermProposalStatus.PLANNED,
    )


class StrictGlossaryTermProposalRule(Protocol):
    """A rule a strict glossary term proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictGlossaryTermProposal) -> list[str]: ...


@dataclass
class StrictGlossaryTermProposalBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: StrictGlossaryTermProposal) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class StrictGlossaryTermProposalRequiredCodeRule:
    message: str

    def check(self, item: StrictGlossaryTermProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictGlossaryTermProposalCodeLengthRule:
    max_length: int

    def check(self, item: StrictGlossaryTermProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictGlossaryTermProposalCostRangeRule:
    min: float
    max: float

    def check(self, item: StrictGlossaryTermProposal) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictGlossaryTermProposalValidator:
    """Runs every rule of a strict glossary term proposal."""

    rules: list[StrictGlossaryTermProposalRule]

    def validate(self, item: StrictGlossaryTermProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictGlossaryTermProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGlossaryTermProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_glossary_term_proposal_validator() -> StrictGlossaryTermProposalValidator:
    return StrictGlossaryTermProposalValidator(
        rules=[StrictGlossaryTermProposalBytesScannedRangeRule(min=64, max=3600), StrictGlossaryTermProposalRequiredCodeRule(message="strict glossary term proposal needs this field"), StrictGlossaryTermProposalCodeLengthRule(max_length=120), StrictGlossaryTermProposalCostRangeRule(min=2.9, max=3705.8)],
    )


class StrictGlossaryTermProposalStore(Protocol):
    """Keeps strict glossary term proposals by code."""

    def find(self, code: str) -> StrictGlossaryTermProposal | None: ...

    def save(self, item: StrictGlossaryTermProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictGlossaryTermProposal]: ...


@dataclass
class MemoryStrictGlossaryTermProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictGlossaryTermProposal]
    order: list[str]

    def find(self, code: str) -> StrictGlossaryTermProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictGlossaryTermProposal) -> None:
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

    def list(self) -> list[StrictGlossaryTermProposal]:
        out: list[StrictGlossaryTermProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_glossary_term_proposal_store() -> StrictGlossaryTermProposalStore:
    return MemoryStrictGlossaryTermProposalStore(items={}, order=[])


@dataclass
class CachedStrictGlossaryTermProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictGlossaryTermProposalStore
    entries: dict[str, StrictGlossaryTermProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictGlossaryTermProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictGlossaryTermProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictGlossaryTermProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictGlossaryTermProposal]:
        return self.inner.list()


def new_cached_strict_glossary_term_proposal_store(
    inner: MemoryStrictGlossaryTermProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictGlossaryTermProposalStore:
    return CachedStrictGlossaryTermProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictGlossaryTermProposalQuery:
    """Selects strict glossary term proposals. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictGlossaryTermProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictGlossaryTermProposal]) -> list[StrictGlossaryTermProposal]:
        matched: list[StrictGlossaryTermProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_glossary_term_proposals(
    store: StrictGlossaryTermProposalStore,
    query: StrictGlossaryTermProposalQuery,
) -> list[StrictGlossaryTermProposal]:
    return query.apply(store.list())


class StrictGlossaryTermProposalFactor(Protocol):
    """One step of the strict glossary term proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGlossaryTermProposal, value: float) -> float: ...


@dataclass
class StrictGlossaryTermProposalDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: StrictGlossaryTermProposal, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentStrictGlossaryTermProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictGlossaryTermProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictGlossaryTermProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictGlossaryTermProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictGlossaryTermProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictGlossaryTermProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictGlossaryTermProposalEngine:
    """Runs the strict glossary term proposal steps in order and keeps a trace of each."""

    steps: list[StrictGlossaryTermProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictGlossaryTermProposal) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[StrictGlossaryTermProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_glossary_term_proposal_engine(flags: Registry) -> StrictGlossaryTermProposalEngine:
    return StrictGlossaryTermProposalEngine(
        steps=[StrictGlossaryTermProposalDriftOffsetAdjuster(weight=0.55), PercentStrictGlossaryTermProposalAdjuster(percent=6.7), TieredStrictGlossaryTermProposalAdjuster(bounds=[1195.0, 5086.0, 9960.0], rates=[0.86, 1.13, 1.12]), FlaggedStrictGlossaryTermProposalAdjuster(flags=flags, flag="strict-glossary-term-proposal-manual", percent=2.4)],
        trace=[],
        floor=0.8,
        ceiling=45890.3,
    )


@dataclass
class StrictGlossaryTermProposalView:
    """How screens and exports show a strict glossary term proposal."""

    code: str
    title: str
    cost_text: str
    drift: str
    active: str
    bytes_scanned_text: str
    ceiling: str
    row_count: str
    status_label: str


def to_strict_glossary_term_proposal_view(item: StrictGlossaryTermProposal) -> StrictGlossaryTermProposalView:
    return StrictGlossaryTermProposalView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 80),
        cost_text=format(item.cost, ".2f"),
        drift=format(item.drift, ".2f"),
        active=f"{item.active}",
        bytes_scanned_text=str(item.bytes_scanned),
        ceiling=format(item.ceiling, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_strict_glossary_term_proposal_views(
    items: list[StrictGlossaryTermProposal],
) -> list[StrictGlossaryTermProposalView]:
    views: list[StrictGlossaryTermProposalView] = []
    for item in items:
        views.append(to_strict_glossary_term_proposal_view(item))
    return views


def sum_strict_glossary_term_proposal_view(view: StrictGlossaryTermProposalView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_cost + parsed_drift + float(parsed_bytes_scanned)


@dataclass
class StrictGlossaryTermProposalReport:
    """Totals of strict glossary term proposals by title."""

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


def build_strict_glossary_term_proposal_report(
    title: str,
    items: list[StrictGlossaryTermProposal],
    clock: Clock,
) -> StrictGlossaryTermProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return StrictGlossaryTermProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_glossary_term_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def strict_glossary_term_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
