"""Regional partition plan notices: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalPartitionPlanNoticeStatus(StrEnum):
    """Where a regional partition plan notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalPartitionPlanNotice:
    """A regional partition plan notice. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    revision: int
    label: str
    unit: str
    created_at: int
    status: RegionalPartitionPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPartitionPlanNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalPartitionPlanNoticeStatus) -> bool:
        match self.status:
            case RegionalPartitionPlanNoticeStatus.NEW:
                match next_:
                    case RegionalPartitionPlanNoticeStatus.RUNNING | RegionalPartitionPlanNoticeStatus.DONE:
                        return True
                return False
            case RegionalPartitionPlanNoticeStatus.QUEUED:
                match next_:
                    case RegionalPartitionPlanNoticeStatus.RUNNING | RegionalPartitionPlanNoticeStatus.FAILED:
                        return True
                return False
            case RegionalPartitionPlanNoticeStatus.RUNNING:
                match next_:
                    case RegionalPartitionPlanNoticeStatus.DONE:
                        return True
                return False
            case RegionalPartitionPlanNoticeStatus.DONE:
                match next_:
                    case RegionalPartitionPlanNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalPartitionPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional partition plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.created_at) + float(self.revision), 2)

    def copy(self) -> RegionalPartitionPlanNotice:
        return RegionalPartitionPlanNotice(
            code=self.code,
            name=self.name,
            title=self.title,
            revision=self.revision,
            label=self.label,
            unit=self.unit,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_partition_plan_notice(code: str, name: str) -> RegionalPartitionPlanNotice:
    """Starts a regional partition plan notice in status new."""
    return RegionalPartitionPlanNotice(
        code=code,
        name=name,
        title="",
        revision=0,
        label="",
        unit="",
        created_at=0,
        status=RegionalPartitionPlanNoticeStatus.NEW,
    )


class RegionalPartitionPlanNoticeRule(Protocol):
    """A rule a regional partition plan notice must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]: ...


@dataclass
class RegionalPartitionPlanNoticeRequiredCodeRule:
    message: str

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanNoticeCodePrefixRule:
    prefix: str

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalPartitionPlanNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RegionalPartitionPlanNoticeCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalPartitionPlanNoticeLabelLengthRule:
    max_length: int

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPartitionPlanNoticeRequiredNameRule:
    message: str

    def check(self, item: RegionalPartitionPlanNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanNoticeValidator:
    """Runs every rule of a regional partition plan notice."""

    rules: list[RegionalPartitionPlanNoticeRule]

    def validate(self, item: RegionalPartitionPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalPartitionPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPartitionPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_partition_plan_notice_validator() -> RegionalPartitionPlanNoticeValidator:
    return RegionalPartitionPlanNoticeValidator(
        rules=[RegionalPartitionPlanNoticeRequiredCodeRule(message="regional partition plan notice needs an entry"), RegionalPartitionPlanNoticeCodePrefixRule(prefix="REF"), RegionalPartitionPlanNoticeAllowedCodeRule(allowed=["manual", "lenient"]), RegionalPartitionPlanNoticeCreatedAtRangeRule(min=32, max=1000), RegionalPartitionPlanNoticeLabelLengthRule(max_length=255), RegionalPartitionPlanNoticeRequiredNameRule(message="regional partition plan notice needs this field")],
    )


class RegionalPartitionPlanNoticeStore(Protocol):
    """Keeps regional partition plan notices by code."""

    def find(self, code: str) -> RegionalPartitionPlanNotice | None: ...

    def save(self, item: RegionalPartitionPlanNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalPartitionPlanNotice]: ...


@dataclass
class MemoryRegionalPartitionPlanNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalPartitionPlanNotice]
    order: list[str]

    def find(self, code: str) -> RegionalPartitionPlanNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalPartitionPlanNotice) -> None:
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

    def list(self) -> list[RegionalPartitionPlanNotice]:
        out: list[RegionalPartitionPlanNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_partition_plan_notice_store() -> RegionalPartitionPlanNoticeStore:
    return MemoryRegionalPartitionPlanNoticeStore(items={}, order=[])


@dataclass
class CachedRegionalPartitionPlanNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalPartitionPlanNoticeStore
    entries: dict[str, RegionalPartitionPlanNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalPartitionPlanNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalPartitionPlanNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalPartitionPlanNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalPartitionPlanNotice]:
        return self.inner.list()


def new_cached_regional_partition_plan_notice_store(
    inner: MemoryRegionalPartitionPlanNoticeStore,
    ttl: int,
    clock: Clock,
) -> RegionalPartitionPlanNoticeStore:
    return CachedRegionalPartitionPlanNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalPartitionPlanNoticeQuery:
    """Selects regional partition plan notices. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalPartitionPlanNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalPartitionPlanNotice]) -> list[RegionalPartitionPlanNotice]:
        matched: list[RegionalPartitionPlanNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_partition_plan_notices(
    store: RegionalPartitionPlanNoticeStore,
    query: RegionalPartitionPlanNoticeQuery,
) -> list[RegionalPartitionPlanNotice]:
    return query.apply(store.list())


@dataclass
class RegionalPartitionPlanNoticeView:
    """How screens and exports show a regional partition plan notice."""

    code: str
    name: str
    title: str
    revision: str
    label: str
    unit_text: str
    created_at: str
    status_label: str


def to_regional_partition_plan_notice_view(item: RegionalPartitionPlanNotice) -> RegionalPartitionPlanNoticeView:
    return RegionalPartitionPlanNoticeView(
        code=truncate(item.code, 64),
        name=item.name,
        title=truncate(item.title, 80),
        revision=str(item.revision),
        label=truncate(item.label, 40),
        unit_text=item.unit,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_partition_plan_notice_views(
    items: list[RegionalPartitionPlanNotice],
) -> list[RegionalPartitionPlanNoticeView]:
    views: list[RegionalPartitionPlanNoticeView] = []
    for item in items:
        views.append(to_regional_partition_plan_notice_view(item))
    return views


def sum_regional_partition_plan_notice_view(view: RegionalPartitionPlanNoticeView) -> float:
    parsed_revision = int(view.revision)
    parsed_created_at = int(view.created_at)
    return float(parsed_revision) + float(parsed_created_at)


@dataclass
class RegionalPartitionPlanNoticeReport:
    """Totals of regional partition plan notices by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_partition_plan_notice_report(
    title: str,
    items: list[RegionalPartitionPlanNotice],
    clock: Clock,
) -> RegionalPartitionPlanNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalPartitionPlanNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalPartitionPlanNoticeCoordinator:
    """Moves regional partition plan notices through their life cycle and keeps a journal of what it did."""

    store: RegionalPartitionPlanNoticeStore
    validator: RegionalPartitionPlanNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalPartitionPlanNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional partition plan notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalPartitionPlanNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_partition_plan_notice_coordinator(
    store: RegionalPartitionPlanNoticeStore,
    clock: Clock,
) -> RegionalPartitionPlanNoticeCoordinator:
    return RegionalPartitionPlanNoticeCoordinator(
        store=store,
        validator=default_regional_partition_plan_notice_validator(),
        clock=clock,
        journal=[],
    )


def regional_partition_plan_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_partition_plan_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
