"""Manual masking rule mappings: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.request.audit_request import classify_audit_request
from acme_data.domains.governance.audit.request.weighted_audit_forecast import WeightedAuditForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualMaskingRuleMappingStatus(StrEnum):
    """Where a manual masking rule mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualMaskingRuleMapping:
    """A manual masking rule mapping as the masking rule team keeps it."""

    code: str
    title: str
    sequence: int
    floor_value: float
    dataset_id: str
    amount: float
    priority: int
    archived: bool
    status: ManualMaskingRuleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMaskingRuleMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualMaskingRuleMappingStatus) -> bool:
        match self.status:
            case ManualMaskingRuleMappingStatus.OPEN:
                match next_:
                    case ManualMaskingRuleMappingStatus.IN_REVIEW:
                        return True
                return False
            case ManualMaskingRuleMappingStatus.IN_REVIEW:
                return next_ == ManualMaskingRuleMappingStatus.REOPENED or next_ == ManualMaskingRuleMappingStatus.ARCHIVED
            case ManualMaskingRuleMappingStatus.RESOLVED:
                return next_ == ManualMaskingRuleMappingStatus.REOPENED or next_ == ManualMaskingRuleMappingStatus.ARCHIVED
            case ManualMaskingRuleMappingStatus.REOPENED:
                match next_:
                    case ManualMaskingRuleMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMaskingRuleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual masking rule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual masking rule mapping'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.floor_value + float(self.sequence), 2)

    def copy(self) -> ManualMaskingRuleMapping:
        return ManualMaskingRuleMapping(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            floor_value=self.floor_value,
            dataset_id=self.dataset_id,
            amount=self.amount,
            priority=self.priority,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_masking_rule_mapping(code: str, title: str) -> ManualMaskingRuleMapping:
    """Starts a manual masking rule mapping in status open."""
    return ManualMaskingRuleMapping(
        code=code,
        title=title,
        sequence=0,
        floor_value=0.0,
        dataset_id="",
        amount=0.0,
        priority=0,
        archived=False,
        status=ManualMaskingRuleMappingStatus.OPEN,
    )


class ManualMaskingRuleMappingRule(Protocol):
    """A rule a manual masking rule mapping must pass. Check returns its problems, or none."""

    def check(self, item: ManualMaskingRuleMapping) -> list[str]: ...


@dataclass
class ManualMaskingRuleMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRuleMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRuleMappingCodePrefixRule:
    prefix: str

    def check(self, item: ManualMaskingRuleMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualMaskingRuleMappingTitleLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRuleMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRuleMappingFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ManualMaskingRuleMapping) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ManualMaskingRuleMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualMaskingRuleMapping) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ManualMaskingRuleMappingRequiredDatasetIdRule:
    message: str

    def check(self, item: ManualMaskingRuleMapping) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRuleMappingValidator:
    """Runs every rule of a manual masking rule mapping."""

    rules: list[ManualMaskingRuleMappingRule]

    def validate(self, item: ManualMaskingRuleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualMaskingRuleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMaskingRuleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_masking_rule_mapping_validator() -> ManualMaskingRuleMappingValidator:
    return ManualMaskingRuleMappingValidator(
        rules=[ManualMaskingRuleMappingDatasetIdLengthRule(max_length=32), ManualMaskingRuleMappingCodePrefixRule(prefix="OPS"), ManualMaskingRuleMappingTitleLengthRule(max_length=1000), ManualMaskingRuleMappingFloorValueRangeRule(min=6.1, max=1104.9), ManualMaskingRuleMappingSequenceRangeRule(min=16, max=1000), ManualMaskingRuleMappingRequiredDatasetIdRule(message="manual masking rule mapping needs an entry")],
    )


class ManualMaskingRuleMappingStore(Protocol):
    """Keeps manual masking rule mappings by code."""

    def find(self, code: str) -> ManualMaskingRuleMapping | None: ...

    def save(self, item: ManualMaskingRuleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMaskingRuleMapping]: ...


@dataclass
class MemoryManualMaskingRuleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMaskingRuleMapping]
    order: list[str]

    def find(self, code: str) -> ManualMaskingRuleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMaskingRuleMapping) -> None:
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

    def list(self) -> list[ManualMaskingRuleMapping]:
        out: list[ManualMaskingRuleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_masking_rule_mapping_store() -> ManualMaskingRuleMappingStore:
    return MemoryManualMaskingRuleMappingStore(items={}, order=[])


@dataclass
class CachedManualMaskingRuleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMaskingRuleMappingStore
    entries: dict[str, ManualMaskingRuleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMaskingRuleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMaskingRuleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMaskingRuleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMaskingRuleMapping]:
        return self.inner.list()


def new_cached_manual_masking_rule_mapping_store(
    inner: MemoryManualMaskingRuleMappingStore,
    ttl: int,
    clock: Clock,
) -> ManualMaskingRuleMappingStore:
    return CachedManualMaskingRuleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMaskingRuleMappingQuery:
    """Selects manual masking rule mappings. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMaskingRuleMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMaskingRuleMapping]) -> list[ManualMaskingRuleMapping]:
        matched: list[ManualMaskingRuleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_masking_rule_mappings(
    store: ManualMaskingRuleMappingStore,
    query: ManualMaskingRuleMappingQuery,
) -> list[ManualMaskingRuleMapping]:
    return query.apply(store.list())


@dataclass
class ManualMaskingRuleMappingView:
    """How screens and exports show a manual masking rule mapping."""

    code: str
    title_text: str
    sequence: str
    floor_value: str
    dataset_id: str
    amount: str
    priority_text: str
    archived_text: str
    status_label: str


def to_manual_masking_rule_mapping_view(item: ManualMaskingRuleMapping) -> ManualMaskingRuleMappingView:
    return ManualMaskingRuleMappingView(
        code=truncate(item.code, 120),
        title_text=item.title,
        sequence=str(item.sequence),
        floor_value=format(item.floor_value, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        amount=format(item.amount, ".2f"),
        priority_text=str(item.priority),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_masking_rule_mapping_views(
    items: list[ManualMaskingRuleMapping],
) -> list[ManualMaskingRuleMappingView]:
    views: list[ManualMaskingRuleMappingView] = []
    for item in items:
        views.append(to_manual_masking_rule_mapping_view(item))
    return views


def sum_manual_masking_rule_mapping_view(view: ManualMaskingRuleMappingView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_floor_value = float(view.floor_value)
    parsed_amount = float(view.amount)
    return float(parsed_sequence) + parsed_floor_value + parsed_amount


@dataclass
class ManualMaskingRuleMappingCoordinator:
    """Moves manual masking rule mappings through their life cycle and keeps a journal of what it did."""

    store: ManualMaskingRuleMappingStore
    validator: ManualMaskingRuleMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualMaskingRuleMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual masking rule mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualMaskingRuleMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_manual_masking_rule_mapping_coordinator(
    store: ManualMaskingRuleMappingStore,
    clock: Clock,
) -> ManualMaskingRuleMappingCoordinator:
    return ManualMaskingRuleMappingCoordinator(
        store=store,
        validator=default_manual_masking_rule_mapping_validator(),
        clock=clock,
        journal=[],
    )


def manual_masking_rule_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_manual_masking_rule_mapping(score: float) -> str:
    """Names the band a manual masking rule mapping score falls in."""
    if score < 16.5:
        return "minimal"
    if score < 58.9:
        return "elevated"
    if score < 85.8:
        return "medium"
    if score < 98.1:
        return "high"
    return "critical"


def manual_masking_rule_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_weighted_audit_forecasts_for_mapping(items: list[WeightedAuditForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_manual_masking_rule_mappings_from_forecast(
    items: list[WeightedAuditForecast],
) -> list[ManualMaskingRuleMapping]:
    out: list[ManualMaskingRuleMapping] = []
    for item in items:
        derived = new_manual_masking_rule_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_manual_masking_rule_mapping(item: ManualMaskingRuleMapping) -> str:
    return classify_audit_request(item.adjusted_volume())
