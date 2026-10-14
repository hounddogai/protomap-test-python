"""Default domain claims: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDomainClaimStatus(StrEnum):
    """Where a default domain claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultDomainClaim:
    """A default domain claim. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    column: str
    grace_days: int
    status: DefaultDomainClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDomainClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultDomainClaimStatus) -> bool:
        match self.status:
            case DefaultDomainClaimStatus.IDLE:
                match next_:
                    case DefaultDomainClaimStatus.READY | DefaultDomainClaimStatus.STOPPED:
                        return True
                return False
            case DefaultDomainClaimStatus.WARMING:
                match next_:
                    case DefaultDomainClaimStatus.READY:
                        return True
                return False
            case DefaultDomainClaimStatus.READY:
                match next_:
                    case DefaultDomainClaimStatus.STOPPED:
                        return True
                return False
            case DefaultDomainClaimStatus.DRAINING:
                match next_:
                    case DefaultDomainClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultDomainClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default domain claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) - self.null_ratio, 2)

    def copy(self) -> DefaultDomainClaim:
        return DefaultDomainClaim(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            column=self.column,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_domain_claim(code: str, title: str) -> DefaultDomainClaim:
    """Starts a default domain claim in status idle."""
    return DefaultDomainClaim(
        code=code,
        title=title,
        null_ratio=0.0,
        column="",
        grace_days=0,
        status=DefaultDomainClaimStatus.IDLE,
    )


class DefaultDomainClaimRule(Protocol):
    """A rule a default domain claim must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDomainClaim) -> list[str]: ...


@dataclass
class DefaultDomainClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultDomainClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class DefaultDomainClaimRequiredCodeRule:
    message: str

    def check(self, item: DefaultDomainClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDomainClaimNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDomainClaim) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class DefaultDomainClaimTitleLengthRule:
    max_length: int

    def check(self, item: DefaultDomainClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDomainClaimValidator:
    """Runs every rule of a default domain claim."""

    rules: list[DefaultDomainClaimRule]

    def validate(self, item: DefaultDomainClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDomainClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDomainClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_domain_claim_validator() -> DefaultDomainClaimValidator:
    return DefaultDomainClaimValidator(
        rules=[DefaultDomainClaimAllowedCodeRule(allowed=["default", "primary", "global"]), DefaultDomainClaimRequiredCodeRule(message="default domain claim needs this field"), DefaultDomainClaimNullRatioRangeRule(min=6.6, max=689.1), DefaultDomainClaimTitleLengthRule(max_length=16)],
    )


class DefaultDomainClaimStore(Protocol):
    """Keeps default domain claims by code."""

    def find(self, code: str) -> DefaultDomainClaim | None: ...

    def save(self, item: DefaultDomainClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDomainClaim]: ...


@dataclass
class MemoryDefaultDomainClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDomainClaim]
    order: list[str]

    def find(self, code: str) -> DefaultDomainClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDomainClaim) -> None:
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

    def list(self) -> list[DefaultDomainClaim]:
        out: list[DefaultDomainClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_domain_claim_store() -> DefaultDomainClaimStore:
    return MemoryDefaultDomainClaimStore(items={}, order=[])


@dataclass
class CachedDefaultDomainClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDomainClaimStore
    entries: dict[str, DefaultDomainClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDomainClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDomainClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDomainClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDomainClaim]:
        return self.inner.list()


def new_cached_default_domain_claim_store(
    inner: MemoryDefaultDomainClaimStore,
    ttl: int,
    clock: Clock,
) -> DefaultDomainClaimStore:
    return CachedDefaultDomainClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDomainClaimQuery:
    """Selects default domain claims. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDomainClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDomainClaim]) -> list[DefaultDomainClaim]:
        matched: list[DefaultDomainClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_domain_claims(
    store: DefaultDomainClaimStore,
    query: DefaultDomainClaimQuery,
) -> list[DefaultDomainClaim]:
    return query.apply(store.list())


class DefaultDomainClaimFactor(Protocol):
    """One step of the default domain claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDomainClaim, value: float) -> float: ...


@dataclass
class RoundingDefaultDomainClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDomainClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultDomainClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDomainClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultDomainClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDomainClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultDomainClaimGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: DefaultDomainClaim, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapDefaultDomainClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultDomainClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleDefaultDomainClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultDomainClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultDomainClaimEngine:
    """Runs the default domain claim steps in order and keeps a trace of each."""

    steps: list[DefaultDomainClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultDomainClaim) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultDomainClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_domain_claim_engine() -> DefaultDomainClaimEngine:
    return DefaultDomainClaimEngine(
        steps=[RoundingDefaultDomainClaimAdjuster(step=0.1), PercentDefaultDomainClaimAdjuster(percent=15.0), TieredDefaultDomainClaimAdjuster(bounds=[1520.0, 1717.0, 9756.0], rates=[0.94, 1.14, 1.04]), DefaultDomainClaimGraceDaysOffsetAdjuster(weight=1.55), CapDefaultDomainClaimAdjuster(cap=37282.0), TitleDefaultDomainClaimAdjuster(factors={"central": 1.25, "north": 1.07})],
        trace=[],
        floor=2.5,
        ceiling=31520.7,
    )


@dataclass
class DefaultDomainClaimReport:
    """Totals of default domain claims by title."""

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


def build_default_domain_claim_report(
    title: str,
    items: list[DefaultDomainClaim],
    clock: Clock,
) -> DefaultDomainClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultDomainClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_domain_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_default_domain_claim(score: float) -> str:
    """Names the band a default domain claim score falls in."""
    if score < 48.3:
        return "medium"
    if score < 64.5:
        return "elevated"
    if score < 88.5:
        return "critical"
    return "minimal"


def default_domain_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
