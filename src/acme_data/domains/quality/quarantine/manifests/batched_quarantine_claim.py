"""Batched quarantine claims: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BatchedQuarantineClaimStatus(StrEnum):
    """Where a batched quarantine claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedQuarantineClaim:
    """A batched quarantine claim as the quarantine team keeps it."""

    code: str
    title: str
    summary: str
    model_id: str
    null_ratio: float
    status: BatchedQuarantineClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQuarantineClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedQuarantineClaimStatus) -> bool:
        match self.status:
            case BatchedQuarantineClaimStatus.REQUESTED:
                return next_ == BatchedQuarantineClaimStatus.GRANTED
            case BatchedQuarantineClaimStatus.GRANTED:
                match next_:
                    case BatchedQuarantineClaimStatus.REVOKED | BatchedQuarantineClaimStatus.EXPIRED:
                        return True
                return False
            case BatchedQuarantineClaimStatus.REVOKED:
                return next_ == BatchedQuarantineClaimStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedQuarantineClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched quarantine claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched quarantine claim'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> BatchedQuarantineClaim:
        return BatchedQuarantineClaim(
            code=self.code,
            title=self.title,
            summary=self.summary,
            model_id=self.model_id,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_quarantine_claim(code: str, title: str) -> BatchedQuarantineClaim:
    """Starts a batched quarantine claim in status requested."""
    return BatchedQuarantineClaim(
        code=code,
        title=title,
        summary="",
        model_id="",
        null_ratio=0.0,
        status=BatchedQuarantineClaimStatus.REQUESTED,
    )


class BatchedQuarantineClaimRule(Protocol):
    """A rule a batched quarantine claim must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQuarantineClaim) -> list[str]: ...


@dataclass
class BatchedQuarantineClaimRequiredSummaryRule:
    message: str

    def check(self, item: BatchedQuarantineClaim) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineClaimAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: BatchedQuarantineClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is too long"]
        return []


@dataclass
class BatchedQuarantineClaimRequiredModelIdRule:
    message: str

    def check(self, item: BatchedQuarantineClaim) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineClaimCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQuarantineClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQuarantineClaimRequiredTitleRule:
    message: str

    def check(self, item: BatchedQuarantineClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineClaimValidator:
    """Runs every rule of a batched quarantine claim."""

    rules: list[BatchedQuarantineClaimRule]

    def validate(self, item: BatchedQuarantineClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedQuarantineClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQuarantineClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_quarantine_claim_validator() -> BatchedQuarantineClaimValidator:
    return BatchedQuarantineClaimValidator(
        rules=[BatchedQuarantineClaimRequiredSummaryRule(message="batched quarantine claim needs a value"), BatchedQuarantineClaimAllowedSummaryRule(allowed=[]), BatchedQuarantineClaimRequiredModelIdRule(message="batched quarantine claim needs an entry"), BatchedQuarantineClaimCodePrefixRule(prefix="REF"), BatchedQuarantineClaimRequiredTitleRule(message="batched quarantine claim needs a value")],
    )


class BatchedQuarantineClaimStore(Protocol):
    """Keeps batched quarantine claims by code."""

    def find(self, code: str) -> BatchedQuarantineClaim | None: ...

    def save(self, item: BatchedQuarantineClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQuarantineClaim]: ...


@dataclass
class MemoryBatchedQuarantineClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQuarantineClaim]
    order: list[str]

    def find(self, code: str) -> BatchedQuarantineClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQuarantineClaim) -> None:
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

    def list(self) -> list[BatchedQuarantineClaim]:
        out: list[BatchedQuarantineClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_quarantine_claim_store() -> BatchedQuarantineClaimStore:
    return MemoryBatchedQuarantineClaimStore(items={}, order=[])


@dataclass
class CachedBatchedQuarantineClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQuarantineClaimStore
    entries: dict[str, BatchedQuarantineClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQuarantineClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQuarantineClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQuarantineClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQuarantineClaim]:
        return self.inner.list()


def new_cached_batched_quarantine_claim_store(
    inner: MemoryBatchedQuarantineClaimStore,
    ttl: int,
    clock: Clock,
) -> BatchedQuarantineClaimStore:
    return CachedBatchedQuarantineClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQuarantineClaimQuery:
    """Selects batched quarantine claims. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQuarantineClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQuarantineClaim]) -> list[BatchedQuarantineClaim]:
        matched: list[BatchedQuarantineClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_quarantine_claims(
    store: BatchedQuarantineClaimStore,
    query: BatchedQuarantineClaimQuery,
) -> list[BatchedQuarantineClaim]:
    return query.apply(store.list())


class BatchedQuarantineClaimAdjuster(Protocol):
    """One step of the batched quarantine claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQuarantineClaim, value: float) -> float: ...


@dataclass
class FlaggedBatchedQuarantineClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQuarantineClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedQuarantineClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedQuarantineClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedQuarantineClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQuarantineClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedQuarantineClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQuarantineClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedQuarantineClaimEngine:
    """Runs the batched quarantine claim steps in order and keeps a trace of each."""

    steps: list[BatchedQuarantineClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedQuarantineClaim) -> float:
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

    def evaluate_all(self, items: list[BatchedQuarantineClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_quarantine_claim_engine(flags: Registry) -> BatchedQuarantineClaimEngine:
    return BatchedQuarantineClaimEngine(
        steps=[FlaggedBatchedQuarantineClaimAdjuster(flags=flags, flag="batched-quarantine-claim-scheduled", percent=-1.3), PercentBatchedQuarantineClaimAdjuster(percent=-18.7), CapBatchedQuarantineClaimAdjuster(cap=40473.0), TieredBatchedQuarantineClaimAdjuster(bounds=[506.0, 4254.0, 5593.0, 6314.0], rates=[0.9, 1.04, 0.96, 0.81])],
        trace=[],
        floor=2.3,
        ceiling=97177.5,
    )


@dataclass
class BatchedQuarantineClaimView:
    """How screens and exports show a batched quarantine claim."""

    code: str
    title_text: str
    summary: str
    model_id_text: str
    null_ratio_text: str
    status_label: str


def to_batched_quarantine_claim_view(item: BatchedQuarantineClaim) -> BatchedQuarantineClaimView:
    return BatchedQuarantineClaimView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 80),
        summary=item.summary,
        model_id_text=truncate(item.model_id, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_quarantine_claim_views(items: list[BatchedQuarantineClaim]) -> list[BatchedQuarantineClaimView]:
    views: list[BatchedQuarantineClaimView] = []
    for item in items:
        views.append(to_batched_quarantine_claim_view(item))
    return views


def sum_batched_quarantine_claim_view(view: BatchedQuarantineClaimView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_null_ratio


def normalize_batched_quarantine_claim_code(code: str) -> str:
    """Puts a batched quarantine claim code in its canonical BQC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BQC-"):
        return clean
    return f"BQC-{clean.replace(' ', '-')}"


def batched_quarantine_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
