"""Strict steward estimates: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.override_item.domain_override import normalize_domain_override_code
from acme_data.domains.catalogops.domain.override_item.strict_domain_variance import StrictDomainVariance
from acme_data.domains.catalogops.steward.pending_steward_proposal.default_steward_estimate import (
    DefaultStewardEstimate,
)
from acme_data.domains.catalogops.steward.pending_steward_proposal.tiered_steward_proposal import (
    tiered_steward_proposal_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictStewardEstimateStatus(StrEnum):
    """Where a strict steward estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictStewardEstimate:
    """The record of a strict steward estimate and its current status."""

    code: str
    name: str
    ceiling: float
    channel: str
    priority: int
    region: str
    status: StrictStewardEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictStewardEstimateStatus) -> bool:
        match self.status:
            case StrictStewardEstimateStatus.REQUESTED:
                return next_ == StrictStewardEstimateStatus.GRANTED or next_ == StrictStewardEstimateStatus.REVOKED
            case StrictStewardEstimateStatus.GRANTED:
                return next_ == StrictStewardEstimateStatus.EXPIRED
            case StrictStewardEstimateStatus.REVOKED:
                match next_:
                    case StrictStewardEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictStewardEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict steward estimate'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ceiling + float(self.priority), 2)

    def copy(self) -> StrictStewardEstimate:
        return StrictStewardEstimate(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            channel=self.channel,
            priority=self.priority,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_steward_estimate(code: str, name: str) -> StrictStewardEstimate:
    """Starts a strict steward estimate in status requested."""
    return StrictStewardEstimate(
        code=code,
        name=name,
        ceiling=0.0,
        channel="",
        priority=0,
        region="",
        status=StrictStewardEstimateStatus.REQUESTED,
    )


class StrictStewardEstimateRule(Protocol):
    """A rule a strict steward estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictStewardEstimate) -> list[str]: ...


@dataclass
class StrictStewardEstimateRequiredCodeRule:
    message: str

    def check(self, item: StrictStewardEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardEstimateCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StrictStewardEstimate) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictStewardEstimateRequiredRegionRule:
    message: str

    def check(self, item: StrictStewardEstimate) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardEstimateRequiredChannelRule:
    message: str

    def check(self, item: StrictStewardEstimate) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardEstimateValidator:
    """Runs every rule of a strict steward estimate."""

    rules: list[StrictStewardEstimateRule]

    def validate(self, item: StrictStewardEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictStewardEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStewardEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_steward_estimate_validator() -> StrictStewardEstimateValidator:
    return StrictStewardEstimateValidator(
        rules=[StrictStewardEstimateRequiredCodeRule(message="strict steward estimate needs this field"), StrictStewardEstimateCeilingRangeRule(min=8.4, max=2607.6), StrictStewardEstimateRequiredRegionRule(message="strict steward estimate needs an entry"), StrictStewardEstimateRequiredChannelRule(message="strict steward estimate needs a value")],
    )


class StrictStewardEstimateStore(Protocol):
    """Keeps strict steward estimates by code."""

    def find(self, code: str) -> StrictStewardEstimate | None: ...

    def save(self, item: StrictStewardEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictStewardEstimate]: ...


@dataclass
class MemoryStrictStewardEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictStewardEstimate]
    order: list[str]

    def find(self, code: str) -> StrictStewardEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictStewardEstimate) -> None:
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

    def list(self) -> list[StrictStewardEstimate]:
        out: list[StrictStewardEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_steward_estimate_store() -> StrictStewardEstimateStore:
    return MemoryStrictStewardEstimateStore(items={}, order=[])


@dataclass
class CachedStrictStewardEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictStewardEstimateStore
    entries: dict[str, StrictStewardEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictStewardEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictStewardEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictStewardEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictStewardEstimate]:
        return self.inner.list()


def new_cached_strict_steward_estimate_store(
    inner: MemoryStrictStewardEstimateStore,
    ttl: int,
    clock: Clock,
) -> StrictStewardEstimateStore:
    return CachedStrictStewardEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictStewardEstimateQuery:
    """Selects strict steward estimates. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictStewardEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictStewardEstimate]) -> list[StrictStewardEstimate]:
        matched: list[StrictStewardEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_steward_estimates(
    store: StrictStewardEstimateStore,
    query: StrictStewardEstimateQuery,
) -> list[StrictStewardEstimate]:
    return query.apply(store.list())


@dataclass
class StrictStewardEstimateReport:
    """Totals of strict steward estimates by channel."""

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


def build_strict_steward_estimate_report(
    title: str,
    items: list[StrictStewardEstimate],
    clock: Clock,
) -> StrictStewardEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictStewardEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictStewardEstimateWorkflow:
    """Moves strict steward estimates through their life cycle and keeps a journal of what it did."""

    store: StrictStewardEstimateStore
    validator: StrictStewardEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictStewardEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictStewardEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_strict_steward_estimate_workflow(
    store: StrictStewardEstimateStore,
    clock: Clock,
) -> StrictStewardEstimateWorkflow:
    return StrictStewardEstimateWorkflow(
        store=store,
        validator=default_strict_steward_estimate_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_steward_estimate(score: float) -> str:
    """Names the band a strict steward estimate score falls in."""
    if score < 4.0:
        return "critical"
    if score < 41.5:
        return "low"
    return "ok"


def strict_steward_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_strict_steward_estimate_code(code: str) -> str:
    """Puts a strict steward estimate code in its canonical SSE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSE-"):
        return clean
    return f"SSE-{clean.replace(' ', '-')}"


def probe_strict_steward_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-steward-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_domain_variances_for_estimate(items: list[StrictDomainVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_strict_steward_estimates_from_variance(items: list[StrictDomainVariance]) -> list[StrictStewardEstimate]:
    out: list[StrictStewardEstimate] = []
    for item in items:
        derived = new_strict_steward_estimate(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_strict_steward_estimate(item: StrictStewardEstimate) -> str:
    return normalize_domain_override_code(item.code)


def summarize_default_steward_estimates_for_estimate(items: list[DefaultStewardEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_strict_steward_estimates_from_estimate(
    items: list[DefaultStewardEstimate],
) -> list[StrictStewardEstimate]:
    out: list[StrictStewardEstimate] = []
    for item in items:
        derived = new_strict_steward_estimate(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_strict_steward_estimate(item: StrictStewardEstimate) -> float:
    return tiered_steward_proposal_weight(1, True)
