"""Manual access request variances: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.rule_cycle.default_masking_rule_snapshot import (
    DefaultMaskingRuleSnapshot,
)
from acme_data.domains.governance.masking_rule.rule_cycle.tiered_masking_rule_cycle import (
    tiered_masking_rule_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualAccessRequestVarianceStatus(StrEnum):
    """Where a manual access request variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualAccessRequestVariance:
    """A manual access request variance. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    owner_team: str
    cost: float
    rate: float
    floor_value: float
    channel: str
    status: ManualAccessRequestVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAccessRequestVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualAccessRequestVarianceStatus) -> bool:
        match self.status:
            case ManualAccessRequestVarianceStatus.CREATED:
                match next_:
                    case ManualAccessRequestVarianceStatus.VALIDATED | ManualAccessRequestVarianceStatus.PUBLISHED:
                        return True
                return False
            case ManualAccessRequestVarianceStatus.VALIDATED:
                match next_:
                    case ManualAccessRequestVarianceStatus.PUBLISHED:
                        return True
                return False
            case ManualAccessRequestVarianceStatus.PUBLISHED:
                match next_:
                    case ManualAccessRequestVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAccessRequestVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual access request variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual access request variance'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.cost * self.null_ratio, 2)

    def copy(self) -> ManualAccessRequestVariance:
        return ManualAccessRequestVariance(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            cost=self.cost,
            rate=self.rate,
            floor_value=self.floor_value,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_access_request_variance(code: str, title: str) -> ManualAccessRequestVariance:
    """Starts a manual access request variance in status created."""
    return ManualAccessRequestVariance(
        code=code,
        title=title,
        null_ratio=0.0,
        owner_team="",
        cost=0.0,
        rate=0.0,
        floor_value=0.0,
        channel="",
        status=ManualAccessRequestVarianceStatus.CREATED,
    )


class ManualAccessRequestVarianceRule(Protocol):
    """A rule a manual access request variance must pass. Check returns its problems, or none."""

    def check(self, item: ManualAccessRequestVariance) -> list[str]: ...


@dataclass
class ManualAccessRequestVarianceChannelLengthRule:
    max_length: int

    def check(self, item: ManualAccessRequestVariance) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAccessRequestVarianceNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualAccessRequestVariance) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualAccessRequestVarianceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ManualAccessRequestVariance) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ManualAccessRequestVarianceTitleLengthRule:
    max_length: int

    def check(self, item: ManualAccessRequestVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAccessRequestVarianceRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualAccessRequestVariance) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ManualAccessRequestVarianceValidator:
    """Runs every rule of a manual access request variance."""

    rules: list[ManualAccessRequestVarianceRule]

    def validate(self, item: ManualAccessRequestVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualAccessRequestVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAccessRequestVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_access_request_variance_validator() -> ManualAccessRequestVarianceValidator:
    return ManualAccessRequestVarianceValidator(
        rules=[ManualAccessRequestVarianceChannelLengthRule(max_length=255), ManualAccessRequestVarianceNullRatioRangeRule(min=3.7, max=2392.0), ManualAccessRequestVarianceFloorValueRangeRule(min=1.7, max=1934.2), ManualAccessRequestVarianceTitleLengthRule(max_length=86400), ManualAccessRequestVarianceRateRangeRule(min=9.9, max=1342.2)],
    )


class ManualAccessRequestVarianceStore(Protocol):
    """Keeps manual access request variances by code."""

    def find(self, code: str) -> ManualAccessRequestVariance | None: ...

    def save(self, item: ManualAccessRequestVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAccessRequestVariance]: ...


@dataclass
class MemoryManualAccessRequestVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAccessRequestVariance]
    order: list[str]

    def find(self, code: str) -> ManualAccessRequestVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAccessRequestVariance) -> None:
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

    def list(self) -> list[ManualAccessRequestVariance]:
        out: list[ManualAccessRequestVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_access_request_variance_store() -> ManualAccessRequestVarianceStore:
    return MemoryManualAccessRequestVarianceStore(items={}, order=[])


@dataclass
class CachedManualAccessRequestVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAccessRequestVarianceStore
    entries: dict[str, ManualAccessRequestVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAccessRequestVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAccessRequestVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAccessRequestVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAccessRequestVariance]:
        return self.inner.list()


def new_cached_manual_access_request_variance_store(
    inner: MemoryManualAccessRequestVarianceStore,
    ttl: int,
    clock: Clock,
) -> ManualAccessRequestVarianceStore:
    return CachedManualAccessRequestVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAccessRequestVarianceQuery:
    """Selects manual access request variances. Empty fields match all."""

    owner_team: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAccessRequestVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAccessRequestVariance]) -> list[ManualAccessRequestVariance]:
        matched: list[ManualAccessRequestVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_access_request_variances(
    store: ManualAccessRequestVarianceStore,
    query: ManualAccessRequestVarianceQuery,
) -> list[ManualAccessRequestVariance]:
    return query.apply(store.list())


@dataclass
class ManualAccessRequestVarianceView:
    """How screens and exports show a manual access request variance."""

    code_text: str
    title_text: str
    null_ratio: str
    owner_team: str
    cost_text: str
    rate: str
    floor_value: str
    channel: str
    status_label: str


def to_manual_access_request_variance_view(item: ManualAccessRequestVariance) -> ManualAccessRequestVarianceView:
    return ManualAccessRequestVarianceView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        owner_team=item.owner_team,
        cost_text=format(item.cost, ".2f"),
        rate=format(item.rate, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_manual_access_request_variance_views(
    items: list[ManualAccessRequestVariance],
) -> list[ManualAccessRequestVarianceView]:
    views: list[ManualAccessRequestVarianceView] = []
    for item in items:
        views.append(to_manual_access_request_variance_view(item))
    return views


def sum_manual_access_request_variance_view(view: ManualAccessRequestVarianceView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_cost = float(view.cost_text)
    parsed_rate = float(view.rate)
    return parsed_null_ratio + parsed_cost + parsed_rate


@dataclass
class ManualAccessRequestVarianceReport:
    """Totals of manual access request variances by owner team."""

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


def build_manual_access_request_variance_report(
    title: str,
    items: list[ManualAccessRequestVariance],
    clock: Clock,
) -> ManualAccessRequestVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualAccessRequestVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualAccessRequestVarianceService:
    """Moves manual access request variances through their life cycle and keeps a journal of what it did."""

    store: ManualAccessRequestVarianceStore
    validator: ManualAccessRequestVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAccessRequestVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAccessRequestVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_manual_access_request_variance_service(
    store: ManualAccessRequestVarianceStore,
    clock: Clock,
) -> ManualAccessRequestVarianceService:
    return ManualAccessRequestVarianceService(
        store=store,
        validator=default_manual_access_request_variance_validator(),
        clock=clock,
        journal=[],
    )


def manual_access_request_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_access_request_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_masking_rule_snapshots_for_variance(
    items: list[DefaultMaskingRuleSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_manual_access_request_variances_from_snapshot(
    items: list[DefaultMaskingRuleSnapshot],
) -> list[ManualAccessRequestVariance]:
    out: list[ManualAccessRequestVariance] = []
    for item in items:
        derived = new_manual_access_request_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_manual_access_request_variance(item: ManualAccessRequestVariance) -> float:
    return tiered_masking_rule_cycle_weight(6, True)
