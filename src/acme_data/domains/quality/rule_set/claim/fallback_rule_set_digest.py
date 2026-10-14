"""Fallback rule set digests: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.baseline.rolling_check_run_baseline import (
    RollingCheckRunBaseline,
    rolling_check_run_baseline_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackRuleSetDigestStatus(StrEnum):
    """Where a fallback rule set digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackRuleSetDigest:
    """The record of a fallback rule set digest and its current status."""

    code: str
    label: str
    schema_version: int
    feature_name: str
    reviewer: str
    budget: float
    priority: int
    sample_rate: float
    maximum: float
    segment: str
    status: FallbackRuleSetDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetDigestStatus) -> bool:
        match self.status:
            case FallbackRuleSetDigestStatus.PLANNED:
                match next_:
                    case FallbackRuleSetDigestStatus.CANCELLED:
                        return True
                return False
            case FallbackRuleSetDigestStatus.SCHEDULED:
                return next_ == FallbackRuleSetDigestStatus.IN_PROGRESS or next_ == FallbackRuleSetDigestStatus.COMPLETED
            case FallbackRuleSetDigestStatus.IN_PROGRESS:
                match next_:
                    case FallbackRuleSetDigestStatus.COMPLETED | FallbackRuleSetDigestStatus.CANCELLED:
                        return True
                return False
            case FallbackRuleSetDigestStatus.COMPLETED:
                match next_:
                    case FallbackRuleSetDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRuleSetDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.sample_rate * self.maximum, 2)

    def copy(self) -> FallbackRuleSetDigest:
        return FallbackRuleSetDigest(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            budget=self.budget,
            priority=self.priority,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_rule_set_digest(code: str, label: str) -> FallbackRuleSetDigest:
    """Starts a fallback rule set digest in status planned."""
    return FallbackRuleSetDigest(
        code=code,
        label=label,
        schema_version=0,
        feature_name="",
        reviewer="",
        budget=0.0,
        priority=0,
        sample_rate=0.0,
        maximum=0.0,
        segment="",
        status=FallbackRuleSetDigestStatus.PLANNED,
    )


class FallbackRuleSetDigestRule(Protocol):
    """A rule a fallback rule set digest must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRuleSetDigest) -> list[str]: ...


@dataclass
class FallbackRuleSetDigestRequiredCodeRule:
    message: str

    def check(self, item: FallbackRuleSetDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetDigestPriorityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRuleSetDigest) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class FallbackRuleSetDigestReviewerLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetDigest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetDigestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackRuleSetDigest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRuleSetDigestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRuleSetDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRuleSetDigestRequiredReviewerRule:
    message: str

    def check(self, item: FallbackRuleSetDigest) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRuleSetDigestValidator:
    """Runs every rule of a fallback rule set digest."""

    rules: list[FallbackRuleSetDigestRule]

    def validate(self, item: FallbackRuleSetDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRuleSetDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRuleSetDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rule_set_digest_validator() -> FallbackRuleSetDigestValidator:
    return FallbackRuleSetDigestValidator(
        rules=[FallbackRuleSetDigestRequiredCodeRule(message="fallback rule set digest needs a value"), FallbackRuleSetDigestPriorityRangeRule(min=1000, max=1000), FallbackRuleSetDigestReviewerLengthRule(max_length=255), FallbackRuleSetDigestSampleRateRangeRule(min=3.6, max=2786.6), FallbackRuleSetDigestCodePrefixRule(prefix="Q"), FallbackRuleSetDigestRequiredReviewerRule(message="fallback rule set digest needs an entry")],
    )


class FallbackRuleSetDigestStore(Protocol):
    """Keeps fallback rule set digests by code."""

    def find(self, code: str) -> FallbackRuleSetDigest | None: ...

    def save(self, item: FallbackRuleSetDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRuleSetDigest]: ...


@dataclass
class MemoryFallbackRuleSetDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRuleSetDigest]
    order: list[str]

    def find(self, code: str) -> FallbackRuleSetDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRuleSetDigest) -> None:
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

    def list(self) -> list[FallbackRuleSetDigest]:
        out: list[FallbackRuleSetDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rule_set_digest_store() -> FallbackRuleSetDigestStore:
    return MemoryFallbackRuleSetDigestStore(items={}, order=[])


@dataclass
class CachedFallbackRuleSetDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRuleSetDigestStore
    entries: dict[str, FallbackRuleSetDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRuleSetDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRuleSetDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRuleSetDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRuleSetDigest]:
        return self.inner.list()


def new_cached_fallback_rule_set_digest_store(
    inner: MemoryFallbackRuleSetDigestStore,
    ttl: int,
    clock: Clock,
) -> FallbackRuleSetDigestStore:
    return CachedFallbackRuleSetDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRuleSetDigestQuery:
    """Selects fallback rule set digests. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRuleSetDigest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRuleSetDigest]) -> list[FallbackRuleSetDigest]:
        matched: list[FallbackRuleSetDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rule_set_digests(
    store: FallbackRuleSetDigestStore,
    query: FallbackRuleSetDigestQuery,
) -> list[FallbackRuleSetDigest]:
    return query.apply(store.list())


def merge_fallback_rule_set_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_rule_set_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_fallback_rule_set_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-rule-set-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_check_run_baselines_for_digest(items: list[RollingCheckRunBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_fallback_rule_set_digests_from_baseline(
    items: list[RollingCheckRunBaseline],
) -> list[FallbackRuleSetDigest]:
    out: list[FallbackRuleSetDigest] = []
    for item in items:
        derived = new_fallback_rule_set_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_fallback_rule_set_digest(item: FallbackRuleSetDigest) -> float:
    return rolling_check_run_baseline_weight(3, True)
