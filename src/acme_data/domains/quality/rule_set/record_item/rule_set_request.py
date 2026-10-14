"""Rule set requests: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.adjustment.check_run_baseline import check_run_baseline_weight
from acme_data.domains.quality.check_run.adjustment.check_run_segment import CheckRunSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetRequestStatus(StrEnum):
    """Where a rule set request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RuleSetRequest:
    """The record of a rule set request and its current status."""

    code: str
    label: str
    active: bool
    bytes_scanned: int
    batch_size: int
    status: RuleSetRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetRequestStatus) -> bool:
        match self.status:
            case RuleSetRequestStatus.CREATED:
                match next_:
                    case RuleSetRequestStatus.RETIRED:
                        return True
                return False
            case RuleSetRequestStatus.VALIDATED:
                return next_ == RuleSetRequestStatus.PUBLISHED
            case RuleSetRequestStatus.PUBLISHED:
                return next_ == RuleSetRequestStatus.RETIRED
        return False

    def move_to(self, next_: RuleSetRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) + float(self.bytes_scanned), 2)

    def copy(self) -> RuleSetRequest:
        return RuleSetRequest(
            code=self.code,
            label=self.label,
            active=self.active,
            bytes_scanned=self.bytes_scanned,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_request(code: str, label: str) -> RuleSetRequest:
    """Starts a rule set request in status created."""
    return RuleSetRequest(
        code=code,
        label=label,
        active=False,
        bytes_scanned=0,
        batch_size=0,
        status=RuleSetRequestStatus.CREATED,
    )


class RuleSetRequestRule(Protocol):
    """A rule a rule set request must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetRequest) -> list[str]: ...


@dataclass
class RuleSetRequestLabelLengthRule:
    max_length: int

    def check(self, item: RuleSetRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetRequestActiveGuardRule:
    limit: int

    def check(self, item: RuleSetRequest) -> list[str]:
        if item.active and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while active"]
        return []


@dataclass
class RuleSetRequestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetRequest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetRequestCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetRequestValidator:
    """Runs every rule of a rule set request."""

    rules: list[RuleSetRequestRule]

    def validate(self, item: RuleSetRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_request_validator() -> RuleSetRequestValidator:
    return RuleSetRequestValidator(
        rules=[RuleSetRequestLabelLengthRule(max_length=64), RuleSetRequestActiveGuardRule(limit=86400), RuleSetRequestBatchSizeRangeRule(min=255, max=3600), RuleSetRequestCodeLengthRule(max_length=32)],
    )


class RuleSetRequestStore(Protocol):
    """Keeps rule set requests by code."""

    def find(self, code: str) -> RuleSetRequest | None: ...

    def save(self, item: RuleSetRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetRequest]: ...


@dataclass
class MemoryRuleSetRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetRequest]
    order: list[str]

    def find(self, code: str) -> RuleSetRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetRequest) -> None:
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

    def list(self) -> list[RuleSetRequest]:
        out: list[RuleSetRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_request_store() -> RuleSetRequestStore:
    return MemoryRuleSetRequestStore(items={}, order=[])


@dataclass
class CachedRuleSetRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetRequestStore
    entries: dict[str, RuleSetRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetRequest]:
        return self.inner.list()


def new_cached_rule_set_request_store(
    inner: MemoryRuleSetRequestStore,
    ttl: int,
    clock: Clock,
) -> RuleSetRequestStore:
    return CachedRuleSetRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetRequestQuery:
    """Selects rule set requests. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetRequest]) -> list[RuleSetRequest]:
        matched: list[RuleSetRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_requests(store: RuleSetRequestStore, query: RuleSetRequestQuery) -> list[RuleSetRequest]:
    return query.apply(store.list())


class RuleSetRequestStep(Protocol):
    """One step of the rule set request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetRequest, value: float) -> float: ...


@dataclass
class PercentRuleSetRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRuleSetRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRuleSetRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRuleSetRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetRequestBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: RuleSetRequest, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapRuleSetRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RuleSetRequestEngine:
    """Runs the rule set request steps in order and keeps a trace of each."""

    steps: list[RuleSetRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetRequest) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[RuleSetRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_request_engine(flags: Registry) -> RuleSetRequestEngine:
    return RuleSetRequestEngine(
        steps=[PercentRuleSetRequestAdjuster(percent=15.8), TieredRuleSetRequestAdjuster(bounds=[2191.0, 7270.0, 8610.0], rates=[0.95, 0.92, 0.88]), FlaggedRuleSetRequestAdjuster(flags=flags, flag="rule-set-request-strict", percent=-1.9), RoundingRuleSetRequestAdjuster(step=0.25), RuleSetRequestBytesScannedOffsetAdjuster(weight=0.87), CapRuleSetRequestAdjuster(cap=15235.0)],
        trace=[],
        floor=0.2,
        ceiling=12533.5,
    )


def rule_set_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2927.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2927.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rule_set_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_check_run_segments_for_request(items: list[CheckRunSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_rule_set_requests_from_segment(items: list[CheckRunSegment]) -> list[RuleSetRequest]:
    out: list[RuleSetRequest] = []
    for item in items:
        derived = new_rule_set_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_rule_set_request(item: RuleSetRequest) -> float:
    return check_run_baseline_weight(2, True)
