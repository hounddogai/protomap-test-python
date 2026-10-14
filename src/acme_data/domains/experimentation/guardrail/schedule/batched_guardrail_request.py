"""Batched guardrail requests: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.bundle.metric_audit import MetricAudit
from acme_data.domains.experimentation.metric.bundle.seasonal_metric_mapping import (
    normalize_seasonal_metric_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedGuardrailRequestStatus(StrEnum):
    """Where a batched guardrail request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedGuardrailRequest:
    """The record of a batched guardrail request and its current status."""

    code: str
    title: str
    ends_at: int
    reviewer: str
    updated_at: int
    floor_value: float
    status: BatchedGuardrailRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGuardrailRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedGuardrailRequestStatus) -> bool:
        match self.status:
            case BatchedGuardrailRequestStatus.OPEN:
                match next_:
                    case BatchedGuardrailRequestStatus.REOPENED | BatchedGuardrailRequestStatus.ARCHIVED:
                        return True
                return False
            case BatchedGuardrailRequestStatus.IN_REVIEW:
                match next_:
                    case BatchedGuardrailRequestStatus.ARCHIVED:
                        return True
                return False
            case BatchedGuardrailRequestStatus.RESOLVED:
                match next_:
                    case BatchedGuardrailRequestStatus.REOPENED | BatchedGuardrailRequestStatus.ARCHIVED:
                        return True
                return False
            case BatchedGuardrailRequestStatus.REOPENED:
                match next_:
                    case BatchedGuardrailRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedGuardrailRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched guardrail request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'batched guardrail request'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) - self.floor_value, 2)

    def copy(self) -> BatchedGuardrailRequest:
        return BatchedGuardrailRequest(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_guardrail_request(code: str, title: str) -> BatchedGuardrailRequest:
    """Starts a batched guardrail request in status open."""
    return BatchedGuardrailRequest(
        code=code,
        title=title,
        ends_at=0,
        reviewer="",
        updated_at=0,
        floor_value=0.0,
        status=BatchedGuardrailRequestStatus.OPEN,
    )


class BatchedGuardrailRequestStore(Protocol):
    """Keeps batched guardrail requests by code."""

    def find(self, code: str) -> BatchedGuardrailRequest | None: ...

    def save(self, item: BatchedGuardrailRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedGuardrailRequest]: ...


@dataclass
class MemoryBatchedGuardrailRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedGuardrailRequest]
    order: list[str]

    def find(self, code: str) -> BatchedGuardrailRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedGuardrailRequest) -> None:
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

    def list(self) -> list[BatchedGuardrailRequest]:
        out: list[BatchedGuardrailRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_guardrail_request_store() -> BatchedGuardrailRequestStore:
    return MemoryBatchedGuardrailRequestStore(items={}, order=[])


@dataclass
class CachedBatchedGuardrailRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedGuardrailRequestStore
    entries: dict[str, BatchedGuardrailRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedGuardrailRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedGuardrailRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedGuardrailRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedGuardrailRequest]:
        return self.inner.list()


def new_cached_batched_guardrail_request_store(
    inner: MemoryBatchedGuardrailRequestStore,
    ttl: int,
    clock: Clock,
) -> BatchedGuardrailRequestStore:
    return CachedBatchedGuardrailRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedGuardrailRequestQuery:
    """Selects batched guardrail requests. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedGuardrailRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedGuardrailRequest]) -> list[BatchedGuardrailRequest]:
        matched: list[BatchedGuardrailRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_guardrail_requests(
    store: BatchedGuardrailRequestStore,
    query: BatchedGuardrailRequestQuery,
) -> list[BatchedGuardrailRequest]:
    return query.apply(store.list())


@dataclass
class BatchedGuardrailRequestReport:
    """Totals of batched guardrail requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_batched_guardrail_request_report(
    title: str,
    items: list[BatchedGuardrailRequest],
    clock: Clock,
) -> BatchedGuardrailRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedGuardrailRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_guardrail_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-guardrail-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_guardrail_request_code(code: str) -> str:
    """Puts a batched guardrail request code in its canonical BGR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BGR-"):
        return clean
    return f"BGR-{clean.replace(' ', '-')}"


def batched_guardrail_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_batched_guardrail_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_metric_audits_for_request(items: list[MetricAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_batched_guardrail_requests_from_audit(items: list[MetricAudit]) -> list[BatchedGuardrailRequest]:
    out: list[BatchedGuardrailRequest] = []
    for item in items:
        derived = new_batched_guardrail_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_batched_guardrail_request(item: BatchedGuardrailRequest) -> str:
    return normalize_seasonal_metric_mapping_code(item.code)
