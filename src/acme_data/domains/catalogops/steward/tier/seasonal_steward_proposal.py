"""Seasonal steward proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalStewardProposalStatus(StrEnum):
    """Where a seasonal steward proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalStewardProposal:
    """A seasonal steward proposal. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    window_days: int
    description: str
    region: str
    sequence: int
    watermark: int
    grace_days: int
    budget: float
    status: SeasonalStewardProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStewardProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalStewardProposalStatus) -> bool:
        match self.status:
            case SeasonalStewardProposalStatus.PROPOSED:
                match next_:
                    case SeasonalStewardProposalStatus.REJECTED:
                        return True
                return False
            case SeasonalStewardProposalStatus.APPROVED:
                return next_ == SeasonalStewardProposalStatus.WITHDRAWN
            case SeasonalStewardProposalStatus.REJECTED:
                return next_ == SeasonalStewardProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalStewardProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal steward proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.grace_days) + self.budget, 2)

    def copy(self) -> SeasonalStewardProposal:
        return SeasonalStewardProposal(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            window_days=self.window_days,
            description=self.description,
            region=self.region,
            sequence=self.sequence,
            watermark=self.watermark,
            grace_days=self.grace_days,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_steward_proposal(code: str, label: str) -> SeasonalStewardProposal:
    """Starts a seasonal steward proposal in status proposed."""
    return SeasonalStewardProposal(
        code=code,
        label=label,
        checksum="",
        window_days=0,
        description="",
        region="",
        sequence=0,
        watermark=0,
        grace_days=0,
        budget=0.0,
        status=SeasonalStewardProposalStatus.PROPOSED,
    )


class SeasonalStewardProposalRule(Protocol):
    """A rule a seasonal steward proposal must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStewardProposal) -> list[str]: ...


@dataclass
class SeasonalStewardProposalRequiredChecksumRule:
    message: str

    def check(self, item: SeasonalStewardProposal) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardProposalDescriptionLengthRule:
    max_length: int

    def check(self, item: SeasonalStewardProposal) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStewardProposalCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalStewardProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStewardProposalRequiredCodeRule:
    message: str

    def check(self, item: SeasonalStewardProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardProposalGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalStewardProposal) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalStewardProposalRequiredLabelRule:
    message: str

    def check(self, item: SeasonalStewardProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardProposalValidator:
    """Runs every rule of a seasonal steward proposal."""

    rules: list[SeasonalStewardProposalRule]

    def validate(self, item: SeasonalStewardProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalStewardProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStewardProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_steward_proposal_validator() -> SeasonalStewardProposalValidator:
    return SeasonalStewardProposalValidator(
        rules=[SeasonalStewardProposalRequiredChecksumRule(message="seasonal steward proposal needs an entry"), SeasonalStewardProposalDescriptionLengthRule(max_length=120), SeasonalStewardProposalCodeLengthRule(max_length=64), SeasonalStewardProposalRequiredCodeRule(message="seasonal steward proposal needs an entry"), SeasonalStewardProposalGraceDaysRangeRule(min=3600, max=86400), SeasonalStewardProposalRequiredLabelRule(message="seasonal steward proposal needs a value")],
    )


class SeasonalStewardProposalStore(Protocol):
    """Keeps seasonal steward proposals by code."""

    def find(self, code: str) -> SeasonalStewardProposal | None: ...

    def save(self, item: SeasonalStewardProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStewardProposal]: ...


@dataclass
class MemorySeasonalStewardProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStewardProposal]
    order: list[str]

    def find(self, code: str) -> SeasonalStewardProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStewardProposal) -> None:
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

    def list(self) -> list[SeasonalStewardProposal]:
        out: list[SeasonalStewardProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_steward_proposal_store() -> SeasonalStewardProposalStore:
    return MemorySeasonalStewardProposalStore(items={}, order=[])


@dataclass
class CachedSeasonalStewardProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStewardProposalStore
    entries: dict[str, SeasonalStewardProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStewardProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStewardProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStewardProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStewardProposal]:
        return self.inner.list()


def new_cached_seasonal_steward_proposal_store(
    inner: MemorySeasonalStewardProposalStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStewardProposalStore:
    return CachedSeasonalStewardProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStewardProposalQuery:
    """Selects seasonal steward proposals. Empty fields match all."""

    region: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStewardProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStewardProposal]) -> list[SeasonalStewardProposal]:
        matched: list[SeasonalStewardProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_steward_proposals(
    store: SeasonalStewardProposalStore,
    query: SeasonalStewardProposalQuery,
) -> list[SeasonalStewardProposal]:
    return query.apply(store.list())


class SeasonalStewardProposalAdjuster(Protocol):
    """One step of the seasonal steward proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStewardProposal, value: float) -> float: ...


@dataclass
class FlaggedSeasonalStewardProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalStewardProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionSeasonalStewardProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalStewardProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalStewardProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalStewardProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalStewardProposalEngine:
    """Runs the seasonal steward proposal steps in order and keeps a trace of each."""

    steps: list[SeasonalStewardProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalStewardProposal) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalStewardProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_steward_proposal_engine(flags: Registry) -> SeasonalStewardProposalEngine:
    return SeasonalStewardProposalEngine(
        steps=[FlaggedSeasonalStewardProposalAdjuster(flags=flags, flag="seasonal-steward-proposal-global", percent=8.6), RegionSeasonalStewardProposalAdjuster(factors={"north": 1.04, "retail": 0.95}), PercentSeasonalStewardProposalAdjuster(percent=-21.7)],
        trace=[],
        floor=2.1,
        ceiling=87228.0,
    )


@dataclass
class SeasonalStewardProposalReport:
    """Totals of seasonal steward proposals by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_seasonal_steward_proposal_report(
    title: str,
    items: list[SeasonalStewardProposal],
    clock: Clock,
) -> SeasonalStewardProposalReport:
    groups: dict[str, list[SeasonalStewardProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalStewardProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return SeasonalStewardProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalStewardProposalService:
    """Moves seasonal steward proposals through their life cycle and keeps a journal of what it did."""

    store: SeasonalStewardProposalStore
    validator: SeasonalStewardProposalValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalStewardProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStewardProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStewardProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal steward proposal {code} not found")
        result = self.engine.run(item)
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


def new_seasonal_steward_proposal_service(
    store: SeasonalStewardProposalStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalStewardProposalService:
    return SeasonalStewardProposalService(
        store=store,
        validator=default_seasonal_steward_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_steward_proposal_engine(flags),
    )


def seasonal_steward_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_seasonal_steward_proposal(score: float) -> str:
    """Names the band a seasonal steward proposal score falls in."""
    if score < 33.9:
        return "minimal"
    if score < 79.7:
        return "low"
    return "high"
