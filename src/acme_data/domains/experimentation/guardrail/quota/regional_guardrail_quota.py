"""Regional guardrail quotas: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalGuardrailQuotaStatus(StrEnum):
    """Where a regional guardrail quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalGuardrailQuota:
    """A regional guardrail quota. Its code is unique within a tenant."""

    code: str
    name: str
    segment: str
    job_id: str
    sample_rate: float
    owner_team: str
    status: RegionalGuardrailQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGuardrailQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalGuardrailQuotaStatus) -> bool:
        match self.status:
            case RegionalGuardrailQuotaStatus.DRAFT:
                match next_:
                    case RegionalGuardrailQuotaStatus.ACTIVE:
                        return True
                return False
            case RegionalGuardrailQuotaStatus.PENDING:
                match next_:
                    case RegionalGuardrailQuotaStatus.ACTIVE:
                        return True
                return False
            case RegionalGuardrailQuotaStatus.ACTIVE:
                match next_:
                    case RegionalGuardrailQuotaStatus.SUSPENDED | RegionalGuardrailQuotaStatus.CLOSED:
                        return True
                return False
            case RegionalGuardrailQuotaStatus.SUSPENDED:
                match next_:
                    case RegionalGuardrailQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGuardrailQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional guardrail quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> RegionalGuardrailQuota:
        return RegionalGuardrailQuota(
            code=self.code,
            name=self.name,
            segment=self.segment,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_guardrail_quota(code: str, name: str) -> RegionalGuardrailQuota:
    """Starts a regional guardrail quota in status draft."""
    return RegionalGuardrailQuota(
        code=code,
        name=name,
        segment="",
        job_id="",
        sample_rate=0.0,
        owner_team="",
        status=RegionalGuardrailQuotaStatus.DRAFT,
    )


class RegionalGuardrailQuotaRule(Protocol):
    """A rule a regional guardrail quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGuardrailQuota) -> list[str]: ...


@dataclass
class RegionalGuardrailQuotaJobIdLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailQuota) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailQuotaRequiredJobIdRule:
    message: str

    def check(self, item: RegionalGuardrailQuota) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailQuotaAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: RegionalGuardrailQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is below minimum"]
        return []


@dataclass
class RegionalGuardrailQuotaNameLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailQuotaRequiredCodeRule:
    message: str

    def check(self, item: RegionalGuardrailQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailQuotaSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalGuardrailQuota) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RegionalGuardrailQuotaValidator:
    """Runs every rule of a regional guardrail quota."""

    rules: list[RegionalGuardrailQuotaRule]

    def validate(self, item: RegionalGuardrailQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGuardrailQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGuardrailQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_guardrail_quota_validator() -> RegionalGuardrailQuotaValidator:
    return RegionalGuardrailQuotaValidator(
        rules=[RegionalGuardrailQuotaJobIdLengthRule(max_length=86400), RegionalGuardrailQuotaRequiredJobIdRule(message="regional guardrail quota needs this field"), RegionalGuardrailQuotaAllowedSegmentRule(allowed=[]), RegionalGuardrailQuotaNameLengthRule(max_length=16), RegionalGuardrailQuotaRequiredCodeRule(message="regional guardrail quota needs an entry"), RegionalGuardrailQuotaSampleRateRangeRule(min=7.3, max=284.3)],
    )


class RegionalGuardrailQuotaStore(Protocol):
    """Keeps regional guardrail quotas by code."""

    def find(self, code: str) -> RegionalGuardrailQuota | None: ...

    def save(self, item: RegionalGuardrailQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGuardrailQuota]: ...


@dataclass
class MemoryRegionalGuardrailQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGuardrailQuota]
    order: list[str]

    def find(self, code: str) -> RegionalGuardrailQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGuardrailQuota) -> None:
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

    def list(self) -> list[RegionalGuardrailQuota]:
        out: list[RegionalGuardrailQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_guardrail_quota_store() -> RegionalGuardrailQuotaStore:
    return MemoryRegionalGuardrailQuotaStore(items={}, order=[])


@dataclass
class CachedRegionalGuardrailQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGuardrailQuotaStore
    entries: dict[str, RegionalGuardrailQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGuardrailQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGuardrailQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGuardrailQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGuardrailQuota]:
        return self.inner.list()


def new_cached_regional_guardrail_quota_store(
    inner: MemoryRegionalGuardrailQuotaStore,
    ttl: int,
    clock: Clock,
) -> RegionalGuardrailQuotaStore:
    return CachedRegionalGuardrailQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGuardrailQuotaQuery:
    """Selects regional guardrail quotas. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGuardrailQuota) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGuardrailQuota]) -> list[RegionalGuardrailQuota]:
        matched: list[RegionalGuardrailQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_guardrail_quotas(
    store: RegionalGuardrailQuotaStore,
    query: RegionalGuardrailQuotaQuery,
) -> list[RegionalGuardrailQuota]:
    return query.apply(store.list())


class RegionalGuardrailQuotaStep(Protocol):
    """One step of the regional guardrail quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGuardrailQuota, value: float) -> float: ...


@dataclass
class CapRegionalGuardrailQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalGuardrailQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalGuardrailQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalGuardrailQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalGuardrailQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGuardrailQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalGuardrailQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalGuardrailQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalGuardrailQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalGuardrailQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalGuardrailQuotaEngine:
    """Runs the regional guardrail quota steps in order and keeps a trace of each."""

    steps: list[RegionalGuardrailQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalGuardrailQuota) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalGuardrailQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_guardrail_quota_engine() -> RegionalGuardrailQuotaEngine:
    return RegionalGuardrailQuotaEngine(
        steps=[CapRegionalGuardrailQuotaAdjuster(cap=35407.0), PercentRegionalGuardrailQuotaAdjuster(percent=-9.2), MinimumRegionalGuardrailQuotaAdjuster(minimum=16.3), TieredRegionalGuardrailQuotaAdjuster(bounds=[2960.0, 7198.0], rates=[1.1, 0.91]), RoundingRegionalGuardrailQuotaAdjuster(step=1.0)],
        trace=[],
        floor=2.1,
        ceiling=40680.9,
    )


@dataclass
class RegionalGuardrailQuotaView:
    """How screens and exports show a regional guardrail quota."""

    code: str
    name: str
    segment: str
    job_id: str
    sample_rate_text: str
    owner_team_text: str
    status_label: str


def to_regional_guardrail_quota_view(item: RegionalGuardrailQuota) -> RegionalGuardrailQuotaView:
    return RegionalGuardrailQuotaView(
        code=item.code,
        name=item.name,
        segment=item.segment,
        job_id=item.job_id,
        sample_rate_text=format(item.sample_rate, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_regional_guardrail_quota_views(items: list[RegionalGuardrailQuota]) -> list[RegionalGuardrailQuotaView]:
    views: list[RegionalGuardrailQuotaView] = []
    for item in items:
        views.append(to_regional_guardrail_quota_view(item))
    return views


def sum_regional_guardrail_quota_view(view: RegionalGuardrailQuotaView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_sample_rate


def merge_regional_guardrail_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_guardrail_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-guardrail-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_guardrail_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
