"""Strict domain proposals: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictDomainProposalStatus(StrEnum):
    """Where a strict domain proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictDomainProposal:
    """One strict domain proposal, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    category: str
    threshold: float
    model_id: str
    drift: float
    timezone: str
    feature_name: str
    score: float
    checksum: str
    status: StrictDomainProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDomainProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictDomainProposalStatus) -> bool:
        match self.status:
            case StrictDomainProposalStatus.IDLE:
                return next_ == StrictDomainProposalStatus.READY or next_ == StrictDomainProposalStatus.STOPPED
            case StrictDomainProposalStatus.WARMING:
                return next_ == StrictDomainProposalStatus.DRAINING
            case StrictDomainProposalStatus.READY:
                match next_:
                    case StrictDomainProposalStatus.DRAINING | StrictDomainProposalStatus.STOPPED:
                        return True
                return False
            case StrictDomainProposalStatus.DRAINING:
                return next_ == StrictDomainProposalStatus.STOPPED
        return False

    def move_to(self, next_: StrictDomainProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict domain proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.drift + self.threshold, 2)

    def copy(self) -> StrictDomainProposal:
        return StrictDomainProposal(
            code=self.code,
            name=self.name,
            channel=self.channel,
            category=self.category,
            threshold=self.threshold,
            model_id=self.model_id,
            drift=self.drift,
            timezone=self.timezone,
            feature_name=self.feature_name,
            score=self.score,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_domain_proposal(code: str, name: str) -> StrictDomainProposal:
    """Starts a strict domain proposal in status idle."""
    return StrictDomainProposal(
        code=code,
        name=name,
        channel="",
        category="",
        threshold=0.0,
        model_id="",
        drift=0.0,
        timezone="",
        feature_name="",
        score=0.0,
        checksum="",
        status=StrictDomainProposalStatus.IDLE,
    )


class StrictDomainProposalRule(Protocol):
    """A rule a strict domain proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictDomainProposal) -> list[str]: ...


@dataclass
class StrictDomainProposalRequiredNameRule:
    message: str

    def check(self, item: StrictDomainProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDomainProposalCategoryLengthRule:
    max_length: int

    def check(self, item: StrictDomainProposal) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainProposalCodePrefixRule:
    prefix: str

    def check(self, item: StrictDomainProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDomainProposalScoreRangeRule:
    min: float
    max: float

    def check(self, item: StrictDomainProposal) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class StrictDomainProposalValidator:
    """Runs every rule of a strict domain proposal."""

    rules: list[StrictDomainProposalRule]

    def validate(self, item: StrictDomainProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictDomainProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDomainProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_domain_proposal_validator() -> StrictDomainProposalValidator:
    return StrictDomainProposalValidator(
        rules=[StrictDomainProposalRequiredNameRule(message="strict domain proposal needs a value"), StrictDomainProposalCategoryLengthRule(max_length=64), StrictDomainProposalCodePrefixRule(prefix="OPS"), StrictDomainProposalScoreRangeRule(min=1.2, max=4495.4)],
    )


class StrictDomainProposalStore(Protocol):
    """Keeps strict domain proposals by code."""

    def find(self, code: str) -> StrictDomainProposal | None: ...

    def save(self, item: StrictDomainProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDomainProposal]: ...


@dataclass
class MemoryStrictDomainProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDomainProposal]
    order: list[str]

    def find(self, code: str) -> StrictDomainProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDomainProposal) -> None:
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

    def list(self) -> list[StrictDomainProposal]:
        out: list[StrictDomainProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_domain_proposal_store() -> StrictDomainProposalStore:
    return MemoryStrictDomainProposalStore(items={}, order=[])


@dataclass
class CachedStrictDomainProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDomainProposalStore
    entries: dict[str, StrictDomainProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDomainProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDomainProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDomainProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDomainProposal]:
        return self.inner.list()


def new_cached_strict_domain_proposal_store(
    inner: MemoryStrictDomainProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictDomainProposalStore:
    return CachedStrictDomainProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDomainProposalQuery:
    """Selects strict domain proposals. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDomainProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDomainProposal]) -> list[StrictDomainProposal]:
        matched: list[StrictDomainProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_domain_proposals(
    store: StrictDomainProposalStore,
    query: StrictDomainProposalQuery,
) -> list[StrictDomainProposal]:
    return query.apply(store.list())


class StrictDomainProposalModifier(Protocol):
    """One step of the strict domain proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDomainProposal, value: float) -> float: ...


@dataclass
class PercentStrictDomainProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictDomainProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictDomainProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictDomainProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictDomainProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictDomainProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictDomainProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictDomainProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictDomainProposalEngine:
    """Runs the strict domain proposal steps in order and keeps a trace of each."""

    steps: list[StrictDomainProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictDomainProposal) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictDomainProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_domain_proposal_engine() -> StrictDomainProposalEngine:
    return StrictDomainProposalEngine(
        steps=[PercentStrictDomainProposalAdjuster(percent=-24.9), MinimumStrictDomainProposalAdjuster(minimum=11.1), CapStrictDomainProposalAdjuster(cap=47193.0), RoundingStrictDomainProposalAdjuster(step=1.0)],
        trace=[],
        floor=2.7,
        ceiling=24750.3,
    )


@dataclass
class StrictDomainProposalReport:
    """Totals of strict domain proposals by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_strict_domain_proposal_report(
    title: str,
    items: list[StrictDomainProposal],
    clock: Clock,
) -> StrictDomainProposalReport:
    groups: dict[str, list[StrictDomainProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictDomainProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return StrictDomainProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_domain_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def strict_domain_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def strict_domain_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23683.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23683.0:
            break
        spent += amount
        accepted += 1
    return accepted
