"""Fallback glossary term proposals: the record, its validation rules, stores, calculation, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackGlossaryTermProposalStatus(StrEnum):
    """Where a fallback glossary term proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackGlossaryTermProposal:
    """A fallback glossary term proposal. Its code is unique within a tenant."""

    code: str
    name: str
    watermark: int
    visible: bool
    ceiling: float
    notes: str
    retries: int
    locale: str
    source: str
    status: FallbackGlossaryTermProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGlossaryTermProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackGlossaryTermProposalStatus) -> bool:
        match self.status:
            case FallbackGlossaryTermProposalStatus.PLANNED:
                match next_:
                    case FallbackGlossaryTermProposalStatus.IN_PROGRESS | FallbackGlossaryTermProposalStatus.CANCELLED:
                        return True
                return False
            case FallbackGlossaryTermProposalStatus.SCHEDULED:
                return next_ == FallbackGlossaryTermProposalStatus.IN_PROGRESS
            case FallbackGlossaryTermProposalStatus.IN_PROGRESS:
                return next_ == FallbackGlossaryTermProposalStatus.COMPLETED or next_ == FallbackGlossaryTermProposalStatus.CANCELLED
            case FallbackGlossaryTermProposalStatus.COMPLETED:
                match next_:
                    case FallbackGlossaryTermProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackGlossaryTermProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback glossary term proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(float(self.watermark) + float(self.retries), 2)

    def copy(self) -> FallbackGlossaryTermProposal:
        return FallbackGlossaryTermProposal(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            visible=self.visible,
            ceiling=self.ceiling,
            notes=self.notes,
            retries=self.retries,
            locale=self.locale,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_glossary_term_proposal(code: str, name: str) -> FallbackGlossaryTermProposal:
    """Starts a fallback glossary term proposal in status planned."""
    return FallbackGlossaryTermProposal(
        code=code,
        name=name,
        watermark=0,
        visible=False,
        ceiling=0.0,
        notes="",
        retries=0,
        locale="",
        source="",
        status=FallbackGlossaryTermProposalStatus.PLANNED,
    )


class FallbackGlossaryTermProposalRule(Protocol):
    """A rule a fallback glossary term proposal must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGlossaryTermProposal) -> list[str]: ...


@dataclass
class FallbackGlossaryTermProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGlossaryTermProposal) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackGlossaryTermProposalCodePrefixRule:
    prefix: str

    def check(self, item: FallbackGlossaryTermProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackGlossaryTermProposalAllowedNameRule:
    allowed: list[str]

    def check(self, item: FallbackGlossaryTermProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class FallbackGlossaryTermProposalNotesLengthRule:
    max_length: int

    def check(self, item: FallbackGlossaryTermProposal) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGlossaryTermProposalValidator:
    """Runs every rule of a fallback glossary term proposal."""

    rules: list[FallbackGlossaryTermProposalRule]

    def validate(self, item: FallbackGlossaryTermProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackGlossaryTermProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGlossaryTermProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_glossary_term_proposal_validator() -> FallbackGlossaryTermProposalValidator:
    return FallbackGlossaryTermProposalValidator(
        rules=[FallbackGlossaryTermProposalRetriesRangeRule(min=64, max=1000), FallbackGlossaryTermProposalCodePrefixRule(prefix="OPS"), FallbackGlossaryTermProposalAllowedNameRule(allowed=[]), FallbackGlossaryTermProposalNotesLengthRule(max_length=255)],
    )


class FallbackGlossaryTermProposalStore(Protocol):
    """Keeps fallback glossary term proposals by code."""

    def find(self, code: str) -> FallbackGlossaryTermProposal | None: ...

    def save(self, item: FallbackGlossaryTermProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGlossaryTermProposal]: ...


@dataclass
class MemoryFallbackGlossaryTermProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGlossaryTermProposal]
    order: list[str]

    def find(self, code: str) -> FallbackGlossaryTermProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGlossaryTermProposal) -> None:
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

    def list(self) -> list[FallbackGlossaryTermProposal]:
        out: list[FallbackGlossaryTermProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_glossary_term_proposal_store() -> FallbackGlossaryTermProposalStore:
    return MemoryFallbackGlossaryTermProposalStore(items={}, order=[])


@dataclass
class CachedFallbackGlossaryTermProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGlossaryTermProposalStore
    entries: dict[str, FallbackGlossaryTermProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGlossaryTermProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGlossaryTermProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGlossaryTermProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGlossaryTermProposal]:
        return self.inner.list()


def new_cached_fallback_glossary_term_proposal_store(
    inner: MemoryFallbackGlossaryTermProposalStore,
    ttl: int,
    clock: Clock,
) -> FallbackGlossaryTermProposalStore:
    return CachedFallbackGlossaryTermProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGlossaryTermProposalQuery:
    """Selects fallback glossary term proposals. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGlossaryTermProposal) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGlossaryTermProposal]) -> list[FallbackGlossaryTermProposal]:
        matched: list[FallbackGlossaryTermProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_glossary_term_proposals(
    store: FallbackGlossaryTermProposalStore,
    query: FallbackGlossaryTermProposalQuery,
) -> list[FallbackGlossaryTermProposal]:
    return query.apply(store.list())


class FallbackGlossaryTermProposalStep(Protocol):
    """One step of the fallback glossary term proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGlossaryTermProposal, value: float) -> float: ...


@dataclass
class MinimumFallbackGlossaryTermProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackGlossaryTermProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackGlossaryTermProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackGlossaryTermProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackGlossaryTermProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackGlossaryTermProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackGlossaryTermProposalEngine:
    """Runs the fallback glossary term proposal steps in order and keeps a trace of each."""

    steps: list[FallbackGlossaryTermProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackGlossaryTermProposal) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackGlossaryTermProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_glossary_term_proposal_engine() -> FallbackGlossaryTermProposalEngine:
    return FallbackGlossaryTermProposalEngine(
        steps=[MinimumFallbackGlossaryTermProposalAdjuster(minimum=18.8), CapFallbackGlossaryTermProposalAdjuster(cap=48641.0), RoundingFallbackGlossaryTermProposalAdjuster(step=0.1)],
        trace=[],
        floor=3.2,
        ceiling=9290.0,
    )


@dataclass
class FallbackGlossaryTermProposalReport:
    """Totals of fallback glossary term proposals by locale."""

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


def build_fallback_glossary_term_proposal_report(
    title: str,
    items: list[FallbackGlossaryTermProposal],
    clock: Clock,
) -> FallbackGlossaryTermProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackGlossaryTermProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_glossary_term_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_fallback_glossary_term_proposal_code(code: str) -> str:
    """Puts a fallback glossary term proposal code in its canonical FGTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FGTP-"):
        return clean
    return f"FGTP-{clean.replace(' ', '-')}"


def fallback_glossary_term_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_glossary_term_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33382.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33382.0:
            break
        spent += amount
        accepted += 1
    return accepted
