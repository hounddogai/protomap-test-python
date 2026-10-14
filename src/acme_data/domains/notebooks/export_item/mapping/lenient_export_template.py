"""Lenient export templates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class LenientExportTemplateStatus(StrEnum):
    """Where a lenient export template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientExportTemplate:
    """The record of a lenient export template and its current status."""

    code: str
    name: str
    title: str
    score: float
    freshness_hours: int
    owner_id: str
    limit: int
    feature_name: str
    ends_at: int
    row_count: int
    threshold: float
    status: LenientExportTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExportTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientExportTemplateStatus) -> bool:
        match self.status:
            case LenientExportTemplateStatus.CREATED:
                match next_:
                    case LenientExportTemplateStatus.VALIDATED | LenientExportTemplateStatus.RETIRED:
                        return True
                return False
            case LenientExportTemplateStatus.VALIDATED:
                match next_:
                    case LenientExportTemplateStatus.PUBLISHED:
                        return True
                return False
            case LenientExportTemplateStatus.PUBLISHED:
                return next_ == LenientExportTemplateStatus.RETIRED
        return False

    def move_to(self, next_: LenientExportTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient export template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.row_count) + float(self.ends_at), 2)

    def copy(self) -> LenientExportTemplate:
        return LenientExportTemplate(
            code=self.code,
            name=self.name,
            title=self.title,
            score=self.score,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            limit=self.limit,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            row_count=self.row_count,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_export_template(code: str, name: str) -> LenientExportTemplate:
    """Starts a lenient export template in status created."""
    return LenientExportTemplate(
        code=code,
        name=name,
        title="",
        score=0.0,
        freshness_hours=0,
        owner_id="",
        limit=0,
        feature_name="",
        ends_at=0,
        row_count=0,
        threshold=0.0,
        status=LenientExportTemplateStatus.CREATED,
    )


class LenientExportTemplateRule(Protocol):
    """A rule a lenient export template must pass. Check returns its problems, or none."""

    def check(self, item: LenientExportTemplate) -> list[str]: ...


@dataclass
class LenientExportTemplateTitleLengthRule:
    max_length: int

    def check(self, item: LenientExportTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExportTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientExportTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class LenientExportTemplateOwnerIdLengthRule:
    max_length: int

    def check(self, item: LenientExportTemplate) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExportTemplateCodePrefixRule:
    prefix: str

    def check(self, item: LenientExportTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientExportTemplateNameLengthRule:
    max_length: int

    def check(self, item: LenientExportTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExportTemplateValidator:
    """Runs every rule of a lenient export template."""

    rules: list[LenientExportTemplateRule]

    def validate(self, item: LenientExportTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExportTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExportTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_export_template_validator() -> LenientExportTemplateValidator:
    return LenientExportTemplateValidator(
        rules=[LenientExportTemplateTitleLengthRule(max_length=120), LenientExportTemplateAllowedCodeRule(allowed=[]), LenientExportTemplateOwnerIdLengthRule(max_length=3600), LenientExportTemplateCodePrefixRule(prefix="ACM"), LenientExportTemplateNameLengthRule(max_length=120)],
    )


class LenientExportTemplateStore(Protocol):
    """Keeps lenient export templates by code."""

    def find(self, code: str) -> LenientExportTemplate | None: ...

    def save(self, item: LenientExportTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExportTemplate]: ...


@dataclass
class MemoryLenientExportTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExportTemplate]
    order: list[str]

    def find(self, code: str) -> LenientExportTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExportTemplate) -> None:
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

    def list(self) -> list[LenientExportTemplate]:
        out: list[LenientExportTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_export_template_store() -> LenientExportTemplateStore:
    return MemoryLenientExportTemplateStore(items={}, order=[])


@dataclass
class CachedLenientExportTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExportTemplateStore
    entries: dict[str, LenientExportTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExportTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExportTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExportTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExportTemplate]:
        return self.inner.list()


def new_cached_lenient_export_template_store(
    inner: MemoryLenientExportTemplateStore,
    ttl: int,
    clock: Clock,
) -> LenientExportTemplateStore:
    return CachedLenientExportTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExportTemplateQuery:
    """Selects lenient export templates. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExportTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExportTemplate]) -> list[LenientExportTemplate]:
        matched: list[LenientExportTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_export_templates(
    store: LenientExportTemplateStore,
    query: LenientExportTemplateQuery,
) -> list[LenientExportTemplate]:
    return query.apply(store.list())


class LenientExportTemplateStep(Protocol):
    """One step of the lenient export template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExportTemplate, value: float) -> float: ...


@dataclass
class NameLenientExportTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientExportTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientExportTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientExportTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientExportTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientExportTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientExportTemplateScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LenientExportTemplate, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredLenientExportTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExportTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientExportTemplateEngine:
    """Runs the lenient export template steps in order and keeps a trace of each."""

    steps: list[LenientExportTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientExportTemplate) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExportTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_export_template_engine() -> LenientExportTemplateEngine:
    return LenientExportTemplateEngine(
        steps=[NameLenientExportTemplateAdjuster(factors={"north": 0.89, "west": 0.72}), CapLenientExportTemplateAdjuster(cap=22009.0), RoundingLenientExportTemplateAdjuster(step=0.25), LenientExportTemplateScoreOffsetAdjuster(weight=1.34), TieredLenientExportTemplateAdjuster(bounds=[119.0, 8476.0, 9339.0, 9983.0], rates=[0.95, 1.07, 1.02, 1.18])],
        trace=[],
        floor=0.5,
        ceiling=99463.7,
    )


@dataclass
class LenientExportTemplateDesk:
    """Moves lenient export templates through their life cycle and keeps a journal of what it did."""

    store: LenientExportTemplateStore
    validator: LenientExportTemplateValidator
    clock: Clock
    journal: list[str]
    engine: LenientExportTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient export template {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientExportTemplateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient export template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientExportTemplateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient export template {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_lenient_export_template_desk(store: LenientExportTemplateStore, clock: Clock) -> LenientExportTemplateDesk:
    return LenientExportTemplateDesk(
        store=store,
        validator=default_lenient_export_template_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_export_template_engine(),
    )


def lenient_export_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_lenient_export_template(score: float) -> str:
    """Names the band a lenient export template score falls in."""
    if score < 67.5:
        return "ok"
    if score < 68.7:
        return "minimal"
    if score < 92.1:
        return "elevated"
    return "critical"


def lenient_export_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65231.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65231.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_export_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
