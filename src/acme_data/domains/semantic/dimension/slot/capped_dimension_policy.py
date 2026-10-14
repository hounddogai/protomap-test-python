"""Capped dimension policies: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedDimensionPolicyStatus(StrEnum):
    """Where a capped dimension policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedDimensionPolicy:
    """The record of a capped dimension policy and its current status."""

    code: str
    label: str
    reviewer: str
    score: float
    segment: str
    updated_at: int
    status: CappedDimensionPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDimensionPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedDimensionPolicyStatus) -> bool:
        match self.status:
            case CappedDimensionPolicyStatus.DRAFT:
                return next_ == CappedDimensionPolicyStatus.CLOSED
            case CappedDimensionPolicyStatus.PENDING:
                match next_:
                    case CappedDimensionPolicyStatus.ACTIVE | CappedDimensionPolicyStatus.CLOSED:
                        return True
                return False
            case CappedDimensionPolicyStatus.ACTIVE:
                match next_:
                    case CappedDimensionPolicyStatus.SUSPENDED | CappedDimensionPolicyStatus.CLOSED:
                        return True
                return False
            case CappedDimensionPolicyStatus.SUSPENDED:
                return next_ == CappedDimensionPolicyStatus.CLOSED
        return False

    def move_to(self, next_: CappedDimensionPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped dimension policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(float(self.updated_at) + self.score, 2)

    def copy(self) -> CappedDimensionPolicy:
        return CappedDimensionPolicy(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            score=self.score,
            segment=self.segment,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_dimension_policy(code: str, label: str) -> CappedDimensionPolicy:
    """Starts a capped dimension policy in status draft."""
    return CappedDimensionPolicy(
        code=code,
        label=label,
        reviewer="",
        score=0.0,
        segment="",
        updated_at=0,
        status=CappedDimensionPolicyStatus.DRAFT,
    )


class CappedDimensionPolicyRule(Protocol):
    """A rule a capped dimension policy must pass. Check returns its problems, or none."""

    def check(self, item: CappedDimensionPolicy) -> list[str]: ...


@dataclass
class CappedDimensionPolicyUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedDimensionPolicy) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CappedDimensionPolicyAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: CappedDimensionPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is too long"]
        return []


@dataclass
class CappedDimensionPolicyLabelLengthRule:
    max_length: int

    def check(self, item: CappedDimensionPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDimensionPolicyRequiredCodeRule:
    message: str

    def check(self, item: CappedDimensionPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDimensionPolicyCodePrefixRule:
    prefix: str

    def check(self, item: CappedDimensionPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedDimensionPolicyCodeLengthRule:
    max_length: int

    def check(self, item: CappedDimensionPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDimensionPolicyValidator:
    """Runs every rule of a capped dimension policy."""

    rules: list[CappedDimensionPolicyRule]

    def validate(self, item: CappedDimensionPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedDimensionPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDimensionPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_dimension_policy_validator() -> CappedDimensionPolicyValidator:
    return CappedDimensionPolicyValidator(
        rules=[CappedDimensionPolicyUpdatedAtRangeRule(min=80, max=255), CappedDimensionPolicyAllowedSegmentRule(allowed=["fallback", "lenient"]), CappedDimensionPolicyLabelLengthRule(max_length=80), CappedDimensionPolicyRequiredCodeRule(message="capped dimension policy needs a value"), CappedDimensionPolicyCodePrefixRule(prefix="ACM"), CappedDimensionPolicyCodeLengthRule(max_length=1000)],
    )


class CappedDimensionPolicyStore(Protocol):
    """Keeps capped dimension policies by code."""

    def find(self, code: str) -> CappedDimensionPolicy | None: ...

    def save(self, item: CappedDimensionPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDimensionPolicy]: ...


@dataclass
class MemoryCappedDimensionPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDimensionPolicy]
    order: list[str]

    def find(self, code: str) -> CappedDimensionPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDimensionPolicy) -> None:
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

    def list(self) -> list[CappedDimensionPolicy]:
        out: list[CappedDimensionPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_dimension_policy_store() -> CappedDimensionPolicyStore:
    return MemoryCappedDimensionPolicyStore(items={}, order=[])


@dataclass
class CachedCappedDimensionPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDimensionPolicyStore
    entries: dict[str, CappedDimensionPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDimensionPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDimensionPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDimensionPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDimensionPolicy]:
        return self.inner.list()


def new_cached_capped_dimension_policy_store(
    inner: MemoryCappedDimensionPolicyStore,
    ttl: int,
    clock: Clock,
) -> CappedDimensionPolicyStore:
    return CachedCappedDimensionPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDimensionPolicyQuery:
    """Selects capped dimension policies. Empty fields match all."""

    segment: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDimensionPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDimensionPolicy]) -> list[CappedDimensionPolicy]:
        matched: list[CappedDimensionPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_dimension_policies(
    store: CappedDimensionPolicyStore,
    query: CappedDimensionPolicyQuery,
) -> list[CappedDimensionPolicy]:
    return query.apply(store.list())


class CappedDimensionPolicyAdjuster(Protocol):
    """One step of the capped dimension policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedDimensionPolicy, value: float) -> float: ...


@dataclass
class SegmentCappedDimensionPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: CappedDimensionPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedDimensionPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedDimensionPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedDimensionPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedDimensionPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedDimensionPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedDimensionPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCappedDimensionPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedDimensionPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedDimensionPolicyEngine:
    """Runs the capped dimension policy steps in order and keeps a trace of each."""

    steps: list[CappedDimensionPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedDimensionPolicy) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[CappedDimensionPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_dimension_policy_engine(flags: Registry) -> CappedDimensionPolicyEngine:
    return CappedDimensionPolicyEngine(
        steps=[SegmentCappedDimensionPolicyAdjuster(factors={"central": 1.33}), RoundingCappedDimensionPolicyAdjuster(step=1.0), CapCappedDimensionPolicyAdjuster(cap=956.0), MinimumCappedDimensionPolicyAdjuster(minimum=42.6), FlaggedCappedDimensionPolicyAdjuster(flags=flags, flag="capped-dimension-policy-default", percent=-1.2)],
        trace=[],
        floor=2.5,
        ceiling=52466.1,
    )


@dataclass
class CappedDimensionPolicyReport:
    """Totals of capped dimension policies by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_capped_dimension_policy_report(
    title: str,
    items: list[CappedDimensionPolicy],
    clock: Clock,
) -> CappedDimensionPolicyReport:
    groups: dict[str, list[CappedDimensionPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedDimensionPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return CappedDimensionPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedDimensionPolicyService:
    """Moves capped dimension policies through their life cycle and keeps a journal of what it did."""

    store: CappedDimensionPolicyStore
    validator: CappedDimensionPolicyValidator
    clock: Clock
    journal: list[str]
    engine: CappedDimensionPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dimension policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedDimensionPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dimension policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedDimensionPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dimension policy {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_dimension_policy_service(
    store: CappedDimensionPolicyStore,
    clock: Clock,
    flags: Registry,
) -> CappedDimensionPolicyService:
    return CappedDimensionPolicyService(
        store=store,
        validator=default_capped_dimension_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_dimension_policy_engine(flags),
    )


def probe_capped_dimension_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-dimension-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_dimension_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_capped_dimension_policy(score: float) -> str:
    """Names the band a capped dimension policy score falls in."""
    if score < 15.0:
        return "high"
    if score < 22.5:
        return "ok"
    if score < 71.5:
        return "minimal"
    if score < 88.3:
        return "elevated"
    return "watch"
