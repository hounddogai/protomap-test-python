"""Capped cursor variances: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.ledger.connector_ledger import connector_ledger_weight
from acme_data.domains.ingestion.connector.ledger.scheduled_connector_checkpoint import ScheduledConnectorCheckpoint
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedCursorVarianceStatus(StrEnum):
    """Where a capped cursor variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedCursorVariance:
    """A capped cursor variance. Its code is unique within a tenant."""

    code: str
    label: str
    owner_team: str
    budget: float
    row_count: int
    region: str
    window_days: int
    watermark: int
    bytes_scanned: int
    status: CappedCursorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCursorVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedCursorVarianceStatus) -> bool:
        match self.status:
            case CappedCursorVarianceStatus.DRAFT:
                return next_ == CappedCursorVarianceStatus.ACTIVE or next_ == CappedCursorVarianceStatus.SUSPENDED
            case CappedCursorVarianceStatus.PENDING:
                match next_:
                    case CappedCursorVarianceStatus.ACTIVE | CappedCursorVarianceStatus.CLOSED:
                        return True
                return False
            case CappedCursorVarianceStatus.ACTIVE:
                match next_:
                    case CappedCursorVarianceStatus.SUSPENDED | CappedCursorVarianceStatus.CLOSED:
                        return True
                return False
            case CappedCursorVarianceStatus.SUSPENDED:
                return next_ == CappedCursorVarianceStatus.CLOSED
        return False

    def move_to(self, next_: CappedCursorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cursor variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped cursor variance'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.budget - float(self.row_count), 2)

    def copy(self) -> CappedCursorVariance:
        return CappedCursorVariance(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            budget=self.budget,
            row_count=self.row_count,
            region=self.region,
            window_days=self.window_days,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_cursor_variance(code: str, label: str) -> CappedCursorVariance:
    """Starts a capped cursor variance in status draft."""
    return CappedCursorVariance(
        code=code,
        label=label,
        owner_team="",
        budget=0.0,
        row_count=0,
        region="",
        window_days=0,
        watermark=0,
        bytes_scanned=0,
        status=CappedCursorVarianceStatus.DRAFT,
    )


class CappedCursorVarianceRule(Protocol):
    """A rule a capped cursor variance must pass. Check returns its problems, or none."""

    def check(self, item: CappedCursorVariance) -> list[str]: ...


@dataclass
class CappedCursorVarianceRegionLengthRule:
    max_length: int

    def check(self, item: CappedCursorVariance) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCursorVarianceRequiredOwnerTeamRule:
    message: str

    def check(self, item: CappedCursorVariance) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorVarianceRequiredRegionRule:
    message: str

    def check(self, item: CappedCursorVariance) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorVarianceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CappedCursorVariance) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCursorVarianceValidator:
    """Runs every rule of a capped cursor variance."""

    rules: list[CappedCursorVarianceRule]

    def validate(self, item: CappedCursorVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCursorVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCursorVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cursor_variance_validator() -> CappedCursorVarianceValidator:
    return CappedCursorVarianceValidator(
        rules=[CappedCursorVarianceRegionLengthRule(max_length=80), CappedCursorVarianceRequiredOwnerTeamRule(message="capped cursor variance needs an entry"), CappedCursorVarianceRequiredRegionRule(message="capped cursor variance needs this field"), CappedCursorVarianceOwnerTeamLengthRule(max_length=3600)],
    )


class CappedCursorVarianceStore(Protocol):
    """Keeps capped cursor variances by code."""

    def find(self, code: str) -> CappedCursorVariance | None: ...

    def save(self, item: CappedCursorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCursorVariance]: ...


@dataclass
class MemoryCappedCursorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCursorVariance]
    order: list[str]

    def find(self, code: str) -> CappedCursorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCursorVariance) -> None:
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

    def list(self) -> list[CappedCursorVariance]:
        out: list[CappedCursorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cursor_variance_store() -> CappedCursorVarianceStore:
    return MemoryCappedCursorVarianceStore(items={}, order=[])


@dataclass
class CachedCappedCursorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCursorVarianceStore
    entries: dict[str, CappedCursorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCursorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCursorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCursorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCursorVariance]:
        return self.inner.list()


def new_cached_capped_cursor_variance_store(
    inner: MemoryCappedCursorVarianceStore,
    ttl: int,
    clock: Clock,
) -> CappedCursorVarianceStore:
    return CachedCappedCursorVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCursorVarianceQuery:
    """Selects capped cursor variances. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCursorVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCursorVariance]) -> list[CappedCursorVariance]:
        matched: list[CappedCursorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cursor_variances(
    store: CappedCursorVarianceStore,
    query: CappedCursorVarianceQuery,
) -> list[CappedCursorVariance]:
    return query.apply(store.list())


@dataclass
class CappedCursorVarianceView:
    """How screens and exports show a capped cursor variance."""

    code_text: str
    label_text: str
    owner_team_text: str
    budget: str
    row_count: str
    region: str
    window_days: str
    watermark: str
    bytes_scanned_text: str
    status_label: str


def to_capped_cursor_variance_view(item: CappedCursorVariance) -> CappedCursorVarianceView:
    return CappedCursorVarianceView(
        code_text=item.code,
        label_text=item.label,
        owner_team_text=item.owner_team,
        budget=format(item.budget, ".2f"),
        row_count=str(item.row_count),
        region=truncate(item.region, 40),
        window_days=str(item.window_days),
        watermark=str(item.watermark),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_capped_cursor_variance_views(items: list[CappedCursorVariance]) -> list[CappedCursorVarianceView]:
    views: list[CappedCursorVarianceView] = []
    for item in items:
        views.append(to_capped_cursor_variance_view(item))
    return views


def sum_capped_cursor_variance_view(view: CappedCursorVarianceView) -> float:
    parsed_budget = float(view.budget)
    parsed_row_count = int(view.row_count)
    parsed_window_days = int(view.window_days)
    return parsed_budget + float(parsed_row_count) + float(parsed_window_days)


@dataclass
class CappedCursorVarianceWorkflow:
    """Moves capped cursor variances through their life cycle and keeps a journal of what it did."""

    store: CappedCursorVarianceStore
    validator: CappedCursorVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCursorVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cursor variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCursorVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_cursor_variance_workflow(
    store: CappedCursorVarianceStore,
    clock: Clock,
) -> CappedCursorVarianceWorkflow:
    return CappedCursorVarianceWorkflow(
        store=store,
        validator=default_capped_cursor_variance_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_cursor_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-cursor-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_cursor_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_cursor_variance_code(code: str) -> str:
    """Puts a capped cursor variance code in its canonical CCV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCV-"):
        return clean
    return f"CCV-{clean.replace(' ', '-')}"


def summarize_scheduled_connector_checkpoints_for_variance(
    items: list[ScheduledConnectorCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_capped_cursor_variances_from_checkpoint(
    items: list[ScheduledConnectorCheckpoint],
) -> list[CappedCursorVariance]:
    out: list[CappedCursorVariance] = []
    for item in items:
        derived = new_capped_cursor_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_capped_cursor_variance(item: CappedCursorVariance) -> float:
    return connector_ledger_weight(9, True)
