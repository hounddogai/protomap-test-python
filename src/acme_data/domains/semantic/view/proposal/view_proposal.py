"""View proposals: the record, its validation rules, stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.mapping.strict_measure_metric import (
    StrictMeasureMetric,
    normalize_strict_measure_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewProposalStatus(StrEnum):
    """Where a view proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewProposal:
    """One view proposal, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    floor_value: float
    rate: float
    feature_name: str
    status: ViewProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewProposalStatus) -> bool:
        match self.status:
            case ViewProposalStatus.PROPOSED:
                return next_ == ViewProposalStatus.APPROVED
            case ViewProposalStatus.APPROVED:
                return next_ == ViewProposalStatus.REJECTED or next_ == ViewProposalStatus.WITHDRAWN
            case ViewProposalStatus.REJECTED:
                return next_ == ViewProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: ViewProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view proposal'} {self.code}"

    def effective_load(self) -> float:
        return round(self.rate - float(self.watermark), 2)

    def copy(self) -> ViewProposal:
        return ViewProposal(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            floor_value=self.floor_value,
            rate=self.rate,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_proposal(code: str, name: str) -> ViewProposal:
    """Starts a view proposal in status proposed."""
    return ViewProposal(
        code=code,
        name=name,
        watermark=0,
        floor_value=0.0,
        rate=0.0,
        feature_name="",
        status=ViewProposalStatus.PROPOSED,
    )


class ViewProposalRule(Protocol):
    """A rule a view proposal must pass. Check returns its problems, or none."""

    def check(self, item: ViewProposal) -> list[str]: ...


@dataclass
class ViewProposalRequiredNameRule:
    message: str

    def check(self, item: ViewProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewProposalFeatureNameLengthRule:
    max_length: int

    def check(self, item: ViewProposal) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewProposalCodePrefixRule:
    prefix: str

    def check(self, item: ViewProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ViewProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ViewProposalRequiredFeatureNameRule:
    message: str

    def check(self, item: ViewProposal) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewProposalValidator:
    """Runs every rule of a view proposal."""

    rules: list[ViewProposalRule]

    def validate(self, item: ViewProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_proposal_validator() -> ViewProposalValidator:
    return ViewProposalValidator(
        rules=[ViewProposalRequiredNameRule(message="view proposal needs this field"), ViewProposalFeatureNameLengthRule(max_length=255), ViewProposalCodePrefixRule(prefix="REF"), ViewProposalAllowedCodeRule(allowed=[]), ViewProposalRequiredFeatureNameRule(message="view proposal needs an entry")],
    )


class ViewProposalStore(Protocol):
    """Keeps view proposals by code."""

    def find(self, code: str) -> ViewProposal | None: ...

    def save(self, item: ViewProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewProposal]: ...


@dataclass
class MemoryViewProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewProposal]
    order: list[str]

    def find(self, code: str) -> ViewProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewProposal) -> None:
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

    def list(self) -> list[ViewProposal]:
        out: list[ViewProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_proposal_store() -> ViewProposalStore:
    return MemoryViewProposalStore(items={}, order=[])


@dataclass
class CachedViewProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewProposalStore
    entries: dict[str, ViewProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewProposal]:
        return self.inner.list()


def new_cached_view_proposal_store(inner: MemoryViewProposalStore, ttl: int, clock: Clock) -> ViewProposalStore:
    return CachedViewProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewProposalQuery:
    """Selects view proposals. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewProposal]) -> list[ViewProposal]:
        matched: list[ViewProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_proposals(store: ViewProposalStore, query: ViewProposalQuery) -> list[ViewProposal]:
    return query.apply(store.list())


@dataclass
class ViewProposalReport:
    """Totals of view proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_view_proposal_report(title: str, items: list[ViewProposal], clock: Clock) -> ViewProposalReport:
    groups: dict[str, list[ViewProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ViewProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def view_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96717.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96717.0:
            break
        spent += amount
        accepted += 1
    return accepted


def view_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_view_proposal_code(code: str) -> str:
    """Puts a view proposal code in its canonical VP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VP-"):
        return clean
    return f"VP-{clean.replace(' ', '-')}"


def summarize_strict_measure_metrics_for_proposal(items: list[StrictMeasureMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_view_proposals_from_metric(items: list[StrictMeasureMetric]) -> list[ViewProposal]:
    out: list[ViewProposal] = []
    for item in items:
        derived = new_view_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_view_proposal(item: ViewProposal) -> str:
    return normalize_strict_measure_metric_code(item.code)
