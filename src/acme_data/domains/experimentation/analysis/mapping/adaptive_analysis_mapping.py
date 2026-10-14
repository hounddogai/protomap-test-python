"""Adaptive analysis mappings: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.adjustment.guardrail_review import normalize_guardrail_review_code
from acme_data.domains.experimentation.guardrail.adjustment.rolling_guardrail_profile import RollingGuardrailProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAnalysisMappingStatus(StrEnum):
    """Where a adaptive analysis mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveAnalysisMapping:
    """A adaptive analysis mapping. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    schema_version: int
    quantity: int
    ends_at: int
    title: str
    status: AdaptiveAnalysisMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAnalysisMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAnalysisMappingStatus) -> bool:
        match self.status:
            case AdaptiveAnalysisMappingStatus.PROPOSED:
                return next_ == AdaptiveAnalysisMappingStatus.REJECTED or next_ == AdaptiveAnalysisMappingStatus.WITHDRAWN
            case AdaptiveAnalysisMappingStatus.APPROVED:
                match next_:
                    case AdaptiveAnalysisMappingStatus.REJECTED | AdaptiveAnalysisMappingStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveAnalysisMappingStatus.REJECTED:
                return next_ == AdaptiveAnalysisMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveAnalysisMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive analysis mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.quantity) * float(self.grace_days), 2)

    def copy(self) -> AdaptiveAnalysisMapping:
        return AdaptiveAnalysisMapping(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            quantity=self.quantity,
            ends_at=self.ends_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_analysis_mapping(code: str, label: str) -> AdaptiveAnalysisMapping:
    """Starts a adaptive analysis mapping in status proposed."""
    return AdaptiveAnalysisMapping(
        code=code,
        label=label,
        grace_days=0,
        schema_version=0,
        quantity=0,
        ends_at=0,
        title="",
        status=AdaptiveAnalysisMappingStatus.PROPOSED,
    )


class AdaptiveAnalysisMappingRule(Protocol):
    """A rule a adaptive analysis mapping must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAnalysisMapping) -> list[str]: ...


@dataclass
class AdaptiveAnalysisMappingCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveAnalysisMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAnalysisMappingRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveAnalysisMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAnalysisMappingRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveAnalysisMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAnalysisMappingCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveAnalysisMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveAnalysisMappingValidator:
    """Runs every rule of a adaptive analysis mapping."""

    rules: list[AdaptiveAnalysisMappingRule]

    def validate(self, item: AdaptiveAnalysisMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAnalysisMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAnalysisMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_analysis_mapping_validator() -> AdaptiveAnalysisMappingValidator:
    return AdaptiveAnalysisMappingValidator(
        rules=[AdaptiveAnalysisMappingCodeLengthRule(max_length=3600), AdaptiveAnalysisMappingRequiredTitleRule(message="adaptive analysis mapping needs a value"), AdaptiveAnalysisMappingRequiredCodeRule(message="adaptive analysis mapping needs a value"), AdaptiveAnalysisMappingCodePrefixRule(prefix="REF")],
    )


class AdaptiveAnalysisMappingStore(Protocol):
    """Keeps adaptive analysis mappings by code."""

    def find(self, code: str) -> AdaptiveAnalysisMapping | None: ...

    def save(self, item: AdaptiveAnalysisMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAnalysisMapping]: ...


@dataclass
class MemoryAdaptiveAnalysisMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAnalysisMapping]
    order: list[str]

    def find(self, code: str) -> AdaptiveAnalysisMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAnalysisMapping) -> None:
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

    def list(self) -> list[AdaptiveAnalysisMapping]:
        out: list[AdaptiveAnalysisMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_analysis_mapping_store() -> AdaptiveAnalysisMappingStore:
    return MemoryAdaptiveAnalysisMappingStore(items={}, order=[])


@dataclass
class CachedAdaptiveAnalysisMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAnalysisMappingStore
    entries: dict[str, AdaptiveAnalysisMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAnalysisMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAnalysisMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAnalysisMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAnalysisMapping]:
        return self.inner.list()


def new_cached_adaptive_analysis_mapping_store(
    inner: MemoryAdaptiveAnalysisMappingStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAnalysisMappingStore:
    return CachedAdaptiveAnalysisMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAnalysisMappingQuery:
    """Selects adaptive analysis mappings. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAnalysisMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAnalysisMapping]) -> list[AdaptiveAnalysisMapping]:
        matched: list[AdaptiveAnalysisMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_analysis_mappings(
    store: AdaptiveAnalysisMappingStore,
    query: AdaptiveAnalysisMappingQuery,
) -> list[AdaptiveAnalysisMapping]:
    return query.apply(store.list())


@dataclass
class AdaptiveAnalysisMappingView:
    """How screens and exports show a adaptive analysis mapping."""

    code: str
    label_text: str
    grace_days: str
    schema_version_text: str
    quantity: str
    ends_at: str
    title: str
    status_label: str


def to_adaptive_analysis_mapping_view(item: AdaptiveAnalysisMapping) -> AdaptiveAnalysisMappingView:
    return AdaptiveAnalysisMappingView(
        code=item.code,
        label_text=item.label,
        grace_days=str(item.grace_days),
        schema_version_text=str(item.schema_version),
        quantity=str(item.quantity),
        ends_at=str(item.ends_at),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_analysis_mapping_views(items: list[AdaptiveAnalysisMapping]) -> list[AdaptiveAnalysisMappingView]:
    views: list[AdaptiveAnalysisMappingView] = []
    for item in items:
        views.append(to_adaptive_analysis_mapping_view(item))
    return views


def sum_adaptive_analysis_mapping_view(view: AdaptiveAnalysisMappingView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_schema_version = int(view.schema_version_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_grace_days) + float(parsed_schema_version) + float(parsed_quantity)


@dataclass
class AdaptiveAnalysisMappingReport:
    """Totals of adaptive analysis mappings by label."""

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


def build_adaptive_analysis_mapping_report(
    title: str,
    items: list[AdaptiveAnalysisMapping],
    clock: Clock,
) -> AdaptiveAnalysisMappingReport:
    groups: dict[str, list[AdaptiveAnalysisMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveAnalysisMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return AdaptiveAnalysisMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveAnalysisMappingCoordinator:
    """Moves adaptive analysis mappings through their life cycle and keeps a journal of what it did."""

    store: AdaptiveAnalysisMappingStore
    validator: AdaptiveAnalysisMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive analysis mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveAnalysisMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive analysis mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveAnalysisMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_analysis_mapping_coordinator(
    store: AdaptiveAnalysisMappingStore,
    clock: Clock,
) -> AdaptiveAnalysisMappingCoordinator:
    return AdaptiveAnalysisMappingCoordinator(
        store=store,
        validator=default_adaptive_analysis_mapping_validator(),
        clock=clock,
        journal=[],
    )


def classify_adaptive_analysis_mapping(score: float) -> str:
    """Names the band a adaptive analysis mapping score falls in."""
    if score < 70.5:
        return "medium"
    if score < 74.3:
        return "high"
    return "low"


def adaptive_analysis_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_guardrail_profiles_for_mapping(items: list[RollingGuardrailProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_analysis_mappings_from_profile(
    items: list[RollingGuardrailProfile],
) -> list[AdaptiveAnalysisMapping]:
    out: list[AdaptiveAnalysisMapping] = []
    for item in items:
        derived = new_adaptive_analysis_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_adaptive_analysis_mapping(item: AdaptiveAnalysisMapping) -> str:
    return normalize_guardrail_review_code(item.code)
