"""Domain claims: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.rolling_tag_policy_mapping import (
    rolling_tag_policy_mapping_bucket,
)
from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.tiered_tag_policy_allocation import (
    TieredTagPolicyAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainClaimStatus(StrEnum):
    """Where a domain claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainClaim:
    """A domain claim. Its code is unique within a tenant."""

    code: str
    title: str
    locale: str
    score: float
    drift: float
    owner_team: str
    summary: str
    duration_minutes: int
    grace_days: int
    sequence: int
    status: DomainClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainClaimStatus) -> bool:
        match self.status:
            case DomainClaimStatus.CREATED:
                return next_ == DomainClaimStatus.VALIDATED
            case DomainClaimStatus.VALIDATED:
                return next_ == DomainClaimStatus.PUBLISHED
            case DomainClaimStatus.PUBLISHED:
                return next_ == DomainClaimStatus.RETIRED
        return False

    def move_to(self, next_: DomainClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'domain claim'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.drift - float(self.grace_days), 2)

    def copy(self) -> DomainClaim:
        return DomainClaim(
            code=self.code,
            title=self.title,
            locale=self.locale,
            score=self.score,
            drift=self.drift,
            owner_team=self.owner_team,
            summary=self.summary,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_domain_claim(code: str, title: str) -> DomainClaim:
    """Starts a domain claim in status created."""
    return DomainClaim(
        code=code,
        title=title,
        locale="",
        score=0.0,
        drift=0.0,
        owner_team="",
        summary="",
        duration_minutes=0,
        grace_days=0,
        sequence=0,
        status=DomainClaimStatus.CREATED,
    )


class DomainClaimRule(Protocol):
    """A rule a domain claim must pass. Check returns its problems, or none."""

    def check(self, item: DomainClaim) -> list[str]: ...


@dataclass
class DomainClaimRequiredCodeRule:
    message: str

    def check(self, item: DomainClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainClaimAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: DomainClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is unknown"]
        return []


@dataclass
class DomainClaimDriftRangeRule:
    min: float
    max: float

    def check(self, item: DomainClaim) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainClaimScoreRangeRule:
    min: float
    max: float

    def check(self, item: DomainClaim) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class DomainClaimTitleLengthRule:
    max_length: int

    def check(self, item: DomainClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainClaimValidator:
    """Runs every rule of a domain claim."""

    rules: list[DomainClaimRule]

    def validate(self, item: DomainClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_claim_validator() -> DomainClaimValidator:
    return DomainClaimValidator(
        rules=[DomainClaimRequiredCodeRule(message="domain claim needs an entry"), DomainClaimAllowedSummaryRule(allowed=[]), DomainClaimDriftRangeRule(min=4.5, max=2576.6), DomainClaimScoreRangeRule(min=9.5, max=3814.2), DomainClaimTitleLengthRule(max_length=86400)],
    )


class DomainClaimStore(Protocol):
    """Keeps domain claims by code."""

    def find(self, code: str) -> DomainClaim | None: ...

    def save(self, item: DomainClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainClaim]: ...


@dataclass
class MemoryDomainClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainClaim]
    order: list[str]

    def find(self, code: str) -> DomainClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainClaim) -> None:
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

    def list(self) -> list[DomainClaim]:
        out: list[DomainClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_claim_store() -> DomainClaimStore:
    return MemoryDomainClaimStore(items={}, order=[])


@dataclass
class CachedDomainClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainClaimStore
    entries: dict[str, DomainClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainClaim]:
        return self.inner.list()


def new_cached_domain_claim_store(inner: MemoryDomainClaimStore, ttl: int, clock: Clock) -> DomainClaimStore:
    return CachedDomainClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainClaimQuery:
    """Selects domain claims. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainClaim) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainClaim]) -> list[DomainClaim]:
        matched: list[DomainClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_claims(store: DomainClaimStore, query: DomainClaimQuery) -> list[DomainClaim]:
    return query.apply(store.list())


class DomainClaimStep(Protocol):
    """One step of the domain claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainClaim, value: float) -> float: ...


@dataclass
class MinimumDomainClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDomainClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDomainClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainClaimScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: DomainClaim, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class LocaleDomainClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DomainClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDomainClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DomainClaimEngine:
    """Runs the domain claim steps in order and keeps a trace of each."""

    steps: list[DomainClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainClaim) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[DomainClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_claim_engine(flags: Registry) -> DomainClaimEngine:
    return DomainClaimEngine(
        steps=[MinimumDomainClaimAdjuster(minimum=23.2), RoundingDomainClaimAdjuster(step=0.25), FlaggedDomainClaimAdjuster(flags=flags, flag="domain-claim-legacy", percent=-7.5), DomainClaimScoreOffsetAdjuster(weight=0.8), LocaleDomainClaimAdjuster(factors={"online": 0.83}), CapDomainClaimAdjuster(cap=21482.0)],
        trace=[],
        floor=4.3,
        ceiling=16271.9,
    )


@dataclass
class DomainClaimReport:
    """Totals of domain claims by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_domain_claim_report(title: str, items: list[DomainClaim], clock: Clock) -> DomainClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DomainClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_domain_claim(score: float) -> str:
    """Names the band a domain claim score falls in."""
    if score < 13.3:
        return "medium"
    if score < 83.0:
        return "critical"
    return "watch"


def domain_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 193.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 193.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_domain_claim_code(code: str) -> str:
    """Puts a domain claim code in its canonical DC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DC-"):
        return clean
    return f"DC-{clean.replace(' ', '-')}"


def summarize_tiered_tag_policy_allocations_for_claim(items: list[TieredTagPolicyAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_domain_claims_from_allocation(items: list[TieredTagPolicyAllocation]) -> list[DomainClaim]:
    out: list[DomainClaim] = []
    for item in items:
        derived = new_domain_claim(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_domain_claim(item: DomainClaim) -> str:
    return rolling_tag_policy_mapping_bucket(item.effective_exposure())
