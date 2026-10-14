"""Regional metric digests: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalMetricDigestStatus(StrEnum):
    """Where a regional metric digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalMetricDigest:
    """A regional metric digest as the metric team keeps it."""

    code: str
    label: str
    amount: float
    archived: bool
    description: str
    status: RegionalMetricDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricDigestStatus) -> bool:
        match self.status:
            case RegionalMetricDigestStatus.DRAFT:
                return next_ == RegionalMetricDigestStatus.PENDING or next_ == RegionalMetricDigestStatus.CLOSED
            case RegionalMetricDigestStatus.PENDING:
                match next_:
                    case RegionalMetricDigestStatus.ACTIVE | RegionalMetricDigestStatus.SUSPENDED:
                        return True
                return False
            case RegionalMetricDigestStatus.ACTIVE:
                match next_:
                    case RegionalMetricDigestStatus.SUSPENDED | RegionalMetricDigestStatus.CLOSED:
                        return True
                return False
            case RegionalMetricDigestStatus.SUSPENDED:
                match next_:
                    case RegionalMetricDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalMetricDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional metric digest'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> RegionalMetricDigest:
        return RegionalMetricDigest(
            code=self.code,
            label=self.label,
            amount=self.amount,
            archived=self.archived,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_metric_digest(code: str, label: str) -> RegionalMetricDigest:
    """Starts a regional metric digest in status draft."""
    return RegionalMetricDigest(
        code=code,
        label=label,
        amount=0.0,
        archived=False,
        description="",
        status=RegionalMetricDigestStatus.DRAFT,
    )


class RegionalMetricDigestRule(Protocol):
    """A rule a regional metric digest must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricDigest) -> list[str]: ...


@dataclass
class RegionalMetricDigestRequiredLabelRule:
    message: str

    def check(self, item: RegionalMetricDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricDigestArchivedGuardRule:
    limit: float

    def check(self, item: RegionalMetricDigest) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalMetricDigestCodePrefixRule:
    prefix: str

    def check(self, item: RegionalMetricDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalMetricDigestAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricDigest) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RegionalMetricDigestLabelLengthRule:
    max_length: int

    def check(self, item: RegionalMetricDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricDigestCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMetricDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricDigestValidator:
    """Runs every rule of a regional metric digest."""

    rules: list[RegionalMetricDigestRule]

    def validate(self, item: RegionalMetricDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMetricDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_digest_validator() -> RegionalMetricDigestValidator:
    return RegionalMetricDigestValidator(
        rules=[RegionalMetricDigestRequiredLabelRule(message="regional metric digest needs an entry"), RegionalMetricDigestArchivedGuardRule(limit=6.1), RegionalMetricDigestCodePrefixRule(prefix="OPS"), RegionalMetricDigestAmountRangeRule(min=3.6, max=4858.6), RegionalMetricDigestLabelLengthRule(max_length=1000), RegionalMetricDigestCodeLengthRule(max_length=86400)],
    )


class RegionalMetricDigestStore(Protocol):
    """Keeps regional metric digests by code."""

    def find(self, code: str) -> RegionalMetricDigest | None: ...

    def save(self, item: RegionalMetricDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMetricDigest]: ...


@dataclass
class MemoryRegionalMetricDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMetricDigest]
    order: list[str]

    def find(self, code: str) -> RegionalMetricDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMetricDigest) -> None:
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

    def list(self) -> list[RegionalMetricDigest]:
        out: list[RegionalMetricDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_metric_digest_store() -> RegionalMetricDigestStore:
    return MemoryRegionalMetricDigestStore(items={}, order=[])


@dataclass
class CachedRegionalMetricDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMetricDigestStore
    entries: dict[str, RegionalMetricDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMetricDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMetricDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMetricDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMetricDigest]:
        return self.inner.list()


def new_cached_regional_metric_digest_store(
    inner: MemoryRegionalMetricDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalMetricDigestStore:
    return CachedRegionalMetricDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMetricDigestQuery:
    """Selects regional metric digests. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMetricDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMetricDigest]) -> list[RegionalMetricDigest]:
        matched: list[RegionalMetricDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_metric_digests(
    store: RegionalMetricDigestStore,
    query: RegionalMetricDigestQuery,
) -> list[RegionalMetricDigest]:
    return query.apply(store.list())


class RegionalMetricDigestAdjuster(Protocol):
    """One step of the regional metric digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricDigest, value: float) -> float: ...


@dataclass
class LabelRegionalMetricDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalMetricDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalMetricDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMetricDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalMetricDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMetricDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalMetricDigestEngine:
    """Runs the regional metric digest steps in order and keeps a trace of each."""

    steps: list[RegionalMetricDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalMetricDigest) -> float:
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

    def evaluate_all(self, items: list[RegionalMetricDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_metric_digest_engine(flags: Registry) -> RegionalMetricDigestEngine:
    return RegionalMetricDigestEngine(
        steps=[LabelRegionalMetricDigestAdjuster(factors={"south": 1.17}), TieredRegionalMetricDigestAdjuster(bounds=[1124.0, 9675.0], rates=[1.02, 0.99]), FlaggedRegionalMetricDigestAdjuster(flags=flags, flag="regional-metric-digest-weighted", percent=2.6)],
        trace=[],
        floor=2.9,
        ceiling=59439.2,
    )


def probe_regional_metric_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-metric-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_metric_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96446.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96446.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_metric_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
