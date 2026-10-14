"""Mapping groups: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_adjustment.manual_connector_adjustment import (
    ManualConnectorAdjustment,
)
from acme_data.domains.ingestion.connector.connector_adjustment.seasonal_connector_request import (
    seasonal_connector_request_bucket,
)
from acme_data.domains.ingestion.mapping.budget.primary_mapping_window import PrimaryMappingWindow
from acme_data.domains.ingestion.mapping.budget.rolling_mapping_policy import classify_rolling_mapping_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingGroupStatus(StrEnum):
    """Where a mapping group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MappingGroup:
    """A mapping group. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    bytes_scanned: int
    owner_id: str
    duration_minutes: int
    country: str
    category: str
    watermark: int
    notes: str
    dataset_id: str
    status: MappingGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MappingGroupStatus) -> bool:
        match self.status:
            case MappingGroupStatus.REQUESTED:
                return next_ == MappingGroupStatus.GRANTED
            case MappingGroupStatus.GRANTED:
                match next_:
                    case MappingGroupStatus.REVOKED | MappingGroupStatus.EXPIRED:
                        return True
                return False
            case MappingGroupStatus.REVOKED:
                return next_ == MappingGroupStatus.EXPIRED
        return False

    def move_to(self, next_: MappingGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.bytes_scanned), 2)

    def copy(self) -> MappingGroup:
        return MappingGroup(
            code=self.code,
            label=self.label,
            approved=self.approved,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            country=self.country,
            category=self.category,
            watermark=self.watermark,
            notes=self.notes,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_mapping_group(code: str, label: str) -> MappingGroup:
    """Starts a mapping group in status requested."""
    return MappingGroup(
        code=code,
        label=label,
        approved=False,
        bytes_scanned=0,
        owner_id="",
        duration_minutes=0,
        country="",
        category="",
        watermark=0,
        notes="",
        dataset_id="",
        status=MappingGroupStatus.REQUESTED,
    )


class MappingGroupRule(Protocol):
    """A rule a mapping group must pass. Check returns its problems, or none."""

    def check(self, item: MappingGroup) -> list[str]: ...


@dataclass
class MappingGroupRequiredCodeRule:
    message: str

    def check(self, item: MappingGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingGroupRequiredLabelRule:
    message: str

    def check(self, item: MappingGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingGroupRequiredOwnerIdRule:
    message: str

    def check(self, item: MappingGroup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingGroupApprovedGuardRule:
    limit: int

    def check(self, item: MappingGroup) -> list[str]:
        if item.approved and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while approved"]
        return []


@dataclass
class MappingGroupOwnerIdLengthRule:
    max_length: int

    def check(self, item: MappingGroup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingGroupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MappingGroup) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class MappingGroupValidator:
    """Runs every rule of a mapping group."""

    rules: list[MappingGroupRule]

    def validate(self, item: MappingGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_group_validator() -> MappingGroupValidator:
    return MappingGroupValidator(
        rules=[MappingGroupRequiredCodeRule(message="mapping group needs a value"), MappingGroupRequiredLabelRule(message="mapping group needs this field"), MappingGroupRequiredOwnerIdRule(message="mapping group needs a value"), MappingGroupApprovedGuardRule(limit=86400), MappingGroupOwnerIdLengthRule(max_length=255), MappingGroupDurationMinutesRangeRule(min=255, max=86400)],
    )


class MappingGroupStore(Protocol):
    """Keeps mapping groups by code."""

    def find(self, code: str) -> MappingGroup | None: ...

    def save(self, item: MappingGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingGroup]: ...


@dataclass
class MemoryMappingGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingGroup]
    order: list[str]

    def find(self, code: str) -> MappingGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingGroup) -> None:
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

    def list(self) -> list[MappingGroup]:
        out: list[MappingGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_group_store() -> MappingGroupStore:
    return MemoryMappingGroupStore(items={}, order=[])


@dataclass
class CachedMappingGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingGroupStore
    entries: dict[str, MappingGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingGroup]:
        return self.inner.list()


def new_cached_mapping_group_store(inner: MemoryMappingGroupStore, ttl: int, clock: Clock) -> MappingGroupStore:
    return CachedMappingGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingGroupQuery:
    """Selects mapping groups. Empty fields match all."""

    country: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingGroup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingGroup]) -> list[MappingGroup]:
        matched: list[MappingGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_groups(store: MappingGroupStore, query: MappingGroupQuery) -> list[MappingGroup]:
    return query.apply(store.list())


class MappingGroupAdjuster(Protocol):
    """One step of the mapping group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingGroup, value: float) -> float: ...


@dataclass
class MinimumMappingGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MappingGroupBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: MappingGroup, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CountryMappingGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: MappingGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMappingGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingMappingGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMappingGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingGroupEngine:
    """Runs the mapping group steps in order and keeps a trace of each."""

    steps: list[MappingGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingGroup) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[MappingGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_group_engine() -> MappingGroupEngine:
    return MappingGroupEngine(
        steps=[MinimumMappingGroupAdjuster(minimum=45.6), MappingGroupBytesScannedOffsetAdjuster(weight=1.77), CountryMappingGroupAdjuster(factors={"north": 1.02, "online": 0.8, "central": 0.8}), CapMappingGroupAdjuster(cap=9606.0), RoundingMappingGroupAdjuster(step=0.25), PercentMappingGroupAdjuster(percent=-12.2)],
        trace=[],
        floor=4.3,
        ceiling=48883.5,
    )


@dataclass
class MappingGroupReport:
    """Totals of mapping groups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_mapping_group_report(title: str, items: list[MappingGroup], clock: Clock) -> MappingGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return MappingGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingGroupWorkflow:
    """Moves mapping groups through their life cycle and keeps a journal of what it did."""

    store: MappingGroupStore
    validator: MappingGroupValidator
    clock: Clock
    journal: list[str]
    engine: MappingGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping group {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_mapping_group_workflow(store: MappingGroupStore, clock: Clock) -> MappingGroupWorkflow:
    return MappingGroupWorkflow(
        store=store,
        validator=default_mapping_group_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_group_engine(),
    )


def classify_mapping_group(score: float) -> str:
    """Names the band a mapping group score falls in."""
    if score < 27.4:
        return "ok"
    if score < 31.0:
        return "elevated"
    if score < 62.7:
        return "watch"
    if score < 91.3:
        return "low"
    return "minimal"


def mapping_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_mapping_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_mapping_windows_for_group(items: list[PrimaryMappingWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_mapping_groups_from_window(items: list[PrimaryMappingWindow]) -> list[MappingGroup]:
    out: list[MappingGroup] = []
    for item in items:
        derived = new_mapping_group(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_mapping_group(item: MappingGroup) -> str:
    return classify_rolling_mapping_policy(item.net_volume())


def summarize_manual_connector_adjustments_for_group(items: list[ManualConnectorAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_mapping_groups_from_adjustment(items: list[ManualConnectorAdjustment]) -> list[MappingGroup]:
    out: list[MappingGroup] = []
    for item in items:
        derived = new_mapping_group(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_mapping_group(item: MappingGroup) -> str:
    return seasonal_connector_request_bucket(item.net_volume())
