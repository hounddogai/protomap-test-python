"""Adaptive connector ledgers: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.targets.batched_mapping_profile import (
    BatchedMappingProfile,
    batched_mapping_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveConnectorLedgerStatus(StrEnum):
    """Where a adaptive connector ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveConnectorLedger:
    """The record of a adaptive connector ledger and its current status."""

    code: str
    title: str
    batch_size: int
    retries: int
    expires_at: int
    owner_team: str
    budget: float
    revision: int
    country: str
    status: AdaptiveConnectorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConnectorLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConnectorLedgerStatus) -> bool:
        match self.status:
            case AdaptiveConnectorLedgerStatus.REQUESTED:
                return next_ == AdaptiveConnectorLedgerStatus.GRANTED or next_ == AdaptiveConnectorLedgerStatus.EXPIRED
            case AdaptiveConnectorLedgerStatus.GRANTED:
                return next_ == AdaptiveConnectorLedgerStatus.EXPIRED
            case AdaptiveConnectorLedgerStatus.REVOKED:
                match next_:
                    case AdaptiveConnectorLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConnectorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive connector ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'adaptive connector ledger'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.expires_at) * float(self.revision), 2)

    def copy(self) -> AdaptiveConnectorLedger:
        return AdaptiveConnectorLedger(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            retries=self.retries,
            expires_at=self.expires_at,
            owner_team=self.owner_team,
            budget=self.budget,
            revision=self.revision,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_connector_ledger(code: str, title: str) -> AdaptiveConnectorLedger:
    """Starts a adaptive connector ledger in status requested."""
    return AdaptiveConnectorLedger(
        code=code,
        title=title,
        batch_size=0,
        retries=0,
        expires_at=0,
        owner_team="",
        budget=0.0,
        revision=0,
        country="",
        status=AdaptiveConnectorLedgerStatus.REQUESTED,
    )


class AdaptiveConnectorLedgerRule(Protocol):
    """A rule a adaptive connector ledger must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConnectorLedger) -> list[str]: ...


@dataclass
class AdaptiveConnectorLedgerOwnerTeamLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorLedger) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorLedgerCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorLedgerCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveConnectorLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveConnectorLedgerBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveConnectorLedger) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveConnectorLedgerRequiredOwnerTeamRule:
    message: str

    def check(self, item: AdaptiveConnectorLedger) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConnectorLedgerValidator:
    """Runs every rule of a adaptive connector ledger."""

    rules: list[AdaptiveConnectorLedgerRule]

    def validate(self, item: AdaptiveConnectorLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveConnectorLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConnectorLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_connector_ledger_validator() -> AdaptiveConnectorLedgerValidator:
    return AdaptiveConnectorLedgerValidator(
        rules=[AdaptiveConnectorLedgerOwnerTeamLengthRule(max_length=80), AdaptiveConnectorLedgerCodeLengthRule(max_length=255), AdaptiveConnectorLedgerCodePrefixRule(prefix="Q"), AdaptiveConnectorLedgerBudgetRangeRule(min=2.7, max=3576.5), AdaptiveConnectorLedgerRequiredOwnerTeamRule(message="adaptive connector ledger needs this field")],
    )


class AdaptiveConnectorLedgerStore(Protocol):
    """Keeps adaptive connector ledgers by code."""

    def find(self, code: str) -> AdaptiveConnectorLedger | None: ...

    def save(self, item: AdaptiveConnectorLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConnectorLedger]: ...


@dataclass
class MemoryAdaptiveConnectorLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConnectorLedger]
    order: list[str]

    def find(self, code: str) -> AdaptiveConnectorLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConnectorLedger) -> None:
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

    def list(self) -> list[AdaptiveConnectorLedger]:
        out: list[AdaptiveConnectorLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_connector_ledger_store() -> AdaptiveConnectorLedgerStore:
    return MemoryAdaptiveConnectorLedgerStore(items={}, order=[])


@dataclass
class CachedAdaptiveConnectorLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConnectorLedgerStore
    entries: dict[str, AdaptiveConnectorLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConnectorLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConnectorLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConnectorLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConnectorLedger]:
        return self.inner.list()


def new_cached_adaptive_connector_ledger_store(
    inner: MemoryAdaptiveConnectorLedgerStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConnectorLedgerStore:
    return CachedAdaptiveConnectorLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConnectorLedgerQuery:
    """Selects adaptive connector ledgers. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConnectorLedger) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConnectorLedger]) -> list[AdaptiveConnectorLedger]:
        matched: list[AdaptiveConnectorLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_connector_ledgers(
    store: AdaptiveConnectorLedgerStore,
    query: AdaptiveConnectorLedgerQuery,
) -> list[AdaptiveConnectorLedger]:
    return query.apply(store.list())


@dataclass
class AdaptiveConnectorLedgerView:
    """How screens and exports show a adaptive connector ledger."""

    code: str
    title_text: str
    batch_size: str
    retries_text: str
    expires_at_text: str
    owner_team_text: str
    budget: str
    revision_text: str
    country: str
    status_label: str


def to_adaptive_connector_ledger_view(item: AdaptiveConnectorLedger) -> AdaptiveConnectorLedgerView:
    return AdaptiveConnectorLedgerView(
        code=truncate(item.code, 80),
        title_text=item.title,
        batch_size=str(item.batch_size),
        retries_text=str(item.retries),
        expires_at_text=str(item.expires_at),
        owner_team_text=item.owner_team,
        budget=format(item.budget, ".2f"),
        revision_text=str(item.revision),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_connector_ledger_views(items: list[AdaptiveConnectorLedger]) -> list[AdaptiveConnectorLedgerView]:
    views: list[AdaptiveConnectorLedgerView] = []
    for item in items:
        views.append(to_adaptive_connector_ledger_view(item))
    return views


def sum_adaptive_connector_ledger_view(view: AdaptiveConnectorLedgerView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_retries = int(view.retries_text)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_batch_size) + float(parsed_retries) + float(parsed_expires_at)


@dataclass
class AdaptiveConnectorLedgerReport:
    """Totals of adaptive connector ledgers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_connector_ledger_report(
    title: str,
    items: list[AdaptiveConnectorLedger],
    clock: Clock,
) -> AdaptiveConnectorLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveConnectorLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveConnectorLedgerWorkflow:
    """Moves adaptive connector ledgers through their life cycle and keeps a journal of what it did."""

    store: AdaptiveConnectorLedgerStore
    validator: AdaptiveConnectorLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive connector ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveConnectorLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive connector ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveConnectorLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_adaptive_connector_ledger_workflow(
    store: AdaptiveConnectorLedgerStore,
    clock: Clock,
) -> AdaptiveConnectorLedgerWorkflow:
    return AdaptiveConnectorLedgerWorkflow(
        store=store,
        validator=default_adaptive_connector_ledger_validator(),
        clock=clock,
        journal=[],
    )


def merge_adaptive_connector_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_connector_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_adaptive_connector_ledger(score: float) -> str:
    """Names the band a adaptive connector ledger score falls in."""
    if score < 1.2:
        return "critical"
    if score < 13.5:
        return "watch"
    if score < 61.8:
        return "low"
    if score < 76.3:
        return "medium"
    return "ok"


def summarize_batched_mapping_profiles_for_ledger(items: list[BatchedMappingProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_adaptive_connector_ledgers_from_profile(
    items: list[BatchedMappingProfile],
) -> list[AdaptiveConnectorLedger]:
    out: list[AdaptiveConnectorLedger] = []
    for item in items:
        derived = new_adaptive_connector_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_adaptive_connector_ledger(item: AdaptiveConnectorLedger) -> float:
    return batched_mapping_profile_weight(6, True)
