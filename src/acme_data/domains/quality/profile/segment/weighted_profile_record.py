"""Weighted profile records: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.slot.regional_profile_rollup import (
    RegionalProfileRollup,
    classify_regional_profile_rollup,
)
from acme_data.domains.quality.quarantine.request.quarantine_checkpoint import normalize_quarantine_checkpoint_code
from acme_data.domains.quality.quarantine.request.strict_quarantine_agreement import StrictQuarantineAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedProfileRecordStatus(StrEnum):
    """Where a weighted profile record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedProfileRecord:
    """A weighted profile record as the profile team keeps it."""

    code: str
    label: str
    row_count: int
    tags: list[str]
    attempts: int
    status: WeightedProfileRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedProfileRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedProfileRecordStatus) -> bool:
        match self.status:
            case WeightedProfileRecordStatus.CREATED:
                match next_:
                    case WeightedProfileRecordStatus.VALIDATED | WeightedProfileRecordStatus.RETIRED:
                        return True
                return False
            case WeightedProfileRecordStatus.VALIDATED:
                return next_ == WeightedProfileRecordStatus.RETIRED
            case WeightedProfileRecordStatus.PUBLISHED:
                return next_ == WeightedProfileRecordStatus.RETIRED
        return False

    def move_to(self, next_: WeightedProfileRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted profile record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.row_count) - float(self.attempts), 2)

    def copy(self) -> WeightedProfileRecord:
        return WeightedProfileRecord(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            tags=self.tags,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_profile_record(code: str, label: str) -> WeightedProfileRecord:
    """Starts a weighted profile record in status created."""
    return WeightedProfileRecord(
        code=code,
        label=label,
        row_count=0,
        tags=[],
        attempts=0,
        status=WeightedProfileRecordStatus.CREATED,
    )


class WeightedProfileRecordRule(Protocol):
    """A rule a weighted profile record must pass. Check returns its problems, or none."""

    def check(self, item: WeightedProfileRecord) -> list[str]: ...


@dataclass
class WeightedProfileRecordRequiredLabelRule:
    message: str

    def check(self, item: WeightedProfileRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedProfileRecordRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedProfileRecord) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedProfileRecordCodeLengthRule:
    max_length: int

    def check(self, item: WeightedProfileRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedProfileRecordRequiredCodeRule:
    message: str

    def check(self, item: WeightedProfileRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedProfileRecordTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: WeightedProfileRecord) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class WeightedProfileRecordLabelLengthRule:
    max_length: int

    def check(self, item: WeightedProfileRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedProfileRecordValidator:
    """Runs every rule of a weighted profile record."""

    rules: list[WeightedProfileRecordRule]

    def validate(self, item: WeightedProfileRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedProfileRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedProfileRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_profile_record_validator() -> WeightedProfileRecordValidator:
    return WeightedProfileRecordValidator(
        rules=[WeightedProfileRecordRequiredLabelRule(message="weighted profile record needs this field"), WeightedProfileRecordRowCountRangeRule(min=80, max=255), WeightedProfileRecordCodeLengthRule(max_length=86400), WeightedProfileRecordRequiredCodeRule(message="weighted profile record needs an entry"), WeightedProfileRecordTagsLimitRule(max_count=120, banned=["manual"]), WeightedProfileRecordLabelLengthRule(max_length=1000)],
    )


class WeightedProfileRecordStore(Protocol):
    """Keeps weighted profile records by code."""

    def find(self, code: str) -> WeightedProfileRecord | None: ...

    def save(self, item: WeightedProfileRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedProfileRecord]: ...


@dataclass
class MemoryWeightedProfileRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedProfileRecord]
    order: list[str]

    def find(self, code: str) -> WeightedProfileRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedProfileRecord) -> None:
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

    def list(self) -> list[WeightedProfileRecord]:
        out: list[WeightedProfileRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_profile_record_store() -> WeightedProfileRecordStore:
    return MemoryWeightedProfileRecordStore(items={}, order=[])


@dataclass
class CachedWeightedProfileRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedProfileRecordStore
    entries: dict[str, WeightedProfileRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedProfileRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedProfileRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedProfileRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedProfileRecord]:
        return self.inner.list()


def new_cached_weighted_profile_record_store(
    inner: MemoryWeightedProfileRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedProfileRecordStore:
    return CachedWeightedProfileRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedProfileRecordQuery:
    """Selects weighted profile records. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedProfileRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedProfileRecord]) -> list[WeightedProfileRecord]:
        matched: list[WeightedProfileRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_profile_records(
    store: WeightedProfileRecordStore,
    query: WeightedProfileRecordQuery,
) -> list[WeightedProfileRecord]:
    return query.apply(store.list())


@dataclass
class WeightedProfileRecordView:
    """How screens and exports show a weighted profile record."""

    code: str
    label: str
    row_count_text: str
    attempts: str
    status_label: str


def to_weighted_profile_record_view(item: WeightedProfileRecord) -> WeightedProfileRecordView:
    return WeightedProfileRecordView(
        code=truncate(item.code, 120),
        label=item.label,
        row_count_text=str(item.row_count),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_profile_record_views(items: list[WeightedProfileRecord]) -> list[WeightedProfileRecordView]:
    views: list[WeightedProfileRecordView] = []
    for item in items:
        views.append(to_weighted_profile_record_view(item))
    return views


def sum_weighted_profile_record_view(view: WeightedProfileRecordView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_row_count) + float(parsed_attempts)


@dataclass
class WeightedProfileRecordReport:
    """Totals of weighted profile records by label."""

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


def build_weighted_profile_record_report(
    title: str,
    items: list[WeightedProfileRecord],
    clock: Clock,
) -> WeightedProfileRecordReport:
    groups: dict[str, list[WeightedProfileRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedProfileRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return WeightedProfileRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedProfileRecordWorkflow:
    """Moves weighted profile records through their life cycle and keeps a journal of what it did."""

    store: WeightedProfileRecordStore
    validator: WeightedProfileRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted profile record {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedProfileRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted profile record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedProfileRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_weighted_profile_record_workflow(
    store: WeightedProfileRecordStore,
    clock: Clock,
) -> WeightedProfileRecordWorkflow:
    return WeightedProfileRecordWorkflow(
        store=store,
        validator=default_weighted_profile_record_validator(),
        clock=clock,
        journal=[],
    )


def weighted_profile_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def weighted_profile_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_profile_record(score: float) -> str:
    """Names the band a weighted profile record score falls in."""
    if score < 19.0:
        return "ok"
    if score < 32.0:
        return "medium"
    if score < 42.1:
        return "elevated"
    return "critical"


def summarize_regional_profile_rollups_for_record(items: list[RegionalProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_weighted_profile_records_from_rollup(items: list[RegionalProfileRollup]) -> list[WeightedProfileRecord]:
    out: list[WeightedProfileRecord] = []
    for item in items:
        derived = new_weighted_profile_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_weighted_profile_record(item: WeightedProfileRecord) -> str:
    return classify_regional_profile_rollup(item.net_volume())


def summarize_strict_quarantine_agreements_for_record(items: list[StrictQuarantineAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_profile_records_from_agreement(
    items: list[StrictQuarantineAgreement],
) -> list[WeightedProfileRecord]:
    out: list[WeightedProfileRecord] = []
    for item in items:
        derived = new_weighted_profile_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_weighted_profile_record(item: WeightedProfileRecord) -> str:
    return normalize_quarantine_checkpoint_code(item.code)
