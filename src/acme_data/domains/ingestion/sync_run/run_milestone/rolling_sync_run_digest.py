"""Rolling sync run digests: the record, its validation rules, stores, calculation, reports, and policies."""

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


class RollingSyncRunDigestStatus(StrEnum):
    """Where a rolling sync run digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingSyncRunDigest:
    """The record of a rolling sync run digest and its current status."""

    code: str
    title: str
    phone: str
    accuracy: float
    ratio: float
    status: RollingSyncRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSyncRunDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingSyncRunDigestStatus) -> bool:
        match self.status:
            case RollingSyncRunDigestStatus.IDLE:
                return next_ == RollingSyncRunDigestStatus.STOPPED
            case RollingSyncRunDigestStatus.WARMING:
                return next_ == RollingSyncRunDigestStatus.STOPPED
            case RollingSyncRunDigestStatus.READY:
                match next_:
                    case RollingSyncRunDigestStatus.DRAINING | RollingSyncRunDigestStatus.STOPPED:
                        return True
                return False
            case RollingSyncRunDigestStatus.DRAINING:
                match next_:
                    case RollingSyncRunDigestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingSyncRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling sync run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(self.ratio * self.accuracy, 2)

    def copy(self) -> RollingSyncRunDigest:
        return RollingSyncRunDigest(
            code=self.code,
            title=self.title,
            phone=self.phone,
            accuracy=self.accuracy,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_sync_run_digest(code: str, title: str) -> RollingSyncRunDigest:
    """Starts a rolling sync run digest in status idle."""
    return RollingSyncRunDigest(
        code=code,
        title=title,
        phone="",
        accuracy=0.0,
        ratio=0.0,
        status=RollingSyncRunDigestStatus.IDLE,
    )


class RollingSyncRunDigestRule(Protocol):
    """A rule a rolling sync run digest must pass. Check returns its problems, or none."""

    def check(self, item: RollingSyncRunDigest) -> list[str]: ...


@dataclass
class RollingSyncRunDigestCodePrefixRule:
    prefix: str

    def check(self, item: RollingSyncRunDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingSyncRunDigestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingSyncRunDigest) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RollingSyncRunDigestRequiredPhoneRule:
    message: str

    def check(self, item: RollingSyncRunDigest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSyncRunDigestValidator:
    """Runs every rule of a rolling sync run digest."""

    rules: list[RollingSyncRunDigestRule]

    def validate(self, item: RollingSyncRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSyncRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSyncRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_sync_run_digest_validator() -> RollingSyncRunDigestValidator:
    return RollingSyncRunDigestValidator(
        rules=[RollingSyncRunDigestCodePrefixRule(prefix="OPS"), RollingSyncRunDigestAccuracyRangeRule(min=8.4, max=1776.0), RollingSyncRunDigestRequiredPhoneRule(message="rolling sync run digest needs this field")],
    )


class RollingSyncRunDigestStore(Protocol):
    """Keeps rolling sync run digests by code."""

    def find(self, code: str) -> RollingSyncRunDigest | None: ...

    def save(self, item: RollingSyncRunDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSyncRunDigest]: ...


@dataclass
class MemoryRollingSyncRunDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSyncRunDigest]
    order: list[str]

    def find(self, code: str) -> RollingSyncRunDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSyncRunDigest) -> None:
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

    def list(self) -> list[RollingSyncRunDigest]:
        out: list[RollingSyncRunDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_sync_run_digest_store() -> RollingSyncRunDigestStore:
    return MemoryRollingSyncRunDigestStore(items={}, order=[])


@dataclass
class CachedRollingSyncRunDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSyncRunDigestStore
    entries: dict[str, RollingSyncRunDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSyncRunDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSyncRunDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSyncRunDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSyncRunDigest]:
        return self.inner.list()


def new_cached_rolling_sync_run_digest_store(
    inner: MemoryRollingSyncRunDigestStore,
    ttl: int,
    clock: Clock,
) -> RollingSyncRunDigestStore:
    return CachedRollingSyncRunDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSyncRunDigestQuery:
    """Selects rolling sync run digests. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSyncRunDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSyncRunDigest]) -> list[RollingSyncRunDigest]:
        matched: list[RollingSyncRunDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_sync_run_digests(
    store: RollingSyncRunDigestStore,
    query: RollingSyncRunDigestQuery,
) -> list[RollingSyncRunDigest]:
    return query.apply(store.list())


class RollingSyncRunDigestFactor(Protocol):
    """One step of the rolling sync run digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float: ...


@dataclass
class MinimumRollingSyncRunDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingSyncRunDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingSyncRunDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingSyncRunDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRollingSyncRunDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingSyncRunDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingSyncRunDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingSyncRunDigestEngine:
    """Runs the rolling sync run digest steps in order and keeps a trace of each."""

    steps: list[RollingSyncRunDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingSyncRunDigest) -> float:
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

    def evaluate_all(self, items: list[RollingSyncRunDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_sync_run_digest_engine(flags: Registry) -> RollingSyncRunDigestEngine:
    return RollingSyncRunDigestEngine(
        steps=[MinimumRollingSyncRunDigestAdjuster(minimum=34.9), TitleRollingSyncRunDigestAdjuster(factors={"north": 1.36, "west": 1.12, "east": 1.17}), TieredRollingSyncRunDigestAdjuster(bounds=[111.0, 368.0, 1927.0, 9614.0], rates=[1.17, 1.01, 1.06, 0.89]), RoundingRollingSyncRunDigestAdjuster(step=0.25), CapRollingSyncRunDigestAdjuster(cap=43269.0), FlaggedRollingSyncRunDigestAdjuster(flags=flags, flag="rolling-sync-run-digest-fallback", percent=-5.2)],
        trace=[],
        floor=4.9,
        ceiling=8587.3,
    )


@dataclass
class RollingSyncRunDigestReport:
    """Totals of rolling sync run digests by title."""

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


def build_rolling_sync_run_digest_report(
    title: str,
    items: list[RollingSyncRunDigest],
    clock: Clock,
) -> RollingSyncRunDigestReport:
    groups: dict[str, list[RollingSyncRunDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingSyncRunDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return RollingSyncRunDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_sync_run_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_rolling_sync_run_digest_code(code: str) -> str:
    """Puts a rolling sync run digest code in its canonical RSRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRD-"):
        return clean
    return f"RSRD-{clean.replace(' ', '-')}"


def rolling_sync_run_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59997.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59997.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_sync_run_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
