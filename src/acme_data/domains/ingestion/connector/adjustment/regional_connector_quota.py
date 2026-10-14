"""Regional connector quotas: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.override_item.backfill_proposal import (
    BackfillProposal,
    backfill_proposal_weight,
)
from acme_data.domains.ingestion.cursor.bundle.cursor_bundle import classify_cursor_bundle
from acme_data.domains.ingestion.cursor.bundle.strict_cursor_variance import StrictCursorVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalConnectorQuotaStatus(StrEnum):
    """Where a regional connector quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalConnectorQuota:
    """A regional connector quota. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    partition: str
    job_id: str
    ends_at: int
    reviewer: str
    maximum: float
    external_ref: str
    timezone: str
    sample_rate: float
    status: RegionalConnectorQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConnectorQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalConnectorQuotaStatus) -> bool:
        match self.status:
            case RegionalConnectorQuotaStatus.PLANNED:
                match next_:
                    case RegionalConnectorQuotaStatus.IN_PROGRESS | RegionalConnectorQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalConnectorQuotaStatus.SCHEDULED:
                return next_ == RegionalConnectorQuotaStatus.IN_PROGRESS
            case RegionalConnectorQuotaStatus.IN_PROGRESS:
                match next_:
                    case RegionalConnectorQuotaStatus.COMPLETED | RegionalConnectorQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalConnectorQuotaStatus.COMPLETED:
                match next_:
                    case RegionalConnectorQuotaStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalConnectorQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional connector quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'regional connector quota'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) * float(self.ends_at), 2)

    def copy(self) -> RegionalConnectorQuota:
        return RegionalConnectorQuota(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            partition=self.partition,
            job_id=self.job_id,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            maximum=self.maximum,
            external_ref=self.external_ref,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_connector_quota(code: str, name: str) -> RegionalConnectorQuota:
    """Starts a regional connector quota in status planned."""
    return RegionalConnectorQuota(
        code=code,
        name=name,
        sequence=0,
        partition="",
        job_id="",
        ends_at=0,
        reviewer="",
        maximum=0.0,
        external_ref="",
        timezone="",
        sample_rate=0.0,
        status=RegionalConnectorQuotaStatus.PLANNED,
    )


class RegionalConnectorQuotaRule(Protocol):
    """A rule a regional connector quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConnectorQuota) -> list[str]: ...


@dataclass
class RegionalConnectorQuotaRequiredJobIdRule:
    message: str

    def check(self, item: RegionalConnectorQuota) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConnectorQuotaCodePrefixRule:
    prefix: str

    def check(self, item: RegionalConnectorQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalConnectorQuotaAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalConnectorQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class RegionalConnectorQuotaPartitionLengthRule:
    max_length: int

    def check(self, item: RegionalConnectorQuota) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConnectorQuotaValidator:
    """Runs every rule of a regional connector quota."""

    rules: list[RegionalConnectorQuotaRule]

    def validate(self, item: RegionalConnectorQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConnectorQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConnectorQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_connector_quota_validator() -> RegionalConnectorQuotaValidator:
    return RegionalConnectorQuotaValidator(
        rules=[RegionalConnectorQuotaRequiredJobIdRule(message="regional connector quota needs this field"), RegionalConnectorQuotaCodePrefixRule(prefix="X"), RegionalConnectorQuotaAllowedNameRule(allowed=["batched", "seasonal"]), RegionalConnectorQuotaPartitionLengthRule(max_length=32)],
    )


class RegionalConnectorQuotaStore(Protocol):
    """Keeps regional connector quotas by code."""

    def find(self, code: str) -> RegionalConnectorQuota | None: ...

    def save(self, item: RegionalConnectorQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConnectorQuota]: ...


@dataclass
class MemoryRegionalConnectorQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConnectorQuota]
    order: list[str]

    def find(self, code: str) -> RegionalConnectorQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConnectorQuota) -> None:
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

    def list(self) -> list[RegionalConnectorQuota]:
        out: list[RegionalConnectorQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_connector_quota_store() -> RegionalConnectorQuotaStore:
    return MemoryRegionalConnectorQuotaStore(items={}, order=[])


@dataclass
class CachedRegionalConnectorQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConnectorQuotaStore
    entries: dict[str, RegionalConnectorQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConnectorQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConnectorQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConnectorQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConnectorQuota]:
        return self.inner.list()


def new_cached_regional_connector_quota_store(
    inner: MemoryRegionalConnectorQuotaStore,
    ttl: int,
    clock: Clock,
) -> RegionalConnectorQuotaStore:
    return CachedRegionalConnectorQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConnectorQuotaQuery:
    """Selects regional connector quotas. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConnectorQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConnectorQuota]) -> list[RegionalConnectorQuota]:
        matched: list[RegionalConnectorQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_connector_quotas(
    store: RegionalConnectorQuotaStore,
    query: RegionalConnectorQuotaQuery,
) -> list[RegionalConnectorQuota]:
    return query.apply(store.list())


class RegionalConnectorQuotaFactor(Protocol):
    """One step of the regional connector quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConnectorQuota, value: float) -> float: ...


@dataclass
class PercentRegionalConnectorQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalConnectorQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalConnectorQuotaSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: RegionalConnectorQuota, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingRegionalConnectorQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConnectorQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalConnectorQuotaEngine:
    """Runs the regional connector quota steps in order and keeps a trace of each."""

    steps: list[RegionalConnectorQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalConnectorQuota) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalConnectorQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_connector_quota_engine() -> RegionalConnectorQuotaEngine:
    return RegionalConnectorQuotaEngine(
        steps=[PercentRegionalConnectorQuotaAdjuster(percent=8.6), RegionalConnectorQuotaSequenceOffsetAdjuster(weight=0.56), RoundingRegionalConnectorQuotaAdjuster(step=0.05)],
        trace=[],
        floor=1.2,
        ceiling=68387.2,
    )


@dataclass
class RegionalConnectorQuotaView:
    """How screens and exports show a regional connector quota."""

    code_text: str
    name_text: str
    sequence: str
    partition: str
    job_id: str
    ends_at: str
    reviewer: str
    maximum: str
    external_ref: str
    timezone: str
    sample_rate: str
    status_label: str


def to_regional_connector_quota_view(item: RegionalConnectorQuota) -> RegionalConnectorQuotaView:
    return RegionalConnectorQuotaView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        sequence=str(item.sequence),
        partition=item.partition,
        job_id=truncate(item.job_id, 64),
        ends_at=str(item.ends_at),
        reviewer=truncate(item.reviewer, 40),
        maximum=format(item.maximum, ".2f"),
        external_ref=item.external_ref,
        timezone=item.timezone,
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_connector_quota_views(items: list[RegionalConnectorQuota]) -> list[RegionalConnectorQuotaView]:
    views: list[RegionalConnectorQuotaView] = []
    for item in items:
        views.append(to_regional_connector_quota_view(item))
    return views


def sum_regional_connector_quota_view(view: RegionalConnectorQuotaView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ends_at = int(view.ends_at)
    parsed_maximum = float(view.maximum)
    return float(parsed_sequence) + float(parsed_ends_at) + parsed_maximum


@dataclass
class RegionalConnectorQuotaReport:
    """Totals of regional connector quotas by name."""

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


def build_regional_connector_quota_report(
    title: str,
    items: list[RegionalConnectorQuota],
    clock: Clock,
) -> RegionalConnectorQuotaReport:
    groups: dict[str, list[RegionalConnectorQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalConnectorQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return RegionalConnectorQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalConnectorQuotaManager:
    """Moves regional connector quotas through their life cycle and keeps a journal of what it did."""

    store: RegionalConnectorQuotaStore
    validator: RegionalConnectorQuotaValidator
    clock: Clock
    journal: list[str]
    engine: RegionalConnectorQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional connector quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConnectorQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional connector quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConnectorQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional connector quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_connector_quota_manager(
    store: RegionalConnectorQuotaStore,
    clock: Clock,
) -> RegionalConnectorQuotaManager:
    return RegionalConnectorQuotaManager(
        store=store,
        validator=default_regional_connector_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_connector_quota_engine(),
    )


def normalize_regional_connector_quota_code(code: str) -> str:
    """Puts a regional connector quota code in its canonical RCQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCQ-"):
        return clean
    return f"RCQ-{clean.replace(' ', '-')}"


def regional_connector_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82189.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82189.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_connector_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_backfill_proposals_for_quota(items: list[BackfillProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_regional_connector_quotas_from_proposal(items: list[BackfillProposal]) -> list[RegionalConnectorQuota]:
    out: list[RegionalConnectorQuota] = []
    for item in items:
        derived = new_regional_connector_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_regional_connector_quota(item: RegionalConnectorQuota) -> float:
    return backfill_proposal_weight(5, True)


def summarize_strict_cursor_variances_for_quota(items: list[StrictCursorVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_regional_connector_quotas_from_variance(
    items: list[StrictCursorVariance],
) -> list[RegionalConnectorQuota]:
    out: list[RegionalConnectorQuota] = []
    for item in items:
        derived = new_regional_connector_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_regional_connector_quota(item: RegionalConnectorQuota) -> str:
    return classify_cursor_bundle(item.net_exposure())
