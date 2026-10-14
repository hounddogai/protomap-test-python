"""Tiered guardrail estimates: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredGuardrailEstimateStatus(StrEnum):
    """Where a tiered guardrail estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredGuardrailEstimate:
    """A tiered guardrail estimate. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    archived: bool
    external_ref: str
    contact_email: str
    category: str
    margin: float
    limit: int
    status: TieredGuardrailEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailEstimateStatus) -> bool:
        match self.status:
            case TieredGuardrailEstimateStatus.DRAFT:
                return next_ == TieredGuardrailEstimateStatus.SUSPENDED or next_ == TieredGuardrailEstimateStatus.CLOSED
            case TieredGuardrailEstimateStatus.PENDING:
                match next_:
                    case TieredGuardrailEstimateStatus.ACTIVE:
                        return True
                return False
            case TieredGuardrailEstimateStatus.ACTIVE:
                return next_ == TieredGuardrailEstimateStatus.SUSPENDED or next_ == TieredGuardrailEstimateStatus.CLOSED
            case TieredGuardrailEstimateStatus.SUSPENDED:
                match next_:
                    case TieredGuardrailEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredGuardrailEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(self.margin - float(self.priority), 2)

    def copy(self) -> TieredGuardrailEstimate:
        return TieredGuardrailEstimate(
            code=self.code,
            name=self.name,
            priority=self.priority,
            archived=self.archived,
            external_ref=self.external_ref,
            contact_email=self.contact_email,
            category=self.category,
            margin=self.margin,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_guardrail_estimate(code: str, name: str) -> TieredGuardrailEstimate:
    """Starts a tiered guardrail estimate in status draft."""
    return TieredGuardrailEstimate(
        code=code,
        name=name,
        priority=0,
        archived=False,
        external_ref="",
        contact_email="",
        category="",
        margin=0.0,
        limit=0,
        status=TieredGuardrailEstimateStatus.DRAFT,
    )


class TieredGuardrailEstimateRule(Protocol):
    """A rule a tiered guardrail estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailEstimate) -> list[str]: ...


@dataclass
class TieredGuardrailEstimateArchivedGuardRule:
    limit: int

    def check(self, item: TieredGuardrailEstimate) -> list[str]:
        if item.archived and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredGuardrailEstimateRequiredContactEmailRule:
    message: str

    def check(self, item: TieredGuardrailEstimate) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailEstimateRequiredNameRule:
    message: str

    def check(self, item: TieredGuardrailEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailEstimateValidator:
    """Runs every rule of a tiered guardrail estimate."""

    rules: list[TieredGuardrailEstimateRule]

    def validate(self, item: TieredGuardrailEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGuardrailEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_estimate_validator() -> TieredGuardrailEstimateValidator:
    return TieredGuardrailEstimateValidator(
        rules=[TieredGuardrailEstimateArchivedGuardRule(limit=32), TieredGuardrailEstimateRequiredContactEmailRule(message="tiered guardrail estimate needs this field"), TieredGuardrailEstimateRequiredNameRule(message="tiered guardrail estimate needs an entry")],
    )


class TieredGuardrailEstimateStore(Protocol):
    """Keeps tiered guardrail estimates by code."""

    def find(self, code: str) -> TieredGuardrailEstimate | None: ...

    def save(self, item: TieredGuardrailEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailEstimate]: ...


@dataclass
class MemoryTieredGuardrailEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailEstimate]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailEstimate) -> None:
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

    def list(self) -> list[TieredGuardrailEstimate]:
        out: list[TieredGuardrailEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_estimate_store() -> TieredGuardrailEstimateStore:
    return MemoryTieredGuardrailEstimateStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailEstimateStore
    entries: dict[str, TieredGuardrailEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailEstimate]:
        return self.inner.list()


def new_cached_tiered_guardrail_estimate_store(
    inner: MemoryTieredGuardrailEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailEstimateStore:
    return CachedTieredGuardrailEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailEstimateQuery:
    """Selects tiered guardrail estimates. Empty fields match all."""

    category: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailEstimate]) -> list[TieredGuardrailEstimate]:
        matched: list[TieredGuardrailEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_estimates(
    store: TieredGuardrailEstimateStore,
    query: TieredGuardrailEstimateQuery,
) -> list[TieredGuardrailEstimate]:
    return query.apply(store.list())


@dataclass
class TieredGuardrailEstimateReport:
    """Totals of tiered guardrail estimates by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_tiered_guardrail_estimate_report(
    title: str,
    items: list[TieredGuardrailEstimate],
    clock: Clock,
) -> TieredGuardrailEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredGuardrailEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_guardrail_estimate_code(code: str) -> str:
    """Puts a tiered guardrail estimate code in its canonical TGE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGE-"):
        return clean
    return f"TGE-{clean.replace(' ', '-')}"


def classify_tiered_guardrail_estimate(score: float) -> str:
    """Names the band a tiered guardrail estimate score falls in."""
    if score < 18.7:
        return "high"
    if score < 70.6:
        return "elevated"
    if score < 78.1:
        return "low"
    if score < 87.2:
        return "ok"
    return "medium"


def merge_tiered_guardrail_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_guardrail_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
