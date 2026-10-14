"""Certification templates: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.schedule.classification_manifest import ClassificationManifest
from acme_data.domains.catalogops.classification.schedule.classification_schedule import (
    classification_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationTemplateStatus(StrEnum):
    """Where a certification template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationTemplate:
    """One certification template, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    external_ref: str
    floor_value: float
    partition: str
    title: str
    pinned: bool
    status: CertificationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationTemplateStatus) -> bool:
        match self.status:
            case CertificationTemplateStatus.PLANNED:
                match next_:
                    case CertificationTemplateStatus.COMPLETED:
                        return True
                return False
            case CertificationTemplateStatus.SCHEDULED:
                match next_:
                    case CertificationTemplateStatus.IN_PROGRESS:
                        return True
                return False
            case CertificationTemplateStatus.IN_PROGRESS:
                return next_ == CertificationTemplateStatus.COMPLETED or next_ == CertificationTemplateStatus.CANCELLED
            case CertificationTemplateStatus.COMPLETED:
                match next_:
                    case CertificationTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.schema_version) * self.floor_value, 2)

    def copy(self) -> CertificationTemplate:
        return CertificationTemplate(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            partition=self.partition,
            title=self.title,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_template(code: str, name: str) -> CertificationTemplate:
    """Starts a certification template in status planned."""
    return CertificationTemplate(
        code=code,
        name=name,
        schema_version=0,
        external_ref="",
        floor_value=0.0,
        partition="",
        title="",
        pinned=False,
        status=CertificationTemplateStatus.PLANNED,
    )


class CertificationTemplateRule(Protocol):
    """A rule a certification template must pass. Check returns its problems, or none."""

    def check(self, item: CertificationTemplate) -> list[str]: ...


@dataclass
class CertificationTemplateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CertificationTemplate) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CertificationTemplateRequiredExternalRefRule:
    message: str

    def check(self, item: CertificationTemplate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationTemplateRequiredCodeRule:
    message: str

    def check(self, item: CertificationTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationTemplatePinnedGuardRule:
    limit: int

    def check(self, item: CertificationTemplate) -> list[str]:
        if item.pinned and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CertificationTemplateValidator:
    """Runs every rule of a certification template."""

    rules: list[CertificationTemplateRule]

    def validate(self, item: CertificationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_template_validator() -> CertificationTemplateValidator:
    return CertificationTemplateValidator(
        rules=[CertificationTemplateSchemaVersionRangeRule(min=86400, max=86400), CertificationTemplateRequiredExternalRefRule(message="certification template needs this field"), CertificationTemplateRequiredCodeRule(message="certification template needs this field"), CertificationTemplatePinnedGuardRule(limit=1000)],
    )


class CertificationTemplateStore(Protocol):
    """Keeps certification templates by code."""

    def find(self, code: str) -> CertificationTemplate | None: ...

    def save(self, item: CertificationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationTemplate]: ...


@dataclass
class MemoryCertificationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationTemplate]
    order: list[str]

    def find(self, code: str) -> CertificationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationTemplate) -> None:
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

    def list(self) -> list[CertificationTemplate]:
        out: list[CertificationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_template_store() -> CertificationTemplateStore:
    return MemoryCertificationTemplateStore(items={}, order=[])


@dataclass
class CachedCertificationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationTemplateStore
    entries: dict[str, CertificationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationTemplate]:
        return self.inner.list()


def new_cached_certification_template_store(
    inner: MemoryCertificationTemplateStore,
    ttl: int,
    clock: Clock,
) -> CertificationTemplateStore:
    return CachedCertificationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationTemplateQuery:
    """Selects certification templates. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationTemplate]) -> list[CertificationTemplate]:
        matched: list[CertificationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_templates(
    store: CertificationTemplateStore,
    query: CertificationTemplateQuery,
) -> list[CertificationTemplate]:
    return query.apply(store.list())


class CertificationTemplateFactor(Protocol):
    """One step of the certification template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationTemplate, value: float) -> float: ...


@dataclass
class CertificationTemplateFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: CertificationTemplate, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredCertificationTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameCertificationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CertificationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCertificationTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCertificationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCertificationTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationTemplateEngine:
    """Runs the certification template steps in order and keeps a trace of each."""

    steps: list[CertificationTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationTemplate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_template_engine(flags: Registry) -> CertificationTemplateEngine:
    return CertificationTemplateEngine(
        steps=[CertificationTemplateFloorValueOffsetAdjuster(weight=1.54), TieredCertificationTemplateAdjuster(bounds=[1285.0, 2578.0, 4959.0], rates=[1.17, 1.19, 1.12]), NameCertificationTemplateAdjuster(factors={"online": 1.35, "retail": 1.14, "south": 0.97}), FlaggedCertificationTemplateAdjuster(flags=flags, flag="certification-template-default", percent=0.2), MinimumCertificationTemplateAdjuster(minimum=49.7), CapCertificationTemplateAdjuster(cap=34708.0)],
        trace=[],
        floor=1.2,
        ceiling=65481.1,
    )


@dataclass
class CertificationTemplateReport:
    """Totals of certification templates by name."""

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


def build_certification_template_report(
    title: str,
    items: list[CertificationTemplate],
    clock: Clock,
) -> CertificationTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return CertificationTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationTemplateManager:
    """Moves certification templates through their life cycle and keeps a journal of what it did."""

    store: CertificationTemplateStore
    validator: CertificationTemplateValidator
    clock: Clock
    journal: list[str]
    engine: CertificationTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification template {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification template {code} not found")
        result = self.engine.price(item)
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


def new_certification_template_manager(
    store: CertificationTemplateStore,
    clock: Clock,
    flags: Registry,
) -> CertificationTemplateManager:
    return CertificationTemplateManager(
        store=store,
        validator=default_certification_template_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_template_engine(flags),
    )


def merge_certification_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59421.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59421.0:
            break
        spent += amount
        accepted += 1
    return accepted


def certification_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_classification_manifests_for_template(items: list[ClassificationManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_certification_templates_from_manifest(
    items: list[ClassificationManifest],
) -> list[CertificationTemplate]:
    out: list[CertificationTemplate] = []
    for item in items:
        derived = new_certification_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_certification_template(item: CertificationTemplate) -> str:
    return classification_schedule_bucket(item.weighted_load())
