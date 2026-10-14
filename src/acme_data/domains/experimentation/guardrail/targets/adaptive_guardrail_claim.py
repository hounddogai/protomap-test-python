"""Adaptive guardrail claims: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveGuardrailClaimStatus(StrEnum):
    """Where a adaptive guardrail claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveGuardrailClaim:
    """One adaptive guardrail claim, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    description: str
    starts_at: int
    reviewer: str
    row_count: int
    status: AdaptiveGuardrailClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGuardrailClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGuardrailClaimStatus) -> bool:
        match self.status:
            case AdaptiveGuardrailClaimStatus.DRAFT:
                match next_:
                    case AdaptiveGuardrailClaimStatus.ACTIVE:
                        return True
                return False
            case AdaptiveGuardrailClaimStatus.PENDING:
                return next_ == AdaptiveGuardrailClaimStatus.SUSPENDED or next_ == AdaptiveGuardrailClaimStatus.CLOSED
            case AdaptiveGuardrailClaimStatus.ACTIVE:
                match next_:
                    case AdaptiveGuardrailClaimStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveGuardrailClaimStatus.SUSPENDED:
                return next_ == AdaptiveGuardrailClaimStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveGuardrailClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive guardrail claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) + float(self.starts_at), 2)

    def copy(self) -> AdaptiveGuardrailClaim:
        return AdaptiveGuardrailClaim(
            code=self.code,
            title=self.title,
            retries=self.retries,
            description=self.description,
            starts_at=self.starts_at,
            reviewer=self.reviewer,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_guardrail_claim(code: str, title: str) -> AdaptiveGuardrailClaim:
    """Starts a adaptive guardrail claim in status draft."""
    return AdaptiveGuardrailClaim(
        code=code,
        title=title,
        retries=0,
        description="",
        starts_at=0,
        reviewer="",
        row_count=0,
        status=AdaptiveGuardrailClaimStatus.DRAFT,
    )


class AdaptiveGuardrailClaimRule(Protocol):
    """A rule a adaptive guardrail claim must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveGuardrailClaim) -> list[str]: ...


@dataclass
class AdaptiveGuardrailClaimRequiredDescriptionRule:
    message: str

    def check(self, item: AdaptiveGuardrailClaim) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveGuardrailClaimRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGuardrailClaim) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveGuardrailClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveGuardrailClaim) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveGuardrailClaimAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveGuardrailClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class AdaptiveGuardrailClaimValidator:
    """Runs every rule of a adaptive guardrail claim."""

    rules: list[AdaptiveGuardrailClaimRule]

    def validate(self, item: AdaptiveGuardrailClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveGuardrailClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveGuardrailClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_guardrail_claim_validator() -> AdaptiveGuardrailClaimValidator:
    return AdaptiveGuardrailClaimValidator(
        rules=[AdaptiveGuardrailClaimRequiredDescriptionRule(message="adaptive guardrail claim needs a value"), AdaptiveGuardrailClaimRetriesRangeRule(min=16, max=1000), AdaptiveGuardrailClaimRowCountRangeRule(min=16, max=1000), AdaptiveGuardrailClaimAllowedCodeRule(allowed=["capped"])],
    )


class AdaptiveGuardrailClaimStore(Protocol):
    """Keeps adaptive guardrail claims by code."""

    def find(self, code: str) -> AdaptiveGuardrailClaim | None: ...

    def save(self, item: AdaptiveGuardrailClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveGuardrailClaim]: ...


@dataclass
class MemoryAdaptiveGuardrailClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveGuardrailClaim]
    order: list[str]

    def find(self, code: str) -> AdaptiveGuardrailClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveGuardrailClaim) -> None:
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

    def list(self) -> list[AdaptiveGuardrailClaim]:
        out: list[AdaptiveGuardrailClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_guardrail_claim_store() -> AdaptiveGuardrailClaimStore:
    return MemoryAdaptiveGuardrailClaimStore(items={}, order=[])


@dataclass
class CachedAdaptiveGuardrailClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveGuardrailClaimStore
    entries: dict[str, AdaptiveGuardrailClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveGuardrailClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveGuardrailClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveGuardrailClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveGuardrailClaim]:
        return self.inner.list()


def new_cached_adaptive_guardrail_claim_store(
    inner: MemoryAdaptiveGuardrailClaimStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveGuardrailClaimStore:
    return CachedAdaptiveGuardrailClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveGuardrailClaimQuery:
    """Selects adaptive guardrail claims. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveGuardrailClaim) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveGuardrailClaim]) -> list[AdaptiveGuardrailClaim]:
        matched: list[AdaptiveGuardrailClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_guardrail_claims(
    store: AdaptiveGuardrailClaimStore,
    query: AdaptiveGuardrailClaimQuery,
) -> list[AdaptiveGuardrailClaim]:
    return query.apply(store.list())


class AdaptiveGuardrailClaimStep(Protocol):
    """One step of the adaptive guardrail claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGuardrailClaim, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveGuardrailClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveGuardrailClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveGuardrailClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveGuardrailClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveGuardrailClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveGuardrailClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveGuardrailClaimEngine:
    """Runs the adaptive guardrail claim steps in order and keeps a trace of each."""

    steps: list[AdaptiveGuardrailClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveGuardrailClaim) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveGuardrailClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_guardrail_claim_engine(flags: Registry) -> AdaptiveGuardrailClaimEngine:
    return AdaptiveGuardrailClaimEngine(
        steps=[FlaggedAdaptiveGuardrailClaimAdjuster(flags=flags, flag="adaptive-guardrail-claim-strict", percent=-5.2), MinimumAdaptiveGuardrailClaimAdjuster(minimum=42.0), PercentAdaptiveGuardrailClaimAdjuster(percent=20.4)],
        trace=[],
        floor=4.2,
        ceiling=65335.2,
    )


@dataclass
class AdaptiveGuardrailClaimView:
    """How screens and exports show a adaptive guardrail claim."""

    code: str
    title: str
    retries: str
    description: str
    starts_at: str
    reviewer: str
    row_count_text: str
    status_label: str


def to_adaptive_guardrail_claim_view(item: AdaptiveGuardrailClaim) -> AdaptiveGuardrailClaimView:
    return AdaptiveGuardrailClaimView(
        code=item.code,
        title=item.title,
        retries=str(item.retries),
        description=truncate(item.description, 120),
        starts_at=str(item.starts_at),
        reviewer=item.reviewer,
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_guardrail_claim_views(items: list[AdaptiveGuardrailClaim]) -> list[AdaptiveGuardrailClaimView]:
    views: list[AdaptiveGuardrailClaimView] = []
    for item in items:
        views.append(to_adaptive_guardrail_claim_view(item))
    return views


def sum_adaptive_guardrail_claim_view(view: AdaptiveGuardrailClaimView) -> float:
    parsed_retries = int(view.retries)
    parsed_starts_at = int(view.starts_at)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_retries) + float(parsed_starts_at) + float(parsed_row_count)


@dataclass
class AdaptiveGuardrailClaimReport:
    """Totals of adaptive guardrail claims by title."""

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


def build_adaptive_guardrail_claim_report(
    title: str,
    items: list[AdaptiveGuardrailClaim],
    clock: Clock,
) -> AdaptiveGuardrailClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveGuardrailClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveGuardrailClaimManager:
    """Moves adaptive guardrail claims through their life cycle and keeps a journal of what it did."""

    store: AdaptiveGuardrailClaimStore
    validator: AdaptiveGuardrailClaimValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveGuardrailClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveGuardrailClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveGuardrailClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive guardrail claim {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_guardrail_claim_manager(
    store: AdaptiveGuardrailClaimStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveGuardrailClaimManager:
    return AdaptiveGuardrailClaimManager(
        store=store,
        validator=default_adaptive_guardrail_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_guardrail_claim_engine(flags),
    )


def adaptive_guardrail_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17888.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17888.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_guardrail_claim_code(code: str) -> str:
    """Puts a adaptive guardrail claim code in its canonical AGC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGC-"):
        return clean
    return f"AGC-{clean.replace(' ', '-')}"
