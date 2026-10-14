"""Regional idle cluster estimates: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalIdleClusterEstimateStatus(StrEnum):
    """Where a regional idle cluster estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalIdleClusterEstimate:
    """A regional idle cluster estimate. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    channel: str
    margin: float
    summary: str
    phone: str
    checksum: str
    weight: float
    status: RegionalIdleClusterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalIdleClusterEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalIdleClusterEstimateStatus) -> bool:
        match self.status:
            case RegionalIdleClusterEstimateStatus.IDLE:
                return next_ == RegionalIdleClusterEstimateStatus.DRAINING
            case RegionalIdleClusterEstimateStatus.WARMING:
                return next_ == RegionalIdleClusterEstimateStatus.DRAINING or next_ == RegionalIdleClusterEstimateStatus.STOPPED
            case RegionalIdleClusterEstimateStatus.READY:
                match next_:
                    case RegionalIdleClusterEstimateStatus.DRAINING:
                        return True
                return False
            case RegionalIdleClusterEstimateStatus.DRAINING:
                return next_ == RegionalIdleClusterEstimateStatus.STOPPED
        return False

    def move_to(self, next_: RegionalIdleClusterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional idle cluster estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional idle cluster estimate'} {self.code}"

    def projected_load(self) -> float:
        return round(self.weight - self.margin, 2)

    def copy(self) -> RegionalIdleClusterEstimate:
        return RegionalIdleClusterEstimate(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            channel=self.channel,
            margin=self.margin,
            summary=self.summary,
            phone=self.phone,
            checksum=self.checksum,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_idle_cluster_estimate(code: str, name: str) -> RegionalIdleClusterEstimate:
    """Starts a regional idle cluster estimate in status idle."""
    return RegionalIdleClusterEstimate(
        code=code,
        name=name,
        attempts=0,
        channel="",
        margin=0.0,
        summary="",
        phone="",
        checksum="",
        weight=0.0,
        status=RegionalIdleClusterEstimateStatus.IDLE,
    )


class RegionalIdleClusterEstimateRule(Protocol):
    """A rule a regional idle cluster estimate must pass. Check returns its problems, or none."""

    def check(self, item: RegionalIdleClusterEstimate) -> list[str]: ...


@dataclass
class RegionalIdleClusterEstimateRequiredChannelRule:
    message: str

    def check(self, item: RegionalIdleClusterEstimate) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterEstimateWeightRangeRule:
    min: float
    max: float

    def check(self, item: RegionalIdleClusterEstimate) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalIdleClusterEstimateRequiredSummaryRule:
    message: str

    def check(self, item: RegionalIdleClusterEstimate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalIdleClusterEstimateCodePrefixRule:
    prefix: str

    def check(self, item: RegionalIdleClusterEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalIdleClusterEstimateValidator:
    """Runs every rule of a regional idle cluster estimate."""

    rules: list[RegionalIdleClusterEstimateRule]

    def validate(self, item: RegionalIdleClusterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalIdleClusterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalIdleClusterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_idle_cluster_estimate_validator() -> RegionalIdleClusterEstimateValidator:
    return RegionalIdleClusterEstimateValidator(
        rules=[RegionalIdleClusterEstimateRequiredChannelRule(message="regional idle cluster estimate needs an entry"), RegionalIdleClusterEstimateWeightRangeRule(min=8.0, max=2164.9), RegionalIdleClusterEstimateRequiredSummaryRule(message="regional idle cluster estimate needs an entry"), RegionalIdleClusterEstimateCodePrefixRule(prefix="X")],
    )


class RegionalIdleClusterEstimateStore(Protocol):
    """Keeps regional idle cluster estimates by code."""

    def find(self, code: str) -> RegionalIdleClusterEstimate | None: ...

    def save(self, item: RegionalIdleClusterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalIdleClusterEstimate]: ...


@dataclass
class MemoryRegionalIdleClusterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalIdleClusterEstimate]
    order: list[str]

    def find(self, code: str) -> RegionalIdleClusterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalIdleClusterEstimate) -> None:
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

    def list(self) -> list[RegionalIdleClusterEstimate]:
        out: list[RegionalIdleClusterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_idle_cluster_estimate_store() -> RegionalIdleClusterEstimateStore:
    return MemoryRegionalIdleClusterEstimateStore(items={}, order=[])


@dataclass
class CachedRegionalIdleClusterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalIdleClusterEstimateStore
    entries: dict[str, RegionalIdleClusterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalIdleClusterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalIdleClusterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalIdleClusterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalIdleClusterEstimate]:
        return self.inner.list()


def new_cached_regional_idle_cluster_estimate_store(
    inner: MemoryRegionalIdleClusterEstimateStore,
    ttl: int,
    clock: Clock,
) -> RegionalIdleClusterEstimateStore:
    return CachedRegionalIdleClusterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalIdleClusterEstimateQuery:
    """Selects regional idle cluster estimates. Empty fields match all."""

    channel: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalIdleClusterEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalIdleClusterEstimate]) -> list[RegionalIdleClusterEstimate]:
        matched: list[RegionalIdleClusterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_idle_cluster_estimates(
    store: RegionalIdleClusterEstimateStore,
    query: RegionalIdleClusterEstimateQuery,
) -> list[RegionalIdleClusterEstimate]:
    return query.apply(store.list())


class RegionalIdleClusterEstimateModifier(Protocol):
    """One step of the regional idle cluster estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalIdleClusterEstimate, value: float) -> float: ...


@dataclass
class PercentRegionalIdleClusterEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalIdleClusterEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalIdleClusterEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalIdleClusterEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalIdleClusterEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalIdleClusterEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalIdleClusterEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalIdleClusterEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalIdleClusterEstimateEngine:
    """Runs the regional idle cluster estimate steps in order and keeps a trace of each."""

    steps: list[RegionalIdleClusterEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalIdleClusterEstimate) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[RegionalIdleClusterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_idle_cluster_estimate_engine(flags: Registry) -> RegionalIdleClusterEstimateEngine:
    return RegionalIdleClusterEstimateEngine(
        steps=[PercentRegionalIdleClusterEstimateAdjuster(percent=20.8), CapRegionalIdleClusterEstimateAdjuster(cap=9566.0), MinimumRegionalIdleClusterEstimateAdjuster(minimum=7.1), FlaggedRegionalIdleClusterEstimateAdjuster(flags=flags, flag="regional-idle-cluster-estimate-strict", percent=-0.1)],
        trace=[],
        floor=4.4,
        ceiling=9398.1,
    )


@dataclass
class RegionalIdleClusterEstimateReport:
    """Totals of regional idle cluster estimates by channel."""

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


def build_regional_idle_cluster_estimate_report(
    title: str,
    items: list[RegionalIdleClusterEstimate],
    clock: Clock,
) -> RegionalIdleClusterEstimateReport:
    groups: dict[str, list[RegionalIdleClusterEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalIdleClusterEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return RegionalIdleClusterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalIdleClusterEstimateCoordinator:
    """Moves regional idle cluster estimates through their life cycle and keeps a journal of what it did."""

    store: RegionalIdleClusterEstimateStore
    validator: RegionalIdleClusterEstimateValidator
    clock: Clock
    journal: list[str]
    engine: RegionalIdleClusterEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalIdleClusterEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalIdleClusterEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional idle cluster estimate {code} not found")
        result = self.engine.compute(item)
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


def new_regional_idle_cluster_estimate_coordinator(
    store: RegionalIdleClusterEstimateStore,
    clock: Clock,
    flags: Registry,
) -> RegionalIdleClusterEstimateCoordinator:
    return RegionalIdleClusterEstimateCoordinator(
        store=store,
        validator=default_regional_idle_cluster_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_idle_cluster_estimate_engine(flags),
    )


def classify_regional_idle_cluster_estimate(score: float) -> str:
    """Names the band a regional idle cluster estimate score falls in."""
    if score < 50.3:
        return "minimal"
    if score < 54.4:
        return "critical"
    return "ok"


def regional_idle_cluster_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57183.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57183.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_idle_cluster_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
