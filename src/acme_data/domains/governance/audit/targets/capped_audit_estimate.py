"""Capped audit estimates: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAuditEstimateStatus(StrEnum):
    """Where a capped audit estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedAuditEstimate:
    """A capped audit estimate as the audit team keeps it."""

    code: str
    name: str
    window_days: int
    notes: str
    discount: float
    status: CappedAuditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAuditEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedAuditEstimateStatus) -> bool:
        match self.status:
            case CappedAuditEstimateStatus.IDLE:
                match next_:
                    case CappedAuditEstimateStatus.STOPPED:
                        return True
                return False
            case CappedAuditEstimateStatus.WARMING:
                return next_ == CappedAuditEstimateStatus.DRAINING or next_ == CappedAuditEstimateStatus.STOPPED
            case CappedAuditEstimateStatus.READY:
                return next_ == CappedAuditEstimateStatus.DRAINING or next_ == CappedAuditEstimateStatus.STOPPED
            case CappedAuditEstimateStatus.DRAINING:
                match next_:
                    case CappedAuditEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAuditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped audit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped audit estimate'} {self.code}"

    def projected_value(self) -> float:
        return round(self.discount - float(self.window_days), 2)

    def copy(self) -> CappedAuditEstimate:
        return CappedAuditEstimate(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            notes=self.notes,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_audit_estimate(code: str, name: str) -> CappedAuditEstimate:
    """Starts a capped audit estimate in status idle."""
    return CappedAuditEstimate(
        code=code,
        name=name,
        window_days=0,
        notes="",
        discount=0.0,
        status=CappedAuditEstimateStatus.IDLE,
    )


class CappedAuditEstimateRule(Protocol):
    """A rule a capped audit estimate must pass. Check returns its problems, or none."""

    def check(self, item: CappedAuditEstimate) -> list[str]: ...


@dataclass
class CappedAuditEstimateNameLengthRule:
    max_length: int

    def check(self, item: CappedAuditEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditEstimateNotesLengthRule:
    max_length: int

    def check(self, item: CappedAuditEstimate) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditEstimateCodeLengthRule:
    max_length: int

    def check(self, item: CappedAuditEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditEstimateValidator:
    """Runs every rule of a capped audit estimate."""

    rules: list[CappedAuditEstimateRule]

    def validate(self, item: CappedAuditEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAuditEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAuditEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_audit_estimate_validator() -> CappedAuditEstimateValidator:
    return CappedAuditEstimateValidator(
        rules=[CappedAuditEstimateNameLengthRule(max_length=1000), CappedAuditEstimateNotesLengthRule(max_length=16), CappedAuditEstimateCodeLengthRule(max_length=80)],
    )


class CappedAuditEstimateStore(Protocol):
    """Keeps capped audit estimates by code."""

    def find(self, code: str) -> CappedAuditEstimate | None: ...

    def save(self, item: CappedAuditEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAuditEstimate]: ...


@dataclass
class MemoryCappedAuditEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAuditEstimate]
    order: list[str]

    def find(self, code: str) -> CappedAuditEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAuditEstimate) -> None:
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

    def list(self) -> list[CappedAuditEstimate]:
        out: list[CappedAuditEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_audit_estimate_store() -> CappedAuditEstimateStore:
    return MemoryCappedAuditEstimateStore(items={}, order=[])


@dataclass
class CachedCappedAuditEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAuditEstimateStore
    entries: dict[str, CappedAuditEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAuditEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAuditEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAuditEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAuditEstimate]:
        return self.inner.list()


def new_cached_capped_audit_estimate_store(
    inner: MemoryCappedAuditEstimateStore,
    ttl: int,
    clock: Clock,
) -> CappedAuditEstimateStore:
    return CachedCappedAuditEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAuditEstimateQuery:
    """Selects capped audit estimates. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAuditEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAuditEstimate]) -> list[CappedAuditEstimate]:
        matched: list[CappedAuditEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_audit_estimates(
    store: CappedAuditEstimateStore,
    query: CappedAuditEstimateQuery,
) -> list[CappedAuditEstimate]:
    return query.apply(store.list())


class CappedAuditEstimateAdjuster(Protocol):
    """One step of the capped audit estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAuditEstimate, value: float) -> float: ...


@dataclass
class CappedAuditEstimateWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: CappedAuditEstimate, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class MinimumCappedAuditEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAuditEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCappedAuditEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedAuditEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedAuditEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAuditEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedAuditEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedAuditEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedAuditEstimateEngine:
    """Runs the capped audit estimate steps in order and keeps a trace of each."""

    steps: list[CappedAuditEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedAuditEstimate) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[CappedAuditEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_audit_estimate_engine(flags: Registry) -> CappedAuditEstimateEngine:
    return CappedAuditEstimateEngine(
        steps=[CappedAuditEstimateWindowDaysOffsetAdjuster(weight=1.94), MinimumCappedAuditEstimateAdjuster(minimum=33.3), FlaggedCappedAuditEstimateAdjuster(flags=flags, flag="capped-audit-estimate-legacy", percent=-2.2), TieredCappedAuditEstimateAdjuster(bounds=[1242.0, 3832.0, 5696.0, 8742.0], rates=[0.83, 0.86, 0.9, 0.97]), PercentCappedAuditEstimateAdjuster(percent=-9.3)],
        trace=[],
        floor=0.7,
        ceiling=90604.6,
    )


@dataclass
class CappedAuditEstimateReport:
    """Totals of capped audit estimates by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_audit_estimate_report(
    title: str,
    items: list[CappedAuditEstimate],
    clock: Clock,
) -> CappedAuditEstimateReport:
    groups: dict[str, list[CappedAuditEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedAuditEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return CappedAuditEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_audit_estimate(score: float) -> str:
    """Names the band a capped audit estimate score falls in."""
    if score < 14.8:
        return "ok"
    if score < 54.1:
        return "medium"
    if score < 99.2:
        return "minimal"
    return "critical"


def probe_capped_audit_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-audit-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_audit_estimate_code(code: str) -> str:
    """Puts a capped audit estimate code in its canonical CAE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAE-"):
        return clean
    return f"CAE-{clean.replace(' ', '-')}"
