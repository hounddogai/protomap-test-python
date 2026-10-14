"""Weighted guardrail quotas: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.profile.batched_metric_policy import (
    BatchedMetricPolicy,
    batched_metric_policy_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedGuardrailQuotaStatus(StrEnum):
    """Where a weighted guardrail quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedGuardrailQuota:
    """The record of a weighted guardrail quota and its current status."""

    code: str
    title: str
    null_ratio: float
    unit: str
    phone: str
    version: int
    drift: float
    created_at: int
    batch_size: int
    channel: str
    attempts: int
    status: WeightedGuardrailQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailQuotaStatus) -> bool:
        match self.status:
            case WeightedGuardrailQuotaStatus.IDLE:
                match next_:
                    case WeightedGuardrailQuotaStatus.READY | WeightedGuardrailQuotaStatus.DRAINING:
                        return True
                return False
            case WeightedGuardrailQuotaStatus.WARMING:
                return next_ == WeightedGuardrailQuotaStatus.READY
            case WeightedGuardrailQuotaStatus.READY:
                match next_:
                    case WeightedGuardrailQuotaStatus.DRAINING:
                        return True
                return False
            case WeightedGuardrailQuotaStatus.DRAINING:
                return next_ == WeightedGuardrailQuotaStatus.STOPPED
        return False

    def move_to(self, next_: WeightedGuardrailQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.created_at) + self.drift, 2)

    def copy(self) -> WeightedGuardrailQuota:
        return WeightedGuardrailQuota(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            unit=self.unit,
            phone=self.phone,
            version=self.version,
            drift=self.drift,
            created_at=self.created_at,
            batch_size=self.batch_size,
            channel=self.channel,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_guardrail_quota(code: str, title: str) -> WeightedGuardrailQuota:
    """Starts a weighted guardrail quota in status idle."""
    return WeightedGuardrailQuota(
        code=code,
        title=title,
        null_ratio=0.0,
        unit="",
        phone="",
        version=0,
        drift=0.0,
        created_at=0,
        batch_size=0,
        channel="",
        attempts=0,
        status=WeightedGuardrailQuotaStatus.IDLE,
    )


class WeightedGuardrailQuotaRule(Protocol):
    """A rule a weighted guardrail quota must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailQuota) -> list[str]: ...


@dataclass
class WeightedGuardrailQuotaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGuardrailQuota) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedGuardrailQuotaRequiredCodeRule:
    message: str

    def check(self, item: WeightedGuardrailQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailQuotaRequiredTitleRule:
    message: str

    def check(self, item: WeightedGuardrailQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailQuotaCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGuardrailQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGuardrailQuotaNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: WeightedGuardrailQuota) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class WeightedGuardrailQuotaValidator:
    """Runs every rule of a weighted guardrail quota."""

    rules: list[WeightedGuardrailQuotaRule]

    def validate(self, item: WeightedGuardrailQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGuardrailQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_quota_validator() -> WeightedGuardrailQuotaValidator:
    return WeightedGuardrailQuotaValidator(
        rules=[WeightedGuardrailQuotaVersionRangeRule(min=16, max=80), WeightedGuardrailQuotaRequiredCodeRule(message="weighted guardrail quota needs an entry"), WeightedGuardrailQuotaRequiredTitleRule(message="weighted guardrail quota needs an entry"), WeightedGuardrailQuotaCodePrefixRule(prefix="ACM"), WeightedGuardrailQuotaNullRatioRangeRule(min=6.2, max=4938.0)],
    )


class WeightedGuardrailQuotaStore(Protocol):
    """Keeps weighted guardrail quotas by code."""

    def find(self, code: str) -> WeightedGuardrailQuota | None: ...

    def save(self, item: WeightedGuardrailQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailQuota]: ...


@dataclass
class MemoryWeightedGuardrailQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailQuota]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailQuota) -> None:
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

    def list(self) -> list[WeightedGuardrailQuota]:
        out: list[WeightedGuardrailQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_quota_store() -> WeightedGuardrailQuotaStore:
    return MemoryWeightedGuardrailQuotaStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailQuotaStore
    entries: dict[str, WeightedGuardrailQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailQuota]:
        return self.inner.list()


def new_cached_weighted_guardrail_quota_store(
    inner: MemoryWeightedGuardrailQuotaStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailQuotaStore:
    return CachedWeightedGuardrailQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailQuotaQuery:
    """Selects weighted guardrail quotas. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailQuota) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailQuota]) -> list[WeightedGuardrailQuota]:
        matched: list[WeightedGuardrailQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_quotas(
    store: WeightedGuardrailQuotaStore,
    query: WeightedGuardrailQuotaQuery,
) -> list[WeightedGuardrailQuota]:
    return query.apply(store.list())


@dataclass
class WeightedGuardrailQuotaReport:
    """Totals of weighted guardrail quotas by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_weighted_guardrail_quota_report(
    title: str,
    items: list[WeightedGuardrailQuota],
    clock: Clock,
) -> WeightedGuardrailQuotaReport:
    groups: dict[str, list[WeightedGuardrailQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedGuardrailQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return WeightedGuardrailQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedGuardrailQuotaWorkflow:
    """Moves weighted guardrail quotas through their life cycle and keeps a journal of what it did."""

    store: WeightedGuardrailQuotaStore
    validator: WeightedGuardrailQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedGuardrailQuotaStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedGuardrailQuotaStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_guardrail_quota_workflow(
    store: WeightedGuardrailQuotaStore,
    clock: Clock,
) -> WeightedGuardrailQuotaWorkflow:
    return WeightedGuardrailQuotaWorkflow(
        store=store,
        validator=default_weighted_guardrail_quota_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_guardrail_quota(score: float) -> str:
    """Names the band a weighted guardrail quota score falls in."""
    if score < 34.2:
        return "medium"
    if score < 44.3:
        return "elevated"
    if score < 62.6:
        return "ok"
    return "watch"


def probe_weighted_guardrail_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-guardrail-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_guardrail_quota_code(code: str) -> str:
    """Puts a weighted guardrail quota code in its canonical WGQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WGQ-"):
        return clean
    return f"WGQ-{clean.replace(' ', '-')}"


def weighted_guardrail_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_batched_metric_policies_for_quota(items: list[BatchedMetricPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_weighted_guardrail_quotas_from_policy(items: list[BatchedMetricPolicy]) -> list[WeightedGuardrailQuota]:
    out: list[WeightedGuardrailQuota] = []
    for item in items:
        derived = new_weighted_guardrail_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_weighted_guardrail_quota_extra(item: WeightedGuardrailQuota) -> str:
    return batched_metric_policy_bucket(item.effective_exposure())
