"""Tiered evaluation bundles: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.quota.deployment_estimate import DeploymentEstimate
from acme_data.domains.mlops.deployment.quota.rolling_deployment_claim import rolling_deployment_claim_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredEvaluationBundleStatus(StrEnum):
    """Where a tiered evaluation bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredEvaluationBundle:
    """A tiered evaluation bundle as the evaluation team keeps it."""

    code: str
    label: str
    batch_size: int
    tags: list[str]
    segment: str
    bytes_scanned: int
    job_id: str
    drift: float
    attempts: int
    expires_at: int
    currency: str
    status: TieredEvaluationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredEvaluationBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredEvaluationBundleStatus) -> bool:
        match self.status:
            case TieredEvaluationBundleStatus.OPEN:
                match next_:
                    case TieredEvaluationBundleStatus.IN_REVIEW | TieredEvaluationBundleStatus.RESOLVED:
                        return True
                return False
            case TieredEvaluationBundleStatus.IN_REVIEW:
                return next_ == TieredEvaluationBundleStatus.REOPENED
            case TieredEvaluationBundleStatus.RESOLVED:
                return next_ == TieredEvaluationBundleStatus.REOPENED
            case TieredEvaluationBundleStatus.REOPENED:
                return next_ == TieredEvaluationBundleStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredEvaluationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered evaluation bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered evaluation bundle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(self.drift + float(self.bytes_scanned), 2)

    def copy(self) -> TieredEvaluationBundle:
        return TieredEvaluationBundle(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            tags=self.tags,
            segment=self.segment,
            bytes_scanned=self.bytes_scanned,
            job_id=self.job_id,
            drift=self.drift,
            attempts=self.attempts,
            expires_at=self.expires_at,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_evaluation_bundle(code: str, label: str) -> TieredEvaluationBundle:
    """Starts a tiered evaluation bundle in status open."""
    return TieredEvaluationBundle(
        code=code,
        label=label,
        batch_size=0,
        tags=[],
        segment="",
        bytes_scanned=0,
        job_id="",
        drift=0.0,
        attempts=0,
        expires_at=0,
        currency="",
        status=TieredEvaluationBundleStatus.OPEN,
    )


class TieredEvaluationBundleRule(Protocol):
    """A rule a tiered evaluation bundle must pass. Check returns its problems, or none."""

    def check(self, item: TieredEvaluationBundle) -> list[str]: ...


@dataclass
class TieredEvaluationBundleRequiredCodeRule:
    message: str

    def check(self, item: TieredEvaluationBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationBundleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TieredEvaluationBundle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TieredEvaluationBundleJobIdLengthRule:
    max_length: int

    def check(self, item: TieredEvaluationBundle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredEvaluationBundleRequiredJobIdRule:
    message: str

    def check(self, item: TieredEvaluationBundle) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationBundleValidator:
    """Runs every rule of a tiered evaluation bundle."""

    rules: list[TieredEvaluationBundleRule]

    def validate(self, item: TieredEvaluationBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredEvaluationBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredEvaluationBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_evaluation_bundle_validator() -> TieredEvaluationBundleValidator:
    return TieredEvaluationBundleValidator(
        rules=[TieredEvaluationBundleRequiredCodeRule(message="tiered evaluation bundle needs a value"), TieredEvaluationBundleTagsLimitRule(max_count=32, banned=["capped", "tiered"]), TieredEvaluationBundleJobIdLengthRule(max_length=64), TieredEvaluationBundleRequiredJobIdRule(message="tiered evaluation bundle needs a value")],
    )


class TieredEvaluationBundleStore(Protocol):
    """Keeps tiered evaluation bundles by code."""

    def find(self, code: str) -> TieredEvaluationBundle | None: ...

    def save(self, item: TieredEvaluationBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredEvaluationBundle]: ...


@dataclass
class MemoryTieredEvaluationBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredEvaluationBundle]
    order: list[str]

    def find(self, code: str) -> TieredEvaluationBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredEvaluationBundle) -> None:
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

    def list(self) -> list[TieredEvaluationBundle]:
        out: list[TieredEvaluationBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_evaluation_bundle_store() -> TieredEvaluationBundleStore:
    return MemoryTieredEvaluationBundleStore(items={}, order=[])


@dataclass
class CachedTieredEvaluationBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredEvaluationBundleStore
    entries: dict[str, TieredEvaluationBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredEvaluationBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredEvaluationBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredEvaluationBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredEvaluationBundle]:
        return self.inner.list()


def new_cached_tiered_evaluation_bundle_store(
    inner: MemoryTieredEvaluationBundleStore,
    ttl: int,
    clock: Clock,
) -> TieredEvaluationBundleStore:
    return CachedTieredEvaluationBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredEvaluationBundleQuery:
    """Selects tiered evaluation bundles. Empty fields match all."""

    segment: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredEvaluationBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredEvaluationBundle]) -> list[TieredEvaluationBundle]:
        matched: list[TieredEvaluationBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_evaluation_bundles(
    store: TieredEvaluationBundleStore,
    query: TieredEvaluationBundleQuery,
) -> list[TieredEvaluationBundle]:
    return query.apply(store.list())


@dataclass
class TieredEvaluationBundleView:
    """How screens and exports show a tiered evaluation bundle."""

    code_text: str
    label: str
    batch_size: str
    segment: str
    bytes_scanned: str
    job_id: str
    drift: str
    attempts: str
    expires_at: str
    currency_text: str
    status_label: str


def to_tiered_evaluation_bundle_view(item: TieredEvaluationBundle) -> TieredEvaluationBundleView:
    return TieredEvaluationBundleView(
        code_text=item.code,
        label=item.label,
        batch_size=str(item.batch_size),
        segment=item.segment,
        bytes_scanned=str(item.bytes_scanned),
        job_id=item.job_id,
        drift=format(item.drift, ".2f"),
        attempts=str(item.attempts),
        expires_at=str(item.expires_at),
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_evaluation_bundle_views(items: list[TieredEvaluationBundle]) -> list[TieredEvaluationBundleView]:
    views: list[TieredEvaluationBundleView] = []
    for item in items:
        views.append(to_tiered_evaluation_bundle_view(item))
    return views


def sum_tiered_evaluation_bundle_view(view: TieredEvaluationBundleView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_drift = float(view.drift)
    return float(parsed_batch_size) + float(parsed_bytes_scanned) + parsed_drift


@dataclass
class TieredEvaluationBundleDesk:
    """Moves tiered evaluation bundles through their life cycle and keeps a journal of what it did."""

    store: TieredEvaluationBundleStore
    validator: TieredEvaluationBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered evaluation bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredEvaluationBundleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered evaluation bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredEvaluationBundleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_evaluation_bundle_desk(
    store: TieredEvaluationBundleStore,
    clock: Clock,
) -> TieredEvaluationBundleDesk:
    return TieredEvaluationBundleDesk(
        store=store,
        validator=default_tiered_evaluation_bundle_validator(),
        clock=clock,
        journal=[],
    )


def tiered_evaluation_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_tiered_evaluation_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_evaluation_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-evaluation-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_tiered_evaluation_bundle(score: float) -> str:
    """Names the band a tiered evaluation bundle score falls in."""
    if score < 65.3:
        return "ok"
    if score < 94.6:
        return "critical"
    return "minimal"


def summarize_deployment_estimates_for_bundle(items: list[DeploymentEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_tiered_evaluation_bundles_from_estimate(items: list[DeploymentEstimate]) -> list[TieredEvaluationBundle]:
    out: list[TieredEvaluationBundle] = []
    for item in items:
        derived = new_tiered_evaluation_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_tiered_evaluation_bundle(item: TieredEvaluationBundle) -> float:
    return rolling_deployment_claim_weight(5, True)
