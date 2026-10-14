"""Cache entry proposals: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.summary.cache_entry_checkpoint import cache_entry_checkpoint_weight
from acme_data.domains.semantic.cache_entry.summary.cache_entry_summary import CacheEntrySummary
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class CacheEntryProposalStatus(StrEnum):
    """Where a cache entry proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CacheEntryProposal:
    """A cache entry proposal as the cache entry team keeps it."""

    code: str
    label: str
    accuracy: float
    external_ref: str
    description: str
    notes: str
    status: CacheEntryProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryProposalStatus) -> bool:
        match self.status:
            case CacheEntryProposalStatus.REQUESTED:
                return next_ == CacheEntryProposalStatus.EXPIRED
            case CacheEntryProposalStatus.GRANTED:
                return next_ == CacheEntryProposalStatus.REVOKED or next_ == CacheEntryProposalStatus.EXPIRED
            case CacheEntryProposalStatus.REVOKED:
                return next_ == CacheEntryProposalStatus.EXPIRED
        return False

    def move_to(self, next_: CacheEntryProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> CacheEntryProposal:
        return CacheEntryProposal(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            external_ref=self.external_ref,
            description=self.description,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cache_entry_proposal(code: str, label: str) -> CacheEntryProposal:
    """Starts a cache entry proposal in status requested."""
    return CacheEntryProposal(
        code=code,
        label=label,
        accuracy=0.0,
        external_ref="",
        description="",
        notes="",
        status=CacheEntryProposalStatus.REQUESTED,
    )


class CacheEntryProposalRule(Protocol):
    """A rule a cache entry proposal must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryProposal) -> list[str]: ...


@dataclass
class CacheEntryProposalRequiredDescriptionRule:
    message: str

    def check(self, item: CacheEntryProposal) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryProposalCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryProposalAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: CacheEntryProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is not allowed"]
        return []


@dataclass
class CacheEntryProposalRequiredLabelRule:
    message: str

    def check(self, item: CacheEntryProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryProposalCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryProposalDescriptionLengthRule:
    max_length: int

    def check(self, item: CacheEntryProposal) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryProposalValidator:
    """Runs every rule of a cache entry proposal."""

    rules: list[CacheEntryProposalRule]

    def validate(self, item: CacheEntryProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_proposal_validator() -> CacheEntryProposalValidator:
    return CacheEntryProposalValidator(
        rules=[CacheEntryProposalRequiredDescriptionRule(message="cache entry proposal needs a value"), CacheEntryProposalCodePrefixRule(prefix="OPS"), CacheEntryProposalAllowedDescriptionRule(allowed=["seasonal"]), CacheEntryProposalRequiredLabelRule(message="cache entry proposal needs a value"), CacheEntryProposalCodeLengthRule(max_length=64), CacheEntryProposalDescriptionLengthRule(max_length=32)],
    )


class CacheEntryProposalAdjuster(Protocol):
    """One step of the cache entry proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryProposal, value: float) -> float: ...


@dataclass
class FlaggedCacheEntryProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCacheEntryProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCacheEntryProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryProposalEngine:
    """Runs the cache entry proposal steps in order and keeps a trace of each."""

    steps: list[CacheEntryProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryProposal) -> float:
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

    def evaluate_all(self, items: list[CacheEntryProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_proposal_engine(flags: Registry) -> CacheEntryProposalEngine:
    return CacheEntryProposalEngine(
        steps=[FlaggedCacheEntryProposalAdjuster(flags=flags, flag="cache-entry-proposal-tiered", percent=-9.9), CapCacheEntryProposalAdjuster(cap=27098.0), TieredCacheEntryProposalAdjuster(bounds=[2435.0, 3891.0, 4491.0, 9727.0], rates=[1.06, 0.95, 1.01, 1.0]), PercentCacheEntryProposalAdjuster(percent=-16.8)],
        trace=[],
        floor=3.9,
        ceiling=34162.9,
    )


def cache_entry_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77268.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77268.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cache_entry_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cache_entry_summaries_for_proposal(items: list[CacheEntrySummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_cache_entry_proposals_from_summary(items: list[CacheEntrySummary]) -> list[CacheEntryProposal]:
    out: list[CacheEntryProposal] = []
    for item in items:
        derived = new_cache_entry_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_cache_entry_proposal(item: CacheEntryProposal) -> float:
    return cache_entry_checkpoint_weight(7, True)
