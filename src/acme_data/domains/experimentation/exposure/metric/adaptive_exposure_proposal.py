"""Adaptive exposure proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveExposureProposalStatus(StrEnum):
    """Where a adaptive exposure proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveExposureProposal:
    """The record of a adaptive exposure proposal and its current status."""

    code: str
    title: str
    sample_rate: float
    currency: str
    retries: int
    timezone: str
    row_count: int
    ratio: float
    margin: float
    status: AdaptiveExposureProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExposureProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExposureProposalStatus) -> bool:
        match self.status:
            case AdaptiveExposureProposalStatus.PROPOSED:
                match next_:
                    case AdaptiveExposureProposalStatus.REJECTED:
                        return True
                return False
            case AdaptiveExposureProposalStatus.APPROVED:
                return next_ == AdaptiveExposureProposalStatus.REJECTED or next_ == AdaptiveExposureProposalStatus.WITHDRAWN
            case AdaptiveExposureProposalStatus.REJECTED:
                match next_:
                    case AdaptiveExposureProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExposureProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive exposure proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.sample_rate - self.margin, 2)

    def copy(self) -> AdaptiveExposureProposal:
        return AdaptiveExposureProposal(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            currency=self.currency,
            retries=self.retries,
            timezone=self.timezone,
            row_count=self.row_count,
            ratio=self.ratio,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_exposure_proposal(code: str, title: str) -> AdaptiveExposureProposal:
    """Starts a adaptive exposure proposal in status proposed."""
    return AdaptiveExposureProposal(
        code=code,
        title=title,
        sample_rate=0.0,
        currency="",
        retries=0,
        timezone="",
        row_count=0,
        ratio=0.0,
        margin=0.0,
        status=AdaptiveExposureProposalStatus.PROPOSED,
    )


class AdaptiveExposureProposalRule(Protocol):
    """A rule a adaptive exposure proposal must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExposureProposal) -> list[str]: ...


@dataclass
class AdaptiveExposureProposalSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExposureProposal) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExposureProposalAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: AdaptiveExposureProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is blocked"]
        return []


@dataclass
class AdaptiveExposureProposalCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureProposalValidator:
    """Runs every rule of a adaptive exposure proposal."""

    rules: list[AdaptiveExposureProposalRule]

    def validate(self, item: AdaptiveExposureProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExposureProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExposureProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_exposure_proposal_validator() -> AdaptiveExposureProposalValidator:
    return AdaptiveExposureProposalValidator(
        rules=[AdaptiveExposureProposalSampleRateRangeRule(min=2.8, max=4454.6), AdaptiveExposureProposalAllowedCurrencyRule(allowed=["capped", "weighted"]), AdaptiveExposureProposalCodeLengthRule(max_length=16)],
    )


class AdaptiveExposureProposalStore(Protocol):
    """Keeps adaptive exposure proposals by code."""

    def find(self, code: str) -> AdaptiveExposureProposal | None: ...

    def save(self, item: AdaptiveExposureProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExposureProposal]: ...


@dataclass
class MemoryAdaptiveExposureProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExposureProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveExposureProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExposureProposal) -> None:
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

    def list(self) -> list[AdaptiveExposureProposal]:
        out: list[AdaptiveExposureProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_exposure_proposal_store() -> AdaptiveExposureProposalStore:
    return MemoryAdaptiveExposureProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveExposureProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExposureProposalStore
    entries: dict[str, AdaptiveExposureProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExposureProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExposureProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExposureProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExposureProposal]:
        return self.inner.list()


def new_cached_adaptive_exposure_proposal_store(
    inner: MemoryAdaptiveExposureProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExposureProposalStore:
    return CachedAdaptiveExposureProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExposureProposalQuery:
    """Selects adaptive exposure proposals. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExposureProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExposureProposal]) -> list[AdaptiveExposureProposal]:
        matched: list[AdaptiveExposureProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_exposure_proposals(
    store: AdaptiveExposureProposalStore,
    query: AdaptiveExposureProposalQuery,
) -> list[AdaptiveExposureProposal]:
    return query.apply(store.list())


class AdaptiveExposureProposalModifier(Protocol):
    """One step of the adaptive exposure proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float: ...


@dataclass
class CapAdaptiveExposureProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleAdaptiveExposureProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveExposureProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveExposureProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExposureProposalSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredAdaptiveExposureProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExposureProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveExposureProposalEngine:
    """Runs the adaptive exposure proposal steps in order and keeps a trace of each."""

    steps: list[AdaptiveExposureProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExposureProposal) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveExposureProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_exposure_proposal_engine(flags: Registry) -> AdaptiveExposureProposalEngine:
    return AdaptiveExposureProposalEngine(
        steps=[CapAdaptiveExposureProposalAdjuster(cap=13057.0), TitleAdaptiveExposureProposalAdjuster(factors={"east": 1.36, "south": 0.89, "online": 1.22}), FlaggedAdaptiveExposureProposalAdjuster(flags=flags, flag="adaptive-exposure-proposal-scheduled", percent=8.5), PercentAdaptiveExposureProposalAdjuster(percent=23.5), AdaptiveExposureProposalSampleRateOffsetAdjuster(weight=0.99), TieredAdaptiveExposureProposalAdjuster(bounds=[3117.0, 4990.0, 5991.0, 9385.0], rates=[0.87, 1.01, 1.18, 1.03])],
        trace=[],
        floor=3.0,
        ceiling=54136.9,
    )


@dataclass
class AdaptiveExposureProposalReport:
    """Totals of adaptive exposure proposals by title."""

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


def build_adaptive_exposure_proposal_report(
    title: str,
    items: list[AdaptiveExposureProposal],
    clock: Clock,
) -> AdaptiveExposureProposalReport:
    groups: dict[str, list[AdaptiveExposureProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveExposureProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return AdaptiveExposureProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveExposureProposalManager:
    """Moves adaptive exposure proposals through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExposureProposalStore
    validator: AdaptiveExposureProposalValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExposureProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExposureProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExposureProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive exposure proposal {code} not found")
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


def new_adaptive_exposure_proposal_manager(
    store: AdaptiveExposureProposalStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExposureProposalManager:
    return AdaptiveExposureProposalManager(
        store=store,
        validator=default_adaptive_exposure_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_exposure_proposal_engine(flags),
    )


def classify_adaptive_exposure_proposal(score: float) -> str:
    """Names the band a adaptive exposure proposal score falls in."""
    if score < 8.9:
        return "watch"
    if score < 13.2:
        return "low"
    if score < 55.4:
        return "medium"
    return "critical"


def adaptive_exposure_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_exposure_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6432.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6432.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_exposure_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
