"""Seasonal storage tier records: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.seasonal_cost_target.global_query_cost_estimate import (
    global_query_cost_estimate_weight,
)
from acme_data.domains.costops.query_cost.seasonal_cost_target.seasonal_query_cost_threshold import (
    SeasonalQueryCostThreshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalStorageTierRecordStatus(StrEnum):
    """Where a seasonal storage tier record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalStorageTierRecord:
    """A seasonal storage tier record as the storage tier team keeps it."""

    code: str
    label: str
    phone: str
    floor_value: float
    owner_team: str
    model_id: str
    status: SeasonalStorageTierRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierRecordStatus) -> bool:
        match self.status:
            case SeasonalStorageTierRecordStatus.PLANNED:
                return next_ == SeasonalStorageTierRecordStatus.CANCELLED
            case SeasonalStorageTierRecordStatus.SCHEDULED:
                return next_ == SeasonalStorageTierRecordStatus.IN_PROGRESS or next_ == SeasonalStorageTierRecordStatus.CANCELLED
            case SeasonalStorageTierRecordStatus.IN_PROGRESS:
                match next_:
                    case SeasonalStorageTierRecordStatus.CANCELLED:
                        return True
                return False
            case SeasonalStorageTierRecordStatus.COMPLETED:
                return next_ == SeasonalStorageTierRecordStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalStorageTierRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> SeasonalStorageTierRecord:
        return SeasonalStorageTierRecord(
            code=self.code,
            label=self.label,
            phone=self.phone,
            floor_value=self.floor_value,
            owner_team=self.owner_team,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_storage_tier_record(code: str, label: str) -> SeasonalStorageTierRecord:
    """Starts a seasonal storage tier record in status planned."""
    return SeasonalStorageTierRecord(
        code=code,
        label=label,
        phone="",
        floor_value=0.0,
        owner_team="",
        model_id="",
        status=SeasonalStorageTierRecordStatus.PLANNED,
    )


class SeasonalStorageTierRecordRule(Protocol):
    """A rule a seasonal storage tier record must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStorageTierRecord) -> list[str]: ...


@dataclass
class SeasonalStorageTierRecordRequiredPhoneRule:
    message: str

    def check(self, item: SeasonalStorageTierRecord) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStorageTierRecordCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalStorageTierRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalStorageTierRecordFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalStorageTierRecord) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class SeasonalStorageTierRecordRequiredOwnerTeamRule:
    message: str

    def check(self, item: SeasonalStorageTierRecord) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStorageTierRecordOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierRecord) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierRecordPhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierRecord) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierRecordValidator:
    """Runs every rule of a seasonal storage tier record."""

    rules: list[SeasonalStorageTierRecordRule]

    def validate(self, item: SeasonalStorageTierRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStorageTierRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStorageTierRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_storage_tier_record_validator() -> SeasonalStorageTierRecordValidator:
    return SeasonalStorageTierRecordValidator(
        rules=[SeasonalStorageTierRecordRequiredPhoneRule(message="seasonal storage tier record needs this field"), SeasonalStorageTierRecordCodePrefixRule(prefix="ACM"), SeasonalStorageTierRecordFloorValueRangeRule(min=9.4, max=66.3), SeasonalStorageTierRecordRequiredOwnerTeamRule(message="seasonal storage tier record needs this field"), SeasonalStorageTierRecordOwnerTeamLengthRule(max_length=120), SeasonalStorageTierRecordPhoneLengthRule(max_length=120)],
    )


class SeasonalStorageTierRecordStore(Protocol):
    """Keeps seasonal storage tier records by code."""

    def find(self, code: str) -> SeasonalStorageTierRecord | None: ...

    def save(self, item: SeasonalStorageTierRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierRecord]: ...


@dataclass
class MemorySeasonalStorageTierRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierRecord]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierRecord) -> None:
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

    def list(self) -> list[SeasonalStorageTierRecord]:
        out: list[SeasonalStorageTierRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_record_store() -> SeasonalStorageTierRecordStore:
    return MemorySeasonalStorageTierRecordStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierRecordStore
    entries: dict[str, SeasonalStorageTierRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierRecord]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_record_store(
    inner: MemorySeasonalStorageTierRecordStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierRecordStore:
    return CachedSeasonalStorageTierRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierRecordQuery:
    """Selects seasonal storage tier records. Empty fields match all."""

    owner_team: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierRecord) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierRecord]) -> list[SeasonalStorageTierRecord]:
        matched: list[SeasonalStorageTierRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_records(
    store: SeasonalStorageTierRecordStore,
    query: SeasonalStorageTierRecordQuery,
) -> list[SeasonalStorageTierRecord]:
    return query.apply(store.list())


@dataclass
class SeasonalStorageTierRecordView:
    """How screens and exports show a seasonal storage tier record."""

    code_text: str
    label: str
    phone: str
    floor_value: str
    owner_team: str
    model_id: str
    status_label: str


def to_seasonal_storage_tier_record_view(item: SeasonalStorageTierRecord) -> SeasonalStorageTierRecordView:
    return SeasonalStorageTierRecordView(
        code_text=item.code,
        label=truncate(item.label, 40),
        phone=truncate(item.phone, 40),
        floor_value=format(item.floor_value, ".2f"),
        owner_team=item.owner_team,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_storage_tier_record_views(
    items: list[SeasonalStorageTierRecord],
) -> list[SeasonalStorageTierRecordView]:
    views: list[SeasonalStorageTierRecordView] = []
    for item in items:
        views.append(to_seasonal_storage_tier_record_view(item))
    return views


def sum_seasonal_storage_tier_record_view(view: SeasonalStorageTierRecordView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class SeasonalStorageTierRecordReport:
    """Totals of seasonal storage tier records by owner team."""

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


def build_seasonal_storage_tier_record_report(
    title: str,
    items: list[SeasonalStorageTierRecord],
    clock: Clock,
) -> SeasonalStorageTierRecordReport:
    groups: dict[str, list[SeasonalStorageTierRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalStorageTierRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalStorageTierRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalStorageTierRecordManager:
    """Moves seasonal storage tier records through their life cycle and keeps a journal of what it did."""

    store: SeasonalStorageTierRecordStore
    validator: SeasonalStorageTierRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier record {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalStorageTierRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal storage tier record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalStorageTierRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_seasonal_storage_tier_record_manager(
    store: SeasonalStorageTierRecordStore,
    clock: Clock,
) -> SeasonalStorageTierRecordManager:
    return SeasonalStorageTierRecordManager(
        store=store,
        validator=default_seasonal_storage_tier_record_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_storage_tier_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86699.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86699.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_storage_tier_record(score: float) -> str:
    """Names the band a seasonal storage tier record score falls in."""
    if score < 11.0:
        return "ok"
    if score < 49.8:
        return "low"
    return "critical"


def seasonal_storage_tier_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_storage_tier_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_seasonal_query_cost_thresholds_for_record(
    items: list[SeasonalQueryCostThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_storage_tier_records_from_threshold(
    items: list[SeasonalQueryCostThreshold],
) -> list[SeasonalStorageTierRecord]:
    out: list[SeasonalStorageTierRecord] = []
    for item in items:
        derived = new_seasonal_storage_tier_record(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_seasonal_storage_tier_record(item: SeasonalStorageTierRecord) -> float:
    return global_query_cost_estimate_weight(5, True)
