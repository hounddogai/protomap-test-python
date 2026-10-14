"""Shadow agreements: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.plan.default_deployment_claim import normalize_default_deployment_claim_code
from acme_data.domains.mlops.deployment.plan.deployment_ledger import DeploymentLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ShadowAgreementStatus(StrEnum):
    """Where a shadow agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ShadowAgreement:
    """A shadow agreement. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    accuracy: float
    drift: float
    sample_rate: float
    status: ShadowAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ShadowAgreementStatus) -> bool:
        match self.status:
            case ShadowAgreementStatus.OPEN:
                match next_:
                    case ShadowAgreementStatus.RESOLVED:
                        return True
                return False
            case ShadowAgreementStatus.IN_REVIEW:
                return next_ == ShadowAgreementStatus.REOPENED or next_ == ShadowAgreementStatus.ARCHIVED
            case ShadowAgreementStatus.RESOLVED:
                return next_ == ShadowAgreementStatus.REOPENED or next_ == ShadowAgreementStatus.ARCHIVED
            case ShadowAgreementStatus.REOPENED:
                match next_:
                    case ShadowAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.expires_at) - self.accuracy, 2)

    def copy(self) -> ShadowAgreement:
        return ShadowAgreement(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            accuracy=self.accuracy,
            drift=self.drift,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_shadow_agreement(code: str, title: str) -> ShadowAgreement:
    """Starts a shadow agreement in status open."""
    return ShadowAgreement(
        code=code,
        title=title,
        expires_at=0,
        accuracy=0.0,
        drift=0.0,
        sample_rate=0.0,
        status=ShadowAgreementStatus.OPEN,
    )


class ShadowAgreementRule(Protocol):
    """A rule a shadow agreement must pass. Check returns its problems, or none."""

    def check(self, item: ShadowAgreement) -> list[str]: ...


@dataclass
class ShadowAgreementSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ShadowAgreement) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ShadowAgreementTitleLengthRule:
    max_length: int

    def check(self, item: ShadowAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAgreementRequiredTitleRule:
    message: str

    def check(self, item: ShadowAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowAgreementExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ShadowAgreement) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ShadowAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ShadowAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowAgreementValidator:
    """Runs every rule of a shadow agreement."""

    rules: list[ShadowAgreementRule]

    def validate(self, item: ShadowAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_agreement_validator() -> ShadowAgreementValidator:
    return ShadowAgreementValidator(
        rules=[ShadowAgreementSampleRateRangeRule(min=1.4, max=3095.6), ShadowAgreementTitleLengthRule(max_length=16), ShadowAgreementRequiredTitleRule(message="shadow agreement needs this field"), ShadowAgreementExpiresAtRangeRule(min=3600, max=3600), ShadowAgreementCodeLengthRule(max_length=3600), ShadowAgreementCodePrefixRule(prefix="REF")],
    )


class ShadowAgreementStore(Protocol):
    """Keeps shadow agreements by code."""

    def find(self, code: str) -> ShadowAgreement | None: ...

    def save(self, item: ShadowAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowAgreement]: ...


@dataclass
class MemoryShadowAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowAgreement]
    order: list[str]

    def find(self, code: str) -> ShadowAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowAgreement) -> None:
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

    def list(self) -> list[ShadowAgreement]:
        out: list[ShadowAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_agreement_store() -> ShadowAgreementStore:
    return MemoryShadowAgreementStore(items={}, order=[])


@dataclass
class CachedShadowAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowAgreementStore
    entries: dict[str, ShadowAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowAgreement]:
        return self.inner.list()


def new_cached_shadow_agreement_store(
    inner: MemoryShadowAgreementStore,
    ttl: int,
    clock: Clock,
) -> ShadowAgreementStore:
    return CachedShadowAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowAgreementQuery:
    """Selects shadow agreements. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowAgreement]) -> list[ShadowAgreement]:
        matched: list[ShadowAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_agreements(store: ShadowAgreementStore, query: ShadowAgreementQuery) -> list[ShadowAgreement]:
    return query.apply(store.list())


class ShadowAgreementFactor(Protocol):
    """One step of the shadow agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowAgreement, value: float) -> float: ...


@dataclass
class FlaggedShadowAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentShadowAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowAgreementDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ShadowAgreement, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapShadowAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumShadowAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleShadowAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ShadowAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ShadowAgreementEngine:
    """Runs the shadow agreement steps in order and keeps a trace of each."""

    steps: list[ShadowAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowAgreement) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_agreement_engine(flags: Registry) -> ShadowAgreementEngine:
    return ShadowAgreementEngine(
        steps=[FlaggedShadowAgreementAdjuster(flags=flags, flag="shadow-agreement-legacy", percent=0.4), PercentShadowAgreementAdjuster(percent=18.6), ShadowAgreementDriftOffsetAdjuster(weight=1.7), CapShadowAgreementAdjuster(cap=42610.0), MinimumShadowAgreementAdjuster(minimum=49.0), TitleShadowAgreementAdjuster(factors={"north": 0.99})],
        trace=[],
        floor=0.6,
        ceiling=62535.8,
    )


def merge_shadow_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_shadow_agreement_code(code: str) -> str:
    """Puts a shadow agreement code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def probe_shadow_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_deployment_ledgers_for_agreement(items: list[DeploymentLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_shadow_agreements_from_ledger(items: list[DeploymentLedger]) -> list[ShadowAgreement]:
    out: list[ShadowAgreement] = []
    for item in items:
        derived = new_shadow_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_shadow_agreement(item: ShadowAgreement) -> str:
    return normalize_default_deployment_claim_code(item.code)
