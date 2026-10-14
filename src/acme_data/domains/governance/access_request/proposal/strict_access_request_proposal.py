"""Strict access request proposals: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_schedule.scheduled_masking_rule_schedule import (
    ScheduledMaskingRuleSchedule,
)
from acme_data.domains.governance.masking_rule.rule_schedule.tiered_masking_rule_score import (
    tiered_masking_rule_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictAccessRequestProposalStatus(StrEnum):
    """Where a strict access request proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictAccessRequestProposal:
    """A strict access request proposal. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    checksum: str
    region: str
    version: int
    currency: str
    sample_rate: float
    label: str
    drift: float
    minimum: float
    status: StrictAccessRequestProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAccessRequestProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictAccessRequestProposalStatus) -> bool:
        match self.status:
            case StrictAccessRequestProposalStatus.IDLE:
                match next_:
                    case StrictAccessRequestProposalStatus.STOPPED:
                        return True
                return False
            case StrictAccessRequestProposalStatus.WARMING:
                match next_:
                    case StrictAccessRequestProposalStatus.DRAINING:
                        return True
                return False
            case StrictAccessRequestProposalStatus.READY:
                match next_:
                    case StrictAccessRequestProposalStatus.DRAINING:
                        return True
                return False
            case StrictAccessRequestProposalStatus.DRAINING:
                match next_:
                    case StrictAccessRequestProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictAccessRequestProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict access request proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.version) * self.drift, 2)

    def copy(self) -> StrictAccessRequestProposal:
        return StrictAccessRequestProposal(
            code=self.code,
            title=self.title,
            weight=self.weight,
            checksum=self.checksum,
            region=self.region,
            version=self.version,
            currency=self.currency,
            sample_rate=self.sample_rate,
            label=self.label,
            drift=self.drift,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_access_request_proposal(code: str, title: str) -> StrictAccessRequestProposal:
    """Starts a strict access request proposal in status idle."""
    return StrictAccessRequestProposal(
        code=code,
        title=title,
        weight=0.0,
        checksum="",
        region="",
        version=0,
        currency="",
        sample_rate=0.0,
        label="",
        drift=0.0,
        minimum=0.0,
        status=StrictAccessRequestProposalStatus.IDLE,
    )


class StrictAccessRequestProposalRule(Protocol):
    """A rule a strict access request proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictAccessRequestProposal) -> list[str]: ...


@dataclass
class StrictAccessRequestProposalCodePrefixRule:
    prefix: str

    def check(self, item: StrictAccessRequestProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictAccessRequestProposalDriftRangeRule:
    min: float
    max: float

    def check(self, item: StrictAccessRequestProposal) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class StrictAccessRequestProposalChecksumLengthRule:
    max_length: int

    def check(self, item: StrictAccessRequestProposal) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAccessRequestProposalRequiredTitleRule:
    message: str

    def check(self, item: StrictAccessRequestProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAccessRequestProposalValidator:
    """Runs every rule of a strict access request proposal."""

    rules: list[StrictAccessRequestProposalRule]

    def validate(self, item: StrictAccessRequestProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictAccessRequestProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAccessRequestProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_access_request_proposal_validator() -> StrictAccessRequestProposalValidator:
    return StrictAccessRequestProposalValidator(
        rules=[StrictAccessRequestProposalCodePrefixRule(prefix="ACM"), StrictAccessRequestProposalDriftRangeRule(min=1.5, max=3081.4), StrictAccessRequestProposalChecksumLengthRule(max_length=255), StrictAccessRequestProposalRequiredTitleRule(message="strict access request proposal needs an entry")],
    )


class StrictAccessRequestProposalStore(Protocol):
    """Keeps strict access request proposals by code."""

    def find(self, code: str) -> StrictAccessRequestProposal | None: ...

    def save(self, item: StrictAccessRequestProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAccessRequestProposal]: ...


@dataclass
class MemoryStrictAccessRequestProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAccessRequestProposal]
    order: list[str]

    def find(self, code: str) -> StrictAccessRequestProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAccessRequestProposal) -> None:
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

    def list(self) -> list[StrictAccessRequestProposal]:
        out: list[StrictAccessRequestProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_access_request_proposal_store() -> StrictAccessRequestProposalStore:
    return MemoryStrictAccessRequestProposalStore(items={}, order=[])


@dataclass
class CachedStrictAccessRequestProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAccessRequestProposalStore
    entries: dict[str, StrictAccessRequestProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAccessRequestProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAccessRequestProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAccessRequestProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAccessRequestProposal]:
        return self.inner.list()


def new_cached_strict_access_request_proposal_store(
    inner: MemoryStrictAccessRequestProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictAccessRequestProposalStore:
    return CachedStrictAccessRequestProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAccessRequestProposalQuery:
    """Selects strict access request proposals. Empty fields match all."""

    region: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAccessRequestProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAccessRequestProposal]) -> list[StrictAccessRequestProposal]:
        matched: list[StrictAccessRequestProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_access_request_proposals(
    store: StrictAccessRequestProposalStore,
    query: StrictAccessRequestProposalQuery,
) -> list[StrictAccessRequestProposal]:
    return query.apply(store.list())


@dataclass
class StrictAccessRequestProposalView:
    """How screens and exports show a strict access request proposal."""

    code: str
    title: str
    weight: str
    checksum: str
    region_text: str
    version: str
    currency_text: str
    sample_rate: str
    label: str
    drift: str
    minimum: str
    status_label: str


def to_strict_access_request_proposal_view(item: StrictAccessRequestProposal) -> StrictAccessRequestProposalView:
    return StrictAccessRequestProposalView(
        code=truncate(item.code, 80),
        title=item.title,
        weight=format(item.weight, ".2f"),
        checksum=item.checksum,
        region_text=item.region,
        version=str(item.version),
        currency_text=item.currency,
        sample_rate=format(item.sample_rate, ".2f"),
        label=item.label,
        drift=format(item.drift, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_access_request_proposal_views(
    items: list[StrictAccessRequestProposal],
) -> list[StrictAccessRequestProposalView]:
    views: list[StrictAccessRequestProposalView] = []
    for item in items:
        views.append(to_strict_access_request_proposal_view(item))
    return views


def sum_strict_access_request_proposal_view(view: StrictAccessRequestProposalView) -> float:
    parsed_weight = float(view.weight)
    parsed_version = int(view.version)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_weight + float(parsed_version) + parsed_sample_rate


@dataclass
class StrictAccessRequestProposalReport:
    """Totals of strict access request proposals by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_strict_access_request_proposal_report(
    title: str,
    items: list[StrictAccessRequestProposal],
    clock: Clock,
) -> StrictAccessRequestProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictAccessRequestProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_access_request_proposal_code(code: str) -> str:
    """Puts a strict access request proposal code in its canonical SARP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SARP-"):
        return clean
    return f"SARP-{clean.replace(' ', '-')}"


def strict_access_request_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_strict_access_request_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_masking_rule_schedules_for_proposal(
    items: list[ScheduledMaskingRuleSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_strict_access_request_proposals_from_schedule(
    items: list[ScheduledMaskingRuleSchedule],
) -> list[StrictAccessRequestProposal]:
    out: list[StrictAccessRequestProposal] = []
    for item in items:
        derived = new_strict_access_request_proposal(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_strict_access_request_proposal(item: StrictAccessRequestProposal) -> float:
    return tiered_masking_rule_score_weight(6, True)
