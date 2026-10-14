"""Domain policies: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_digest import TagPolicyDigest
from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_forecast import (
    normalize_tag_policy_forecast_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainPolicyStatus(StrEnum):
    """Where a domain policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainPolicy:
    """The record of a domain policy and its current status."""

    code: str
    label: str
    cost: float
    batch_size: int
    amount: float
    rate: float
    name: str
    contact_email: str
    partition: str
    duration_minutes: int
    maximum: float
    status: DomainPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainPolicyStatus) -> bool:
        match self.status:
            case DomainPolicyStatus.PLANNED:
                match next_:
                    case DomainPolicyStatus.IN_PROGRESS | DomainPolicyStatus.COMPLETED:
                        return True
                return False
            case DomainPolicyStatus.SCHEDULED:
                return next_ == DomainPolicyStatus.IN_PROGRESS
            case DomainPolicyStatus.IN_PROGRESS:
                return next_ == DomainPolicyStatus.COMPLETED or next_ == DomainPolicyStatus.CANCELLED
            case DomainPolicyStatus.COMPLETED:
                return next_ == DomainPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: DomainPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.amount * float(self.duration_minutes), 2)

    def copy(self) -> DomainPolicy:
        return DomainPolicy(
            code=self.code,
            label=self.label,
            cost=self.cost,
            batch_size=self.batch_size,
            amount=self.amount,
            rate=self.rate,
            name=self.name,
            contact_email=self.contact_email,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_policy(code: str, label: str) -> DomainPolicy:
    """Starts a domain policy in status planned."""
    return DomainPolicy(
        code=code,
        label=label,
        cost=0.0,
        batch_size=0,
        amount=0.0,
        rate=0.0,
        name="",
        contact_email="",
        partition="",
        duration_minutes=0,
        maximum=0.0,
        status=DomainPolicyStatus.PLANNED,
    )


class DomainPolicyRule(Protocol):
    """A rule a domain policy must pass. Check returns its problems, or none."""

    def check(self, item: DomainPolicy) -> list[str]: ...


@dataclass
class DomainPolicyRequiredContactEmailRule:
    message: str

    def check(self, item: DomainPolicy) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainPolicyCostRangeRule:
    min: float
    max: float

    def check(self, item: DomainPolicy) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class DomainPolicyContactEmailLengthRule:
    max_length: int

    def check(self, item: DomainPolicy) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainPolicyRequiredCodeRule:
    message: str

    def check(self, item: DomainPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainPolicyValidator:
    """Runs every rule of a domain policy."""

    rules: list[DomainPolicyRule]

    def validate(self, item: DomainPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_policy_validator() -> DomainPolicyValidator:
    return DomainPolicyValidator(
        rules=[DomainPolicyRequiredContactEmailRule(message="domain policy needs a value"), DomainPolicyCostRangeRule(min=4.8, max=2603.5), DomainPolicyContactEmailLengthRule(max_length=255), DomainPolicyRequiredCodeRule(message="domain policy needs a value")],
    )


class DomainPolicyStore(Protocol):
    """Keeps domain policies by code."""

    def find(self, code: str) -> DomainPolicy | None: ...

    def save(self, item: DomainPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainPolicy]: ...


@dataclass
class MemoryDomainPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainPolicy]
    order: list[str]

    def find(self, code: str) -> DomainPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainPolicy) -> None:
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

    def list(self) -> list[DomainPolicy]:
        out: list[DomainPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_policy_store() -> DomainPolicyStore:
    return MemoryDomainPolicyStore(items={}, order=[])


@dataclass
class CachedDomainPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainPolicyStore
    entries: dict[str, DomainPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainPolicy]:
        return self.inner.list()


def new_cached_domain_policy_store(inner: MemoryDomainPolicyStore, ttl: int, clock: Clock) -> DomainPolicyStore:
    return CachedDomainPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainPolicyQuery:
    """Selects domain policies. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainPolicy]) -> list[DomainPolicy]:
        matched: list[DomainPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_policies(store: DomainPolicyStore, query: DomainPolicyQuery) -> list[DomainPolicy]:
    return query.apply(store.list())


class DomainPolicyFactor(Protocol):
    """One step of the domain policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainPolicy, value: float) -> float: ...


@dataclass
class DomainPolicyBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: DomainPolicy, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class RoundingDomainPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDomainPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDomainPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainPolicyEngine:
    """Runs the domain policy steps in order and keeps a trace of each."""

    steps: list[DomainPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainPolicy) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_policy_engine() -> DomainPolicyEngine:
    return DomainPolicyEngine(
        steps=[DomainPolicyBatchSizeOffsetAdjuster(weight=0.44), RoundingDomainPolicyAdjuster(step=0.05), TieredDomainPolicyAdjuster(bounds=[194.0, 4463.0, 5656.0, 6708.0], rates=[1.07, 0.93, 0.94, 1.04]), MinimumDomainPolicyAdjuster(minimum=35.0)],
        trace=[],
        floor=4.2,
        ceiling=56316.9,
    )


@dataclass
class DomainPolicyReport:
    """Totals of domain policies by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_domain_policy_report(title: str, items: list[DomainPolicy], clock: Clock) -> DomainPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return DomainPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_domain_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_domain_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tag_policy_digests_for_policy(items: list[TagPolicyDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_domain_policies_from_digest(items: list[TagPolicyDigest]) -> list[DomainPolicy]:
    out: list[DomainPolicy] = []
    for item in items:
        derived = new_domain_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_domain_policy(item: DomainPolicy) -> str:
    return normalize_tag_policy_forecast_code(item.code)
