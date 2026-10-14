"""Tiered deployment templates: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.estimate.lenient_rollback_bundle import (
    LenientRollbackBundle,
    lenient_rollback_bundle_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredDeploymentTemplateStatus(StrEnum):
    """Where a tiered deployment template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredDeploymentTemplate:
    """One tiered deployment template, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    notes: str
    checksum: str
    weight: float
    status: TieredDeploymentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDeploymentTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredDeploymentTemplateStatus) -> bool:
        match self.status:
            case TieredDeploymentTemplateStatus.PLANNED:
                return next_ == TieredDeploymentTemplateStatus.IN_PROGRESS or next_ == TieredDeploymentTemplateStatus.CANCELLED
            case TieredDeploymentTemplateStatus.SCHEDULED:
                match next_:
                    case TieredDeploymentTemplateStatus.IN_PROGRESS | TieredDeploymentTemplateStatus.CANCELLED:
                        return True
                return False
            case TieredDeploymentTemplateStatus.IN_PROGRESS:
                return next_ == TieredDeploymentTemplateStatus.COMPLETED or next_ == TieredDeploymentTemplateStatus.CANCELLED
            case TieredDeploymentTemplateStatus.COMPLETED:
                return next_ == TieredDeploymentTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: TieredDeploymentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered deployment template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> TieredDeploymentTemplate:
        return TieredDeploymentTemplate(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            notes=self.notes,
            checksum=self.checksum,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_deployment_template(code: str, name: str) -> TieredDeploymentTemplate:
    """Starts a tiered deployment template in status planned."""
    return TieredDeploymentTemplate(
        code=code,
        name=name,
        model_id="",
        notes="",
        checksum="",
        weight=0.0,
        status=TieredDeploymentTemplateStatus.PLANNED,
    )


class TieredDeploymentTemplateRule(Protocol):
    """A rule a tiered deployment template must pass. Check returns its problems, or none."""

    def check(self, item: TieredDeploymentTemplate) -> list[str]: ...


@dataclass
class TieredDeploymentTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: TieredDeploymentTemplate) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredDeploymentTemplateRequiredNameRule:
    message: str

    def check(self, item: TieredDeploymentTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDeploymentTemplateNotesLengthRule:
    max_length: int

    def check(self, item: TieredDeploymentTemplate) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDeploymentTemplateValidator:
    """Runs every rule of a tiered deployment template."""

    rules: list[TieredDeploymentTemplateRule]

    def validate(self, item: TieredDeploymentTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredDeploymentTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDeploymentTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_deployment_template_validator() -> TieredDeploymentTemplateValidator:
    return TieredDeploymentTemplateValidator(
        rules=[TieredDeploymentTemplateWeightRangeRule(min=0.0, max=4046.1), TieredDeploymentTemplateRequiredNameRule(message="tiered deployment template needs a value"), TieredDeploymentTemplateNotesLengthRule(max_length=64)],
    )


class TieredDeploymentTemplateStore(Protocol):
    """Keeps tiered deployment templates by code."""

    def find(self, code: str) -> TieredDeploymentTemplate | None: ...

    def save(self, item: TieredDeploymentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDeploymentTemplate]: ...


@dataclass
class MemoryTieredDeploymentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDeploymentTemplate]
    order: list[str]

    def find(self, code: str) -> TieredDeploymentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDeploymentTemplate) -> None:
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

    def list(self) -> list[TieredDeploymentTemplate]:
        out: list[TieredDeploymentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_deployment_template_store() -> TieredDeploymentTemplateStore:
    return MemoryTieredDeploymentTemplateStore(items={}, order=[])


@dataclass
class CachedTieredDeploymentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDeploymentTemplateStore
    entries: dict[str, TieredDeploymentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDeploymentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDeploymentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDeploymentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDeploymentTemplate]:
        return self.inner.list()


def new_cached_tiered_deployment_template_store(
    inner: MemoryTieredDeploymentTemplateStore,
    ttl: int,
    clock: Clock,
) -> TieredDeploymentTemplateStore:
    return CachedTieredDeploymentTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDeploymentTemplateQuery:
    """Selects tiered deployment templates. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDeploymentTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDeploymentTemplate]) -> list[TieredDeploymentTemplate]:
        matched: list[TieredDeploymentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_deployment_templates(
    store: TieredDeploymentTemplateStore,
    query: TieredDeploymentTemplateQuery,
) -> list[TieredDeploymentTemplate]:
    return query.apply(store.list())


@dataclass
class TieredDeploymentTemplateView:
    """How screens and exports show a tiered deployment template."""

    code: str
    name: str
    model_id: str
    notes: str
    checksum: str
    weight_text: str
    status_label: str


def to_tiered_deployment_template_view(item: TieredDeploymentTemplate) -> TieredDeploymentTemplateView:
    return TieredDeploymentTemplateView(
        code=item.code,
        name=item.name,
        model_id=item.model_id,
        notes=item.notes,
        checksum=item.checksum,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_deployment_template_views(
    items: list[TieredDeploymentTemplate],
) -> list[TieredDeploymentTemplateView]:
    views: list[TieredDeploymentTemplateView] = []
    for item in items:
        views.append(to_tiered_deployment_template_view(item))
    return views


def sum_tiered_deployment_template_view(view: TieredDeploymentTemplateView) -> float:
    parsed_weight = float(view.weight_text)
    return parsed_weight


@dataclass
class TieredDeploymentTemplateReport:
    """Totals of tiered deployment templates by name."""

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


def build_tiered_deployment_template_report(
    title: str,
    items: list[TieredDeploymentTemplate],
    clock: Clock,
) -> TieredDeploymentTemplateReport:
    groups: dict[str, list[TieredDeploymentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredDeploymentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredDeploymentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredDeploymentTemplateWorkflow:
    """Moves tiered deployment templates through their life cycle and keeps a journal of what it did."""

    store: TieredDeploymentTemplateStore
    validator: TieredDeploymentTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered deployment template {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDeploymentTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered deployment template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDeploymentTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_tiered_deployment_template_workflow(
    store: TieredDeploymentTemplateStore,
    clock: Clock,
) -> TieredDeploymentTemplateWorkflow:
    return TieredDeploymentTemplateWorkflow(
        store=store,
        validator=default_tiered_deployment_template_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_deployment_template(score: float) -> str:
    """Names the band a tiered deployment template score falls in."""
    if score < 25.0:
        return "elevated"
    if score < 46.9:
        return "low"
    if score < 52.5:
        return "high"
    return "watch"


def tiered_deployment_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def tiered_deployment_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_tiered_deployment_template_code(code: str) -> str:
    """Puts a tiered deployment template code in its canonical TDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TDT-"):
        return clean
    return f"TDT-{clean.replace(' ', '-')}"


def summarize_lenient_rollback_bundles_for_template(items: list[LenientRollbackBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_deployment_templates_from_bundle(
    items: list[LenientRollbackBundle],
) -> list[TieredDeploymentTemplate]:
    out: list[TieredDeploymentTemplate] = []
    for item in items:
        derived = new_tiered_deployment_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_tiered_deployment_template(item: TieredDeploymentTemplate) -> str:
    return lenient_rollback_bundle_bucket(item.measured_value())
