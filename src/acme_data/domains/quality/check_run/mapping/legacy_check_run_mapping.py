"""Legacy check run mappings: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCheckRunMappingStatus(StrEnum):
    """Where a legacy check run mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCheckRunMapping:
    """A legacy check run mapping as the check run team keeps it."""

    code: str
    label: str
    owner_id: str
    description: str
    column: str
    revision: int
    status: LegacyCheckRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunMappingStatus) -> bool:
        match self.status:
            case LegacyCheckRunMappingStatus.PROPOSED:
                match next_:
                    case LegacyCheckRunMappingStatus.APPROVED:
                        return True
                return False
            case LegacyCheckRunMappingStatus.APPROVED:
                return next_ == LegacyCheckRunMappingStatus.WITHDRAWN
            case LegacyCheckRunMappingStatus.REJECTED:
                return next_ == LegacyCheckRunMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyCheckRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> LegacyCheckRunMapping:
        return LegacyCheckRunMapping(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            description=self.description,
            column=self.column,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_check_run_mapping(code: str, label: str) -> LegacyCheckRunMapping:
    """Starts a legacy check run mapping in status proposed."""
    return LegacyCheckRunMapping(
        code=code,
        label=label,
        owner_id="",
        description="",
        column="",
        revision=0,
        status=LegacyCheckRunMappingStatus.PROPOSED,
    )


class LegacyCheckRunMappingRule(Protocol):
    """A rule a legacy check run mapping must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunMapping) -> list[str]: ...


@dataclass
class LegacyCheckRunMappingRequiredCodeRule:
    message: str

    def check(self, item: LegacyCheckRunMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunMappingOwnerIdLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunMapping) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunMappingLabelLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunMappingCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCheckRunMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCheckRunMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyCheckRunMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class LegacyCheckRunMappingRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyCheckRunMapping) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunMappingValidator:
    """Runs every rule of a legacy check run mapping."""

    rules: list[LegacyCheckRunMappingRule]

    def validate(self, item: LegacyCheckRunMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCheckRunMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_mapping_validator() -> LegacyCheckRunMappingValidator:
    return LegacyCheckRunMappingValidator(
        rules=[LegacyCheckRunMappingRequiredCodeRule(message="legacy check run mapping needs an entry"), LegacyCheckRunMappingOwnerIdLengthRule(max_length=16), LegacyCheckRunMappingLabelLengthRule(max_length=86400), LegacyCheckRunMappingCodeLengthRule(max_length=255), LegacyCheckRunMappingAllowedCodeRule(allowed=["legacy", "manual", "regional"]), LegacyCheckRunMappingRequiredOwnerIdRule(message="legacy check run mapping needs this field")],
    )


class LegacyCheckRunMappingStore(Protocol):
    """Keeps legacy check run mappings by code."""

    def find(self, code: str) -> LegacyCheckRunMapping | None: ...

    def save(self, item: LegacyCheckRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCheckRunMapping]: ...


@dataclass
class MemoryLegacyCheckRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCheckRunMapping]
    order: list[str]

    def find(self, code: str) -> LegacyCheckRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCheckRunMapping) -> None:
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

    def list(self) -> list[LegacyCheckRunMapping]:
        out: list[LegacyCheckRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_check_run_mapping_store() -> LegacyCheckRunMappingStore:
    return MemoryLegacyCheckRunMappingStore(items={}, order=[])


@dataclass
class CachedLegacyCheckRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCheckRunMappingStore
    entries: dict[str, LegacyCheckRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCheckRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCheckRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCheckRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCheckRunMapping]:
        return self.inner.list()


def new_cached_legacy_check_run_mapping_store(
    inner: MemoryLegacyCheckRunMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyCheckRunMappingStore:
    return CachedLegacyCheckRunMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCheckRunMappingQuery:
    """Selects legacy check run mappings. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCheckRunMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCheckRunMapping]) -> list[LegacyCheckRunMapping]:
        matched: list[LegacyCheckRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_check_run_mappings(
    store: LegacyCheckRunMappingStore,
    query: LegacyCheckRunMappingQuery,
) -> list[LegacyCheckRunMapping]:
    return query.apply(store.list())


@dataclass
class LegacyCheckRunMappingView:
    """How screens and exports show a legacy check run mapping."""

    code: str
    label: str
    owner_id: str
    description: str
    column: str
    revision: str
    status_label: str


def to_legacy_check_run_mapping_view(item: LegacyCheckRunMapping) -> LegacyCheckRunMappingView:
    return LegacyCheckRunMappingView(
        code=item.code,
        label=truncate(item.label, 40),
        owner_id=truncate(item.owner_id, 64),
        description=item.description,
        column=item.column,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_check_run_mapping_views(items: list[LegacyCheckRunMapping]) -> list[LegacyCheckRunMappingView]:
    views: list[LegacyCheckRunMappingView] = []
    for item in items:
        views.append(to_legacy_check_run_mapping_view(item))
    return views


def sum_legacy_check_run_mapping_view(view: LegacyCheckRunMappingView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class LegacyCheckRunMappingReport:
    """Totals of legacy check run mappings by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_check_run_mapping_report(
    title: str,
    items: list[LegacyCheckRunMapping],
    clock: Clock,
) -> LegacyCheckRunMappingReport:
    groups: dict[str, list[LegacyCheckRunMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCheckRunMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyCheckRunMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCheckRunMappingManager:
    """Moves legacy check run mappings through their life cycle and keeps a journal of what it did."""

    store: LegacyCheckRunMappingStore
    validator: LegacyCheckRunMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCheckRunMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCheckRunMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_legacy_check_run_mapping_manager(
    store: LegacyCheckRunMappingStore,
    clock: Clock,
) -> LegacyCheckRunMappingManager:
    return LegacyCheckRunMappingManager(
        store=store,
        validator=default_legacy_check_run_mapping_validator(),
        clock=clock,
        journal=[],
    )


def legacy_check_run_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def legacy_check_run_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
