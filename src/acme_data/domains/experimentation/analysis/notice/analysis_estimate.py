"""Analysis estimates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AnalysisEstimateStatus(StrEnum):
    """Where a analysis estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AnalysisEstimate:
    """A analysis estimate as the analysis team keeps it."""

    code: str
    name: str
    approved: bool
    locale: str
    summary: str
    row_count: int
    created_at: int
    status: AnalysisEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AnalysisEstimateStatus) -> bool:
        match self.status:
            case AnalysisEstimateStatus.PROPOSED:
                return next_ == AnalysisEstimateStatus.REJECTED or next_ == AnalysisEstimateStatus.WITHDRAWN
            case AnalysisEstimateStatus.APPROVED:
                return next_ == AnalysisEstimateStatus.REJECTED or next_ == AnalysisEstimateStatus.WITHDRAWN
            case AnalysisEstimateStatus.REJECTED:
                match next_:
                    case AnalysisEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'analysis estimate'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) - float(self.created_at), 2)

    def copy(self) -> AnalysisEstimate:
        return AnalysisEstimate(
            code=self.code,
            name=self.name,
            approved=self.approved,
            locale=self.locale,
            summary=self.summary,
            row_count=self.row_count,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_analysis_estimate(code: str, name: str) -> AnalysisEstimate:
    """Starts a analysis estimate in status proposed."""
    return AnalysisEstimate(
        code=code,
        name=name,
        approved=False,
        locale="",
        summary="",
        row_count=0,
        created_at=0,
        status=AnalysisEstimateStatus.PROPOSED,
    )


class AnalysisEstimateRule(Protocol):
    """A rule a analysis estimate must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisEstimate) -> list[str]: ...


@dataclass
class AnalysisEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisEstimate) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class AnalysisEstimateCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisEstimateCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisEstimateApprovedGuardRule:
    limit: int

    def check(self, item: AnalysisEstimate) -> list[str]:
        if item.approved and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while approved"]
        return []


@dataclass
class AnalysisEstimateAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: AnalysisEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class AnalysisEstimateValidator:
    """Runs every rule of a analysis estimate."""

    rules: list[AnalysisEstimateRule]

    def validate(self, item: AnalysisEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_estimate_validator() -> AnalysisEstimateValidator:
    return AnalysisEstimateValidator(
        rules=[AnalysisEstimateCreatedAtRangeRule(min=120, max=86400), AnalysisEstimateCodePrefixRule(prefix="X"), AnalysisEstimateCodeLengthRule(max_length=64), AnalysisEstimateApprovedGuardRule(limit=86400), AnalysisEstimateAllowedSummaryRule(allowed=["lenient", "scheduled"])],
    )


class AnalysisEstimateStore(Protocol):
    """Keeps analysis estimates by code."""

    def find(self, code: str) -> AnalysisEstimate | None: ...

    def save(self, item: AnalysisEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisEstimate]: ...


@dataclass
class MemoryAnalysisEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisEstimate]
    order: list[str]

    def find(self, code: str) -> AnalysisEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisEstimate) -> None:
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

    def list(self) -> list[AnalysisEstimate]:
        out: list[AnalysisEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_estimate_store() -> AnalysisEstimateStore:
    return MemoryAnalysisEstimateStore(items={}, order=[])


@dataclass
class CachedAnalysisEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisEstimateStore
    entries: dict[str, AnalysisEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisEstimate]:
        return self.inner.list()


def new_cached_analysis_estimate_store(
    inner: MemoryAnalysisEstimateStore,
    ttl: int,
    clock: Clock,
) -> AnalysisEstimateStore:
    return CachedAnalysisEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisEstimateQuery:
    """Selects analysis estimates. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisEstimate]) -> list[AnalysisEstimate]:
        matched: list[AnalysisEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_estimates(store: AnalysisEstimateStore, query: AnalysisEstimateQuery) -> list[AnalysisEstimate]:
    return query.apply(store.list())


class AnalysisEstimateFactor(Protocol):
    """One step of the analysis estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisEstimate, value: float) -> float: ...


@dataclass
class PercentAnalysisEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAnalysisEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleAnalysisEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: AnalysisEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAnalysisEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AnalysisEstimateEngine:
    """Runs the analysis estimate steps in order and keeps a trace of each."""

    steps: list[AnalysisEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AnalysisEstimate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_analysis_estimate_engine(flags: Registry) -> AnalysisEstimateEngine:
    return AnalysisEstimateEngine(
        steps=[PercentAnalysisEstimateAdjuster(percent=-4.4), FlaggedAnalysisEstimateAdjuster(flags=flags, flag="analysis-estimate-adaptive", percent=-3.3), LocaleAnalysisEstimateAdjuster(factors={"central": 1.19, "south": 0.96}), RoundingAnalysisEstimateAdjuster(step=1.0)],
        trace=[],
        floor=0.9,
        ceiling=83797.8,
    )


def probe_analysis_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_analysis_estimate_code(code: str) -> str:
    """Puts a analysis estimate code in its canonical AE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AE-"):
        return clean
    return f"AE-{clean.replace(' ', '-')}"


def merge_analysis_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def analysis_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
