"""Evaluation requests: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.notice.evaluation_notice import EvaluationNotice, classify_evaluation_notice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationRequestStatus(StrEnum):
    """Where a evaluation request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationRequest:
    """A evaluation request as the evaluation team keeps it."""

    code: str
    label: str
    row_count: int
    watermark: int
    reviewer: str
    status: EvaluationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationRequestStatus) -> bool:
        match self.status:
            case EvaluationRequestStatus.NEW:
                return next_ == EvaluationRequestStatus.QUEUED or next_ == EvaluationRequestStatus.DONE
            case EvaluationRequestStatus.QUEUED:
                return next_ == EvaluationRequestStatus.DONE or next_ == EvaluationRequestStatus.FAILED
            case EvaluationRequestStatus.RUNNING:
                match next_:
                    case EvaluationRequestStatus.DONE | EvaluationRequestStatus.FAILED:
                        return True
                return False
            case EvaluationRequestStatus.DONE:
                match next_:
                    case EvaluationRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.watermark) * float(self.row_count), 2)

    def copy(self) -> EvaluationRequest:
        return EvaluationRequest(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            watermark=self.watermark,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_evaluation_request(code: str, label: str) -> EvaluationRequest:
    """Starts a evaluation request in status new."""
    return EvaluationRequest(
        code=code,
        label=label,
        row_count=0,
        watermark=0,
        reviewer="",
        status=EvaluationRequestStatus.NEW,
    )


class EvaluationRequestStore(Protocol):
    """Keeps evaluation requests by code."""

    def find(self, code: str) -> EvaluationRequest | None: ...

    def save(self, item: EvaluationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationRequest]: ...


@dataclass
class MemoryEvaluationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationRequest]
    order: list[str]

    def find(self, code: str) -> EvaluationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationRequest) -> None:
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

    def list(self) -> list[EvaluationRequest]:
        out: list[EvaluationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_request_store() -> EvaluationRequestStore:
    return MemoryEvaluationRequestStore(items={}, order=[])


@dataclass
class CachedEvaluationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationRequestStore
    entries: dict[str, EvaluationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationRequest]:
        return self.inner.list()


def new_cached_evaluation_request_store(
    inner: MemoryEvaluationRequestStore,
    ttl: int,
    clock: Clock,
) -> EvaluationRequestStore:
    return CachedEvaluationRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationRequestQuery:
    """Selects evaluation requests. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationRequest]) -> list[EvaluationRequest]:
        matched: list[EvaluationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_requests(
    store: EvaluationRequestStore,
    query: EvaluationRequestQuery,
) -> list[EvaluationRequest]:
    return query.apply(store.list())


@dataclass
class EvaluationRequestReport:
    """Totals of evaluation requests by label."""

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


def build_evaluation_request_report(
    title: str,
    items: list[EvaluationRequest],
    clock: Clock,
) -> EvaluationRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68883.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68883.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_evaluation_request(score: float) -> str:
    """Names the band a evaluation request score falls in."""
    if score < 29.1:
        return "watch"
    if score < 64.3:
        return "minimal"
    if score < 78.8:
        return "ok"
    return "critical"


def summarize_evaluation_notices_for_request(items: list[EvaluationNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_evaluation_requests_from_notice(items: list[EvaluationNotice]) -> list[EvaluationRequest]:
    out: list[EvaluationRequest] = []
    for item in items:
        derived = new_evaluation_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_evaluation_request(item: EvaluationRequest) -> str:
    return classify_evaluation_notice(item.adjusted_volume())
