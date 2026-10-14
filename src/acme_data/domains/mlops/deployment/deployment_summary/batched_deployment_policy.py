"""Batched deployment policies: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedDeploymentPolicyStatus(StrEnum):
    """Where a batched deployment policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedDeploymentPolicy:
    """The record of a batched deployment policy and its current status."""

    code: str
    title: str
    model_id: str
    retries: int
    score: float
    source: str
    created_at: int
    archived: bool
    revision: int
    null_ratio: float
    status: BatchedDeploymentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeploymentPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeploymentPolicyStatus) -> bool:
        match self.status:
            case BatchedDeploymentPolicyStatus.NEW:
                match next_:
                    case BatchedDeploymentPolicyStatus.QUEUED:
                        return True
                return False
            case BatchedDeploymentPolicyStatus.QUEUED:
                match next_:
                    case BatchedDeploymentPolicyStatus.DONE | BatchedDeploymentPolicyStatus.FAILED:
                        return True
                return False
            case BatchedDeploymentPolicyStatus.RUNNING:
                return next_ == BatchedDeploymentPolicyStatus.DONE or next_ == BatchedDeploymentPolicyStatus.FAILED
            case BatchedDeploymentPolicyStatus.DONE:
                return next_ == BatchedDeploymentPolicyStatus.FAILED
        return False

    def move_to(self, next_: BatchedDeploymentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched deployment policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.created_at) - float(self.revision), 2)

    def copy(self) -> BatchedDeploymentPolicy:
        return BatchedDeploymentPolicy(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            retries=self.retries,
            score=self.score,
            source=self.source,
            created_at=self.created_at,
            archived=self.archived,
            revision=self.revision,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_deployment_policy(code: str, title: str) -> BatchedDeploymentPolicy:
    """Starts a batched deployment policy in status new."""
    return BatchedDeploymentPolicy(
        code=code,
        title=title,
        model_id="",
        retries=0,
        score=0.0,
        source="",
        created_at=0,
        archived=False,
        revision=0,
        null_ratio=0.0,
        status=BatchedDeploymentPolicyStatus.NEW,
    )


class BatchedDeploymentPolicyRule(Protocol):
    """A rule a batched deployment policy must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDeploymentPolicy) -> list[str]: ...


@dataclass
class BatchedDeploymentPolicyCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDeploymentPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDeploymentPolicyRequiredModelIdRule:
    message: str

    def check(self, item: BatchedDeploymentPolicy) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentPolicyCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedDeploymentPolicy) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class BatchedDeploymentPolicyScoreRangeRule:
    min: float
    max: float

    def check(self, item: BatchedDeploymentPolicy) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class BatchedDeploymentPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedDeploymentPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class BatchedDeploymentPolicyRequiredSourceRule:
    message: str

    def check(self, item: BatchedDeploymentPolicy) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentPolicyValidator:
    """Runs every rule of a batched deployment policy."""

    rules: list[BatchedDeploymentPolicyRule]

    def validate(self, item: BatchedDeploymentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDeploymentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDeploymentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_deployment_policy_validator() -> BatchedDeploymentPolicyValidator:
    return BatchedDeploymentPolicyValidator(
        rules=[BatchedDeploymentPolicyCodePrefixRule(prefix="OPS"), BatchedDeploymentPolicyRequiredModelIdRule(message="batched deployment policy needs this field"), BatchedDeploymentPolicyCreatedAtRangeRule(min=32, max=3600), BatchedDeploymentPolicyScoreRangeRule(min=1.8, max=328.1), BatchedDeploymentPolicyAllowedCodeRule(allowed=["seasonal", "batched", "seasonal"]), BatchedDeploymentPolicyRequiredSourceRule(message="batched deployment policy needs this field")],
    )


class BatchedDeploymentPolicyStore(Protocol):
    """Keeps batched deployment policies by code."""

    def find(self, code: str) -> BatchedDeploymentPolicy | None: ...

    def save(self, item: BatchedDeploymentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDeploymentPolicy]: ...


@dataclass
class MemoryBatchedDeploymentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDeploymentPolicy]
    order: list[str]

    def find(self, code: str) -> BatchedDeploymentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDeploymentPolicy) -> None:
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

    def list(self) -> list[BatchedDeploymentPolicy]:
        out: list[BatchedDeploymentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_deployment_policy_store() -> BatchedDeploymentPolicyStore:
    return MemoryBatchedDeploymentPolicyStore(items={}, order=[])


@dataclass
class CachedBatchedDeploymentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDeploymentPolicyStore
    entries: dict[str, BatchedDeploymentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDeploymentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDeploymentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDeploymentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDeploymentPolicy]:
        return self.inner.list()


def new_cached_batched_deployment_policy_store(
    inner: MemoryBatchedDeploymentPolicyStore,
    ttl: int,
    clock: Clock,
) -> BatchedDeploymentPolicyStore:
    return CachedBatchedDeploymentPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDeploymentPolicyQuery:
    """Selects batched deployment policies. Empty fields match all."""

    source: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDeploymentPolicy) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDeploymentPolicy]) -> list[BatchedDeploymentPolicy]:
        matched: list[BatchedDeploymentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_deployment_policies(
    store: BatchedDeploymentPolicyStore,
    query: BatchedDeploymentPolicyQuery,
) -> list[BatchedDeploymentPolicy]:
    return query.apply(store.list())


@dataclass
class BatchedDeploymentPolicyReport:
    """Totals of batched deployment policies by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_batched_deployment_policy_report(
    title: str,
    items: list[BatchedDeploymentPolicy],
    clock: Clock,
) -> BatchedDeploymentPolicyReport:
    groups: dict[str, list[BatchedDeploymentPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedDeploymentPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return BatchedDeploymentPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedDeploymentPolicyDesk:
    """Moves batched deployment policies through their life cycle and keeps a journal of what it did."""

    store: BatchedDeploymentPolicyStore
    validator: BatchedDeploymentPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDeploymentPolicyStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched deployment policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDeploymentPolicyStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_deployment_policy_desk(
    store: BatchedDeploymentPolicyStore,
    clock: Clock,
) -> BatchedDeploymentPolicyDesk:
    return BatchedDeploymentPolicyDesk(
        store=store,
        validator=default_batched_deployment_policy_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_deployment_policy_code(code: str) -> str:
    """Puts a batched deployment policy code in its canonical BDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDP-"):
        return clean
    return f"BDP-{clean.replace(' ', '-')}"


def batched_deployment_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_batched_deployment_policy(score: float) -> str:
    """Names the band a batched deployment policy score falls in."""
    if score < 23.2:
        return "watch"
    if score < 26.1:
        return "critical"
    if score < 91.2:
        return "high"
    if score < 92.2:
        return "elevated"
    return "low"
