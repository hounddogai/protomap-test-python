"""Strict notebook claims: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_budget.manual_parameter_baseline import ManualParameterBaseline
from acme_data.domains.notebooks.parameter.parameter_budget.weighted_parameter_bundle import (
    normalize_weighted_parameter_bundle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictNotebookClaimStatus(StrEnum):
    """Where a strict notebook claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictNotebookClaim:
    """The record of a strict notebook claim and its current status."""

    code: str
    name: str
    score: float
    approved: bool
    attempts: int
    description: str
    weight: float
    owner_team: str
    quantity: int
    status: StrictNotebookClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookClaimStatus) -> bool:
        match self.status:
            case StrictNotebookClaimStatus.REQUESTED:
                return next_ == StrictNotebookClaimStatus.GRANTED or next_ == StrictNotebookClaimStatus.REVOKED
            case StrictNotebookClaimStatus.GRANTED:
                match next_:
                    case StrictNotebookClaimStatus.REVOKED | StrictNotebookClaimStatus.EXPIRED:
                        return True
                return False
            case StrictNotebookClaimStatus.REVOKED:
                match next_:
                    case StrictNotebookClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictNotebookClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) + self.weight, 2)

    def copy(self) -> StrictNotebookClaim:
        return StrictNotebookClaim(
            code=self.code,
            name=self.name,
            score=self.score,
            approved=self.approved,
            attempts=self.attempts,
            description=self.description,
            weight=self.weight,
            owner_team=self.owner_team,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_notebook_claim(code: str, name: str) -> StrictNotebookClaim:
    """Starts a strict notebook claim in status requested."""
    return StrictNotebookClaim(
        code=code,
        name=name,
        score=0.0,
        approved=False,
        attempts=0,
        description="",
        weight=0.0,
        owner_team="",
        quantity=0,
        status=StrictNotebookClaimStatus.REQUESTED,
    )


class StrictNotebookClaimStore(Protocol):
    """Keeps strict notebook claims by code."""

    def find(self, code: str) -> StrictNotebookClaim | None: ...

    def save(self, item: StrictNotebookClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictNotebookClaim]: ...


@dataclass
class MemoryStrictNotebookClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictNotebookClaim]
    order: list[str]

    def find(self, code: str) -> StrictNotebookClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictNotebookClaim) -> None:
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

    def list(self) -> list[StrictNotebookClaim]:
        out: list[StrictNotebookClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_notebook_claim_store() -> StrictNotebookClaimStore:
    return MemoryStrictNotebookClaimStore(items={}, order=[])


@dataclass
class CachedStrictNotebookClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictNotebookClaimStore
    entries: dict[str, StrictNotebookClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictNotebookClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictNotebookClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictNotebookClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictNotebookClaim]:
        return self.inner.list()


def new_cached_strict_notebook_claim_store(
    inner: MemoryStrictNotebookClaimStore,
    ttl: int,
    clock: Clock,
) -> StrictNotebookClaimStore:
    return CachedStrictNotebookClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictNotebookClaimQuery:
    """Selects strict notebook claims. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictNotebookClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictNotebookClaim]) -> list[StrictNotebookClaim]:
        matched: list[StrictNotebookClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_notebook_claims(
    store: StrictNotebookClaimStore,
    query: StrictNotebookClaimQuery,
) -> list[StrictNotebookClaim]:
    return query.apply(store.list())


class StrictNotebookClaimModifier(Protocol):
    """One step of the strict notebook claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookClaim, value: float) -> float: ...


@dataclass
class FlaggedStrictNotebookClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictNotebookClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictNotebookClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictNotebookClaimAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: StrictNotebookClaim, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumStrictNotebookClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictNotebookClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingStrictNotebookClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictNotebookClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictNotebookClaimEngine:
    """Runs the strict notebook claim steps in order and keeps a trace of each."""

    steps: list[StrictNotebookClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictNotebookClaim) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictNotebookClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_notebook_claim_engine(flags: Registry) -> StrictNotebookClaimEngine:
    return StrictNotebookClaimEngine(
        steps=[FlaggedStrictNotebookClaimAdjuster(flags=flags, flag="strict-notebook-claim-capped", percent=3.9), TieredStrictNotebookClaimAdjuster(bounds=[5826.0, 6929.0, 8517.0, 9071.0], rates=[1.11, 0.99, 1.1, 0.86]), StrictNotebookClaimAttemptsOffsetAdjuster(weight=0.47), MinimumStrictNotebookClaimAdjuster(minimum=42.5), RoundingStrictNotebookClaimAdjuster(step=0.25)],
        trace=[],
        floor=2.5,
        ceiling=66980.0,
    )


@dataclass
class StrictNotebookClaimView:
    """How screens and exports show a strict notebook claim."""

    code: str
    name: str
    score: str
    approved_text: str
    attempts_text: str
    description_text: str
    weight: str
    owner_team: str
    quantity: str
    status_label: str


def to_strict_notebook_claim_view(item: StrictNotebookClaim) -> StrictNotebookClaimView:
    return StrictNotebookClaimView(
        code=item.code,
        name=truncate(item.name, 64),
        score=format(item.score, ".2f"),
        approved_text=f"{item.approved}",
        attempts_text=str(item.attempts),
        description_text=item.description,
        weight=format(item.weight, ".2f"),
        owner_team=item.owner_team,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_strict_notebook_claim_views(items: list[StrictNotebookClaim]) -> list[StrictNotebookClaimView]:
    views: list[StrictNotebookClaimView] = []
    for item in items:
        views.append(to_strict_notebook_claim_view(item))
    return views


def sum_strict_notebook_claim_view(view: StrictNotebookClaimView) -> float:
    parsed_score = float(view.score)
    parsed_attempts = int(view.attempts_text)
    parsed_weight = float(view.weight)
    return parsed_score + float(parsed_attempts) + parsed_weight


def strict_notebook_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_notebook_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_strict_notebook_claim_code(code: str) -> str:
    """Puts a strict notebook claim code in its canonical SNC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNC-"):
        return clean
    return f"SNC-{clean.replace(' ', '-')}"


def classify_strict_notebook_claim(score: float) -> str:
    """Names the band a strict notebook claim score falls in."""
    if score < 6.5:
        return "low"
    if score < 36.3:
        return "critical"
    if score < 61.9:
        return "medium"
    return "elevated"


def summarize_manual_parameter_baselines_for_claim(items: list[ManualParameterBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_notebook_claims_from_baseline(items: list[ManualParameterBaseline]) -> list[StrictNotebookClaim]:
    out: list[StrictNotebookClaim] = []
    for item in items:
        derived = new_strict_notebook_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_strict_notebook_claim_extra(item: StrictNotebookClaim) -> str:
    return normalize_weighted_parameter_bundle_code(item.code)
