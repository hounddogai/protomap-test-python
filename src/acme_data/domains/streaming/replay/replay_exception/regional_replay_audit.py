"""Regional replay audits: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalReplayAuditStatus(StrEnum):
    """Where a regional replay audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalReplayAudit:
    """The record of a regional replay audit and its current status."""

    code: str
    title: str
    sample_rate: float
    source: str
    retries: int
    segment: str
    owner_id: str
    phone: str
    row_count: int
    discount: float
    status: RegionalReplayAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayAuditStatus) -> bool:
        match self.status:
            case RegionalReplayAuditStatus.CREATED:
                match next_:
                    case RegionalReplayAuditStatus.RETIRED:
                        return True
                return False
            case RegionalReplayAuditStatus.VALIDATED:
                return next_ == RegionalReplayAuditStatus.RETIRED
            case RegionalReplayAuditStatus.PUBLISHED:
                return next_ == RegionalReplayAuditStatus.RETIRED
        return False

    def move_to(self, next_: RegionalReplayAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional replay audit'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.retries) * float(self.row_count), 2)

    def copy(self) -> RegionalReplayAudit:
        return RegionalReplayAudit(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            source=self.source,
            retries=self.retries,
            segment=self.segment,
            owner_id=self.owner_id,
            phone=self.phone,
            row_count=self.row_count,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_replay_audit(code: str, title: str) -> RegionalReplayAudit:
    """Starts a regional replay audit in status created."""
    return RegionalReplayAudit(
        code=code,
        title=title,
        sample_rate=0.0,
        source="",
        retries=0,
        segment="",
        owner_id="",
        phone="",
        row_count=0,
        discount=0.0,
        status=RegionalReplayAuditStatus.CREATED,
    )


class RegionalReplayAuditRule(Protocol):
    """A rule a regional replay audit must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplayAudit) -> list[str]: ...


@dataclass
class RegionalReplayAuditCodeLengthRule:
    max_length: int

    def check(self, item: RegionalReplayAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayAuditRequiredSourceRule:
    message: str

    def check(self, item: RegionalReplayAudit) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalReplayAudit) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalReplayAuditValidator:
    """Runs every rule of a regional replay audit."""

    rules: list[RegionalReplayAuditRule]

    def validate(self, item: RegionalReplayAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalReplayAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplayAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_audit_validator() -> RegionalReplayAuditValidator:
    return RegionalReplayAuditValidator(
        rules=[RegionalReplayAuditCodeLengthRule(max_length=64), RegionalReplayAuditRequiredSourceRule(message="regional replay audit needs a value"), RegionalReplayAuditRetriesRangeRule(min=80, max=86400)],
    )


class RegionalReplayAuditStore(Protocol):
    """Keeps regional replay audits by code."""

    def find(self, code: str) -> RegionalReplayAudit | None: ...

    def save(self, item: RegionalReplayAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalReplayAudit]: ...


@dataclass
class MemoryRegionalReplayAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalReplayAudit]
    order: list[str]

    def find(self, code: str) -> RegionalReplayAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalReplayAudit) -> None:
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

    def list(self) -> list[RegionalReplayAudit]:
        out: list[RegionalReplayAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_replay_audit_store() -> RegionalReplayAuditStore:
    return MemoryRegionalReplayAuditStore(items={}, order=[])


@dataclass
class CachedRegionalReplayAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalReplayAuditStore
    entries: dict[str, RegionalReplayAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalReplayAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalReplayAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalReplayAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalReplayAudit]:
        return self.inner.list()


def new_cached_regional_replay_audit_store(
    inner: MemoryRegionalReplayAuditStore,
    ttl: int,
    clock: Clock,
) -> RegionalReplayAuditStore:
    return CachedRegionalReplayAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalReplayAuditQuery:
    """Selects regional replay audits. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalReplayAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalReplayAudit]) -> list[RegionalReplayAudit]:
        matched: list[RegionalReplayAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_replay_audits(
    store: RegionalReplayAuditStore,
    query: RegionalReplayAuditQuery,
) -> list[RegionalReplayAudit]:
    return query.apply(store.list())


class RegionalReplayAuditStep(Protocol):
    """One step of the regional replay audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalReplayAudit, value: float) -> float: ...


@dataclass
class CapRegionalReplayAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalReplayAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalReplayAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalReplayAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalReplayAuditSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: RegionalReplayAudit, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredRegionalReplayAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalReplayAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceRegionalReplayAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RegionalReplayAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalReplayAuditEngine:
    """Runs the regional replay audit steps in order and keeps a trace of each."""

    steps: list[RegionalReplayAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalReplayAudit) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[RegionalReplayAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_replay_audit_engine() -> RegionalReplayAuditEngine:
    return RegionalReplayAuditEngine(
        steps=[CapRegionalReplayAuditAdjuster(cap=11118.0), MinimumRegionalReplayAuditAdjuster(minimum=11.4), RegionalReplayAuditSampleRateOffsetAdjuster(weight=1.23), TieredRegionalReplayAuditAdjuster(bounds=[670.0, 691.0, 2394.0, 4018.0], rates=[0.95, 0.93, 0.86, 1.2]), SourceRegionalReplayAuditAdjuster(factors={"north": 1.32, "retail": 1.25, "south": 1.01})],
        trace=[],
        floor=4.7,
        ceiling=59529.6,
    )


@dataclass
class RegionalReplayAuditReport:
    """Totals of regional replay audits by source."""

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


def build_regional_replay_audit_report(
    title: str,
    items: list[RegionalReplayAudit],
    clock: Clock,
) -> RegionalReplayAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalReplayAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_regional_replay_audit(score: float) -> str:
    """Names the band a regional replay audit score falls in."""
    if score < 28.1:
        return "watch"
    if score < 49.1:
        return "medium"
    if score < 58.4:
        return "minimal"
    if score < 67.8:
        return "high"
    return "critical"


def regional_replay_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75458.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75458.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_replay_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_replay_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
