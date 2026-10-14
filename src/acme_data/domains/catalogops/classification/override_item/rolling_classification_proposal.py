"""Rolling classification proposals: the record, its stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_score.capped_glossary_term_score import (
    CappedGlossaryTermScore,
    normalize_capped_glossary_term_score_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingClassificationProposalStatus(StrEnum):
    """Where a rolling classification proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingClassificationProposal:
    """A rolling classification proposal. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    external_ref: str
    cost: float
    score: float
    approved: bool
    weight: float
    status: RollingClassificationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationProposalStatus) -> bool:
        match self.status:
            case RollingClassificationProposalStatus.OPEN:
                match next_:
                    case RollingClassificationProposalStatus.REOPENED | RollingClassificationProposalStatus.ARCHIVED:
                        return True
                return False
            case RollingClassificationProposalStatus.IN_REVIEW:
                return next_ == RollingClassificationProposalStatus.RESOLVED or next_ == RollingClassificationProposalStatus.ARCHIVED
            case RollingClassificationProposalStatus.RESOLVED:
                match next_:
                    case RollingClassificationProposalStatus.REOPENED | RollingClassificationProposalStatus.ARCHIVED:
                        return True
                return False
            case RollingClassificationProposalStatus.REOPENED:
                return next_ == RollingClassificationProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingClassificationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.ratio + self.cost, 2)

    def copy(self) -> RollingClassificationProposal:
        return RollingClassificationProposal(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            external_ref=self.external_ref,
            cost=self.cost,
            score=self.score,
            approved=self.approved,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_classification_proposal(code: str, title: str) -> RollingClassificationProposal:
    """Starts a rolling classification proposal in status open."""
    return RollingClassificationProposal(
        code=code,
        title=title,
        ratio=0.0,
        external_ref="",
        cost=0.0,
        score=0.0,
        approved=False,
        weight=0.0,
        status=RollingClassificationProposalStatus.OPEN,
    )


class RollingClassificationProposalStore(Protocol):
    """Keeps rolling classification proposals by code."""

    def find(self, code: str) -> RollingClassificationProposal | None: ...

    def save(self, item: RollingClassificationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingClassificationProposal]: ...


@dataclass
class MemoryRollingClassificationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingClassificationProposal]
    order: list[str]

    def find(self, code: str) -> RollingClassificationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingClassificationProposal) -> None:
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

    def list(self) -> list[RollingClassificationProposal]:
        out: list[RollingClassificationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_classification_proposal_store() -> RollingClassificationProposalStore:
    return MemoryRollingClassificationProposalStore(items={}, order=[])


@dataclass
class CachedRollingClassificationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingClassificationProposalStore
    entries: dict[str, RollingClassificationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingClassificationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingClassificationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingClassificationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingClassificationProposal]:
        return self.inner.list()


def new_cached_rolling_classification_proposal_store(
    inner: MemoryRollingClassificationProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingClassificationProposalStore:
    return CachedRollingClassificationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingClassificationProposalQuery:
    """Selects rolling classification proposals. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingClassificationProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingClassificationProposal]) -> list[RollingClassificationProposal]:
        matched: list[RollingClassificationProposal] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_classification_proposals(
    store: RollingClassificationProposalStore,
    query: RollingClassificationProposalQuery,
) -> list[RollingClassificationProposal]:
    return query.apply(store.list())


class RollingClassificationProposalStep(Protocol):
    """One step of the rolling classification proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationProposal, value: float) -> float: ...


@dataclass
class FlaggedRollingClassificationProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingClassificationProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingClassificationProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingClassificationProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingClassificationProposalRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RollingClassificationProposal, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RollingClassificationProposalEngine:
    """Runs the rolling classification proposal steps in order and keeps a trace of each."""

    steps: list[RollingClassificationProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingClassificationProposal) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingClassificationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_classification_proposal_engine(flags: Registry) -> RollingClassificationProposalEngine:
    return RollingClassificationProposalEngine(
        steps=[FlaggedRollingClassificationProposalAdjuster(flags=flags, flag="rolling-classification-proposal-tiered", percent=1.2), TieredRollingClassificationProposalAdjuster(bounds=[3958.0, 4946.0, 5582.0], rates=[0.82, 1.02, 1.2]), RollingClassificationProposalRatioOffsetAdjuster(weight=0.63)],
        trace=[],
        floor=2.9,
        ceiling=41710.7,
    )


@dataclass
class RollingClassificationProposalView:
    """How screens and exports show a rolling classification proposal."""

    code_text: str
    title: str
    ratio: str
    external_ref: str
    cost: str
    score: str
    approved: str
    weight_text: str
    status_label: str


def to_rolling_classification_proposal_view(
    item: RollingClassificationProposal,
) -> RollingClassificationProposalView:
    return RollingClassificationProposalView(
        code_text=item.code,
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        external_ref=item.external_ref,
        cost=format(item.cost, ".2f"),
        score=format(item.score, ".2f"),
        approved=f"{item.approved}",
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_classification_proposal_views(
    items: list[RollingClassificationProposal],
) -> list[RollingClassificationProposalView]:
    views: list[RollingClassificationProposalView] = []
    for item in items:
        views.append(to_rolling_classification_proposal_view(item))
    return views


def sum_rolling_classification_proposal_view(view: RollingClassificationProposalView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_cost = float(view.cost)
    parsed_score = float(view.score)
    return parsed_ratio + parsed_cost + parsed_score


def merge_rolling_classification_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_classification_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88727.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88727.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_classification_proposal_code(code: str) -> str:
    """Puts a rolling classification proposal code in its canonical RCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCP-"):
        return clean
    return f"RCP-{clean.replace(' ', '-')}"


def probe_rolling_classification_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-classification-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_glossary_term_scores_for_proposal(items: list[CappedGlossaryTermScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_classification_proposals_from_score(
    items: list[CappedGlossaryTermScore],
) -> list[RollingClassificationProposal]:
    out: list[RollingClassificationProposal] = []
    for item in items:
        derived = new_rolling_classification_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_rolling_classification_proposal(item: RollingClassificationProposal) -> str:
    return normalize_capped_glossary_term_score_code(item.code)
