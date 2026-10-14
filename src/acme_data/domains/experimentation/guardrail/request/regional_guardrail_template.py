"""Regional guardrail templates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalGuardrailTemplateStatus(StrEnum):
    """Where a regional guardrail template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalGuardrailTemplate:
    """A regional guardrail template as the guardrail team keeps it."""

    code: str
    title: str
    window_days: int
    column: str
    summary: str
    category: str
    status: RegionalGuardrailTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGuardrailTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalGuardrailTemplateStatus) -> bool:
        match self.status:
            case RegionalGuardrailTemplateStatus.PROPOSED:
                return next_ == RegionalGuardrailTemplateStatus.REJECTED or next_ == RegionalGuardrailTemplateStatus.WITHDRAWN
            case RegionalGuardrailTemplateStatus.APPROVED:
                return next_ == RegionalGuardrailTemplateStatus.REJECTED or next_ == RegionalGuardrailTemplateStatus.WITHDRAWN
            case RegionalGuardrailTemplateStatus.REJECTED:
                match next_:
                    case RegionalGuardrailTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGuardrailTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional guardrail template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> RegionalGuardrailTemplate:
        return RegionalGuardrailTemplate(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            column=self.column,
            summary=self.summary,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_guardrail_template(code: str, title: str) -> RegionalGuardrailTemplate:
    """Starts a regional guardrail template in status proposed."""
    return RegionalGuardrailTemplate(
        code=code,
        title=title,
        window_days=0,
        column="",
        summary="",
        category="",
        status=RegionalGuardrailTemplateStatus.PROPOSED,
    )


class RegionalGuardrailTemplateRule(Protocol):
    """A rule a regional guardrail template must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGuardrailTemplate) -> list[str]: ...


@dataclass
class RegionalGuardrailTemplateRequiredTitleRule:
    message: str

    def check(self, item: RegionalGuardrailTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailTemplateRequiredSummaryRule:
    message: str

    def check(self, item: RegionalGuardrailTemplate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailTemplateCodeLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailTemplateWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalGuardrailTemplate) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalGuardrailTemplateValidator:
    """Runs every rule of a regional guardrail template."""

    rules: list[RegionalGuardrailTemplateRule]

    def validate(self, item: RegionalGuardrailTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGuardrailTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGuardrailTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_guardrail_template_validator() -> RegionalGuardrailTemplateValidator:
    return RegionalGuardrailTemplateValidator(
        rules=[RegionalGuardrailTemplateRequiredTitleRule(message="regional guardrail template needs a value"), RegionalGuardrailTemplateRequiredSummaryRule(message="regional guardrail template needs this field"), RegionalGuardrailTemplateCodeLengthRule(max_length=32), RegionalGuardrailTemplateWindowDaysRangeRule(min=255, max=1000)],
    )


class RegionalGuardrailTemplateStore(Protocol):
    """Keeps regional guardrail templates by code."""

    def find(self, code: str) -> RegionalGuardrailTemplate | None: ...

    def save(self, item: RegionalGuardrailTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGuardrailTemplate]: ...


@dataclass
class MemoryRegionalGuardrailTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGuardrailTemplate]
    order: list[str]

    def find(self, code: str) -> RegionalGuardrailTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGuardrailTemplate) -> None:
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

    def list(self) -> list[RegionalGuardrailTemplate]:
        out: list[RegionalGuardrailTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_guardrail_template_store() -> RegionalGuardrailTemplateStore:
    return MemoryRegionalGuardrailTemplateStore(items={}, order=[])


@dataclass
class CachedRegionalGuardrailTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGuardrailTemplateStore
    entries: dict[str, RegionalGuardrailTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGuardrailTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGuardrailTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGuardrailTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGuardrailTemplate]:
        return self.inner.list()


def new_cached_regional_guardrail_template_store(
    inner: MemoryRegionalGuardrailTemplateStore,
    ttl: int,
    clock: Clock,
) -> RegionalGuardrailTemplateStore:
    return CachedRegionalGuardrailTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGuardrailTemplateQuery:
    """Selects regional guardrail templates. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGuardrailTemplate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGuardrailTemplate]) -> list[RegionalGuardrailTemplate]:
        matched: list[RegionalGuardrailTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_guardrail_templates(
    store: RegionalGuardrailTemplateStore,
    query: RegionalGuardrailTemplateQuery,
) -> list[RegionalGuardrailTemplate]:
    return query.apply(store.list())


class RegionalGuardrailTemplateFactor(Protocol):
    """One step of the regional guardrail template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGuardrailTemplate, value: float) -> float: ...


@dataclass
class RegionalGuardrailTemplateWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: RegionalGuardrailTemplate, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingRegionalGuardrailTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalGuardrailTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalGuardrailTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalGuardrailTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalGuardrailTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalGuardrailTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalGuardrailTemplateEngine:
    """Runs the regional guardrail template steps in order and keeps a trace of each."""

    steps: list[RegionalGuardrailTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalGuardrailTemplate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalGuardrailTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_guardrail_template_engine() -> RegionalGuardrailTemplateEngine:
    return RegionalGuardrailTemplateEngine(
        steps=[RegionalGuardrailTemplateWindowDaysOffsetAdjuster(weight=1.96), RoundingRegionalGuardrailTemplateAdjuster(step=0.05), PercentRegionalGuardrailTemplateAdjuster(percent=-6.6), TieredRegionalGuardrailTemplateAdjuster(bounds=[2075.0, 8332.0], rates=[0.97, 0.88])],
        trace=[],
        floor=1.6,
        ceiling=2062.6,
    )


@dataclass
class RegionalGuardrailTemplateCoordinator:
    """Moves regional guardrail templates through their life cycle and keeps a journal of what it did."""

    store: RegionalGuardrailTemplateStore
    validator: RegionalGuardrailTemplateValidator
    clock: Clock
    journal: list[str]
    engine: RegionalGuardrailTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail template {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalGuardrailTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalGuardrailTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_guardrail_template_coordinator(
    store: RegionalGuardrailTemplateStore,
    clock: Clock,
) -> RegionalGuardrailTemplateCoordinator:
    return RegionalGuardrailTemplateCoordinator(
        store=store,
        validator=default_regional_guardrail_template_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_guardrail_template_engine(),
    )


def regional_guardrail_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28642.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28642.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_guardrail_template_code(code: str) -> str:
    """Puts a regional guardrail template code in its canonical RGT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGT-"):
        return clean
    return f"RGT-{clean.replace(' ', '-')}"
