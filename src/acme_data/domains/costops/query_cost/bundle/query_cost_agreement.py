"""Query cost agreements: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.digest.global_budget_proposal import (
    GlobalBudgetProposal,
    global_budget_proposal_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class QueryCostAgreementStatus(StrEnum):
    """Where a query cost agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostAgreement:
    """A query cost agreement as the query cost team keeps it."""

    code: str
    label: str
    reviewer: str
    expires_at: int
    ends_at: int
    sample_rate: float
    null_ratio: float
    summary: str
    feature_name: str
    status: QueryCostAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostAgreementStatus) -> bool:
        match self.status:
            case QueryCostAgreementStatus.DRAFT:
                match next_:
                    case QueryCostAgreementStatus.PENDING | QueryCostAgreementStatus.CLOSED:
                        return True
                return False
            case QueryCostAgreementStatus.PENDING:
                return next_ == QueryCostAgreementStatus.SUSPENDED
            case QueryCostAgreementStatus.ACTIVE:
                match next_:
                    case QueryCostAgreementStatus.CLOSED:
                        return True
                return False
            case QueryCostAgreementStatus.SUSPENDED:
                return next_ == QueryCostAgreementStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(float(self.expires_at) + self.sample_rate, 2)

    def copy(self) -> QueryCostAgreement:
        return QueryCostAgreement(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            summary=self.summary,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_cost_agreement(code: str, label: str) -> QueryCostAgreement:
    """Starts a query cost agreement in status draft."""
    return QueryCostAgreement(
        code=code,
        label=label,
        reviewer="",
        expires_at=0,
        ends_at=0,
        sample_rate=0.0,
        null_ratio=0.0,
        summary="",
        feature_name="",
        status=QueryCostAgreementStatus.DRAFT,
    )


class QueryCostAgreementRule(Protocol):
    """A rule a query cost agreement must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostAgreement) -> list[str]: ...


@dataclass
class QueryCostAgreementReviewerLengthRule:
    max_length: int

    def check(self, item: QueryCostAgreement) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostAgreementLabelLengthRule:
    max_length: int

    def check(self, item: QueryCostAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostAgreementExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostAgreement) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryCostAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class QueryCostAgreementSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostAgreement) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostAgreementValidator:
    """Runs every rule of a query cost agreement."""

    rules: list[QueryCostAgreementRule]

    def validate(self, item: QueryCostAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_agreement_validator() -> QueryCostAgreementValidator:
    return QueryCostAgreementValidator(
        rules=[QueryCostAgreementReviewerLengthRule(max_length=255), QueryCostAgreementLabelLengthRule(max_length=3600), QueryCostAgreementExpiresAtRangeRule(min=120, max=3600), QueryCostAgreementAllowedCodeRule(allowed=[]), QueryCostAgreementSampleRateRangeRule(min=9.0, max=564.2)],
    )


class QueryCostAgreementStore(Protocol):
    """Keeps query cost agreements by code."""

    def find(self, code: str) -> QueryCostAgreement | None: ...

    def save(self, item: QueryCostAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostAgreement]: ...


@dataclass
class MemoryQueryCostAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostAgreement]
    order: list[str]

    def find(self, code: str) -> QueryCostAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostAgreement) -> None:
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

    def list(self) -> list[QueryCostAgreement]:
        out: list[QueryCostAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_agreement_store() -> QueryCostAgreementStore:
    return MemoryQueryCostAgreementStore(items={}, order=[])


@dataclass
class CachedQueryCostAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostAgreementStore
    entries: dict[str, QueryCostAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostAgreement]:
        return self.inner.list()


def new_cached_query_cost_agreement_store(
    inner: MemoryQueryCostAgreementStore,
    ttl: int,
    clock: Clock,
) -> QueryCostAgreementStore:
    return CachedQueryCostAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostAgreementQuery:
    """Selects query cost agreements. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostAgreement]) -> list[QueryCostAgreement]:
        matched: list[QueryCostAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_agreements(
    store: QueryCostAgreementStore,
    query: QueryCostAgreementQuery,
) -> list[QueryCostAgreement]:
    return query.apply(store.list())


class QueryCostAgreementAdjuster(Protocol):
    """One step of the query cost agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostAgreement, value: float) -> float: ...


@dataclass
class QueryCostAgreementEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: QueryCostAgreement, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class LabelQueryCostAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: QueryCostAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapQueryCostAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedQueryCostAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostAgreementEngine:
    """Runs the query cost agreement steps in order and keeps a trace of each."""

    steps: list[QueryCostAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostAgreement) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[QueryCostAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_agreement_engine(flags: Registry) -> QueryCostAgreementEngine:
    return QueryCostAgreementEngine(
        steps=[QueryCostAgreementEndsAtOffsetAdjuster(weight=1.32), LabelQueryCostAgreementAdjuster(factors={"west": 0.75}), RoundingQueryCostAgreementAdjuster(step=0.25), CapQueryCostAgreementAdjuster(cap=43138.0), FlaggedQueryCostAgreementAdjuster(flags=flags, flag="query-cost-agreement-strict", percent=-8.8)],
        trace=[],
        floor=0.6,
        ceiling=57628.7,
    )


@dataclass
class QueryCostAgreementView:
    """How screens and exports show a query cost agreement."""

    code_text: str
    label: str
    reviewer_text: str
    expires_at: str
    ends_at: str
    sample_rate: str
    null_ratio: str
    summary: str
    feature_name: str
    status_label: str


def to_query_cost_agreement_view(item: QueryCostAgreement) -> QueryCostAgreementView:
    return QueryCostAgreementView(
        code_text=item.code,
        label=item.label,
        reviewer_text=item.reviewer,
        expires_at=str(item.expires_at),
        ends_at=str(item.ends_at),
        sample_rate=format(item.sample_rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        summary=item.summary,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_agreement_views(items: list[QueryCostAgreement]) -> list[QueryCostAgreementView]:
    views: list[QueryCostAgreementView] = []
    for item in items:
        views.append(to_query_cost_agreement_view(item))
    return views


def sum_query_cost_agreement_view(view: QueryCostAgreementView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_expires_at) + float(parsed_ends_at) + parsed_sample_rate


@dataclass
class QueryCostAgreementService:
    """Moves query cost agreements through their life cycle and keeps a journal of what it did."""

    store: QueryCostAgreementStore
    validator: QueryCostAgreementValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostAgreementStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostAgreementStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost agreement {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_query_cost_agreement_service(
    store: QueryCostAgreementStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostAgreementService:
    return QueryCostAgreementService(
        store=store,
        validator=default_query_cost_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_agreement_engine(flags),
    )


def query_cost_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_query_cost_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_query_cost_agreement_code(code: str) -> str:
    """Puts a query cost agreement code in its canonical QCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCA-"):
        return clean
    return f"QCA-{clean.replace(' ', '-')}"


def summarize_global_budget_proposals_for_agreement(items: list[GlobalBudgetProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_query_cost_agreements_from_proposal(items: list[GlobalBudgetProposal]) -> list[QueryCostAgreement]:
    out: list[QueryCostAgreement] = []
    for item in items:
        derived = new_query_cost_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_query_cost_agreement(item: QueryCostAgreement) -> float:
    return global_budget_proposal_weight(3, True)
