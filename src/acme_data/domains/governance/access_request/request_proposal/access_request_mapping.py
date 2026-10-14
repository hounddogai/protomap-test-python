"""Access request mappings: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestMappingStatus(StrEnum):
    """Where a access request mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AccessRequestMapping:
    """One access request mapping, with what the planners need to act on it."""

    code: str
    title: str
    name: str
    ceiling: float
    owner_id: str
    partition: str
    external_ref: str
    watermark: int
    country: str
    status: AccessRequestMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestMappingStatus) -> bool:
        match self.status:
            case AccessRequestMappingStatus.NEW:
                match next_:
                    case AccessRequestMappingStatus.RUNNING | AccessRequestMappingStatus.FAILED:
                        return True
                return False
            case AccessRequestMappingStatus.QUEUED:
                match next_:
                    case AccessRequestMappingStatus.RUNNING:
                        return True
                return False
            case AccessRequestMappingStatus.RUNNING:
                match next_:
                    case AccessRequestMappingStatus.DONE | AccessRequestMappingStatus.FAILED:
                        return True
                return False
            case AccessRequestMappingStatus.DONE:
                match next_:
                    case AccessRequestMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'access request mapping'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.watermark) * self.ceiling, 2)

    def copy(self) -> AccessRequestMapping:
        return AccessRequestMapping(
            code=self.code,
            title=self.title,
            name=self.name,
            ceiling=self.ceiling,
            owner_id=self.owner_id,
            partition=self.partition,
            external_ref=self.external_ref,
            watermark=self.watermark,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_access_request_mapping(code: str, title: str) -> AccessRequestMapping:
    """Starts a access request mapping in status new."""
    return AccessRequestMapping(
        code=code,
        title=title,
        name="",
        ceiling=0.0,
        owner_id="",
        partition="",
        external_ref="",
        watermark=0,
        country="",
        status=AccessRequestMappingStatus.NEW,
    )


class AccessRequestMappingRule(Protocol):
    """A rule a access request mapping must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestMapping) -> list[str]: ...


@dataclass
class AccessRequestMappingCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestMappingAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: AccessRequestMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is not allowed"]
        return []


@dataclass
class AccessRequestMappingCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestMappingRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestMappingCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestMapping) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestMappingWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestMapping) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestMappingValidator:
    """Runs every rule of a access request mapping."""

    rules: list[AccessRequestMappingRule]

    def validate(self, item: AccessRequestMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_mapping_validator() -> AccessRequestMappingValidator:
    return AccessRequestMappingValidator(
        rules=[AccessRequestMappingCodeLengthRule(max_length=80), AccessRequestMappingAllowedPartitionRule(allowed=["default", "legacy", "scheduled"]), AccessRequestMappingCodePrefixRule(prefix="Q"), AccessRequestMappingRequiredCodeRule(message="access request mapping needs an entry"), AccessRequestMappingCeilingRangeRule(min=6.6, max=4889.1), AccessRequestMappingWatermarkRangeRule(min=16, max=255)],
    )


class AccessRequestMappingStore(Protocol):
    """Keeps access request mappings by code."""

    def find(self, code: str) -> AccessRequestMapping | None: ...

    def save(self, item: AccessRequestMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestMapping]: ...


@dataclass
class MemoryAccessRequestMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestMapping]
    order: list[str]

    def find(self, code: str) -> AccessRequestMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestMapping) -> None:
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

    def list(self) -> list[AccessRequestMapping]:
        out: list[AccessRequestMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_mapping_store() -> AccessRequestMappingStore:
    return MemoryAccessRequestMappingStore(items={}, order=[])


@dataclass
class CachedAccessRequestMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestMappingStore
    entries: dict[str, AccessRequestMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestMapping]:
        return self.inner.list()


def new_cached_access_request_mapping_store(
    inner: MemoryAccessRequestMappingStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestMappingStore:
    return CachedAccessRequestMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestMappingQuery:
    """Selects access request mappings. Empty fields match all."""

    country: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestMapping]) -> list[AccessRequestMapping]:
        matched: list[AccessRequestMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_mappings(
    store: AccessRequestMappingStore,
    query: AccessRequestMappingQuery,
) -> list[AccessRequestMapping]:
    return query.apply(store.list())


class AccessRequestMappingStep(Protocol):
    """One step of the access request mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestMapping, value: float) -> float: ...


@dataclass
class AccessRequestMappingWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: AccessRequestMapping, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class FlaggedAccessRequestMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAccessRequestMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAccessRequestMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAccessRequestMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAccessRequestMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AccessRequestMappingEngine:
    """Runs the access request mapping steps in order and keeps a trace of each."""

    steps: list[AccessRequestMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestMapping) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[AccessRequestMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_mapping_engine(flags: Registry) -> AccessRequestMappingEngine:
    return AccessRequestMappingEngine(
        steps=[AccessRequestMappingWatermarkOffsetAdjuster(weight=0.38), FlaggedAccessRequestMappingAdjuster(flags=flags, flag="access-request-mapping-fallback", percent=-7.8), CapAccessRequestMappingAdjuster(cap=12330.0), MinimumAccessRequestMappingAdjuster(minimum=23.9), PercentAccessRequestMappingAdjuster(percent=13.1), RoundingAccessRequestMappingAdjuster(step=5.0)],
        trace=[],
        floor=4.5,
        ceiling=12374.1,
    )


@dataclass
class AccessRequestMappingReport:
    """Totals of access request mappings by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_access_request_mapping_report(
    title: str,
    items: list[AccessRequestMapping],
    clock: Clock,
) -> AccessRequestMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def access_request_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_access_request_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
