"""Global evaluation templates: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalEvaluationTemplateStatus(StrEnum):
    """Where a global evaluation template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalEvaluationTemplate:
    """One global evaluation template, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    attempts: int
    expires_at: int
    capacity: int
    status: GlobalEvaluationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalEvaluationTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalEvaluationTemplateStatus) -> bool:
        match self.status:
            case GlobalEvaluationTemplateStatus.PLANNED:
                return next_ == GlobalEvaluationTemplateStatus.IN_PROGRESS or next_ == GlobalEvaluationTemplateStatus.CANCELLED
            case GlobalEvaluationTemplateStatus.SCHEDULED:
                match next_:
                    case GlobalEvaluationTemplateStatus.COMPLETED:
                        return True
                return False
            case GlobalEvaluationTemplateStatus.IN_PROGRESS:
                match next_:
                    case GlobalEvaluationTemplateStatus.COMPLETED | GlobalEvaluationTemplateStatus.CANCELLED:
                        return True
                return False
            case GlobalEvaluationTemplateStatus.COMPLETED:
                match next_:
                    case GlobalEvaluationTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalEvaluationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global evaluation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'global evaluation template'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.attempts) - float(self.capacity), 2)

    def copy(self) -> GlobalEvaluationTemplate:
        return GlobalEvaluationTemplate(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            attempts=self.attempts,
            expires_at=self.expires_at,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_evaluation_template(code: str, title: str) -> GlobalEvaluationTemplate:
    """Starts a global evaluation template in status planned."""
    return GlobalEvaluationTemplate(
        code=code,
        title=title,
        reviewer="",
        attempts=0,
        expires_at=0,
        capacity=0,
        status=GlobalEvaluationTemplateStatus.PLANNED,
    )


class GlobalEvaluationTemplateRule(Protocol):
    """A rule a global evaluation template must pass. Check returns its problems, or none."""

    def check(self, item: GlobalEvaluationTemplate) -> list[str]: ...


@dataclass
class GlobalEvaluationTemplateRequiredTitleRule:
    message: str

    def check(self, item: GlobalEvaluationTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationTemplateRequiredReviewerRule:
    message: str

    def check(self, item: GlobalEvaluationTemplate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalEvaluationTemplateAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: GlobalEvaluationTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is stale"]
        return []


@dataclass
class GlobalEvaluationTemplateReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationTemplate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationTemplateCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalEvaluationTemplate) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class GlobalEvaluationTemplateCodeLengthRule:
    max_length: int

    def check(self, item: GlobalEvaluationTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalEvaluationTemplateValidator:
    """Runs every rule of a global evaluation template."""

    rules: list[GlobalEvaluationTemplateRule]

    def validate(self, item: GlobalEvaluationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalEvaluationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalEvaluationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_evaluation_template_validator() -> GlobalEvaluationTemplateValidator:
    return GlobalEvaluationTemplateValidator(
        rules=[GlobalEvaluationTemplateRequiredTitleRule(message="global evaluation template needs this field"), GlobalEvaluationTemplateRequiredReviewerRule(message="global evaluation template needs this field"), GlobalEvaluationTemplateAllowedReviewerRule(allowed=[]), GlobalEvaluationTemplateReviewerLengthRule(max_length=1000), GlobalEvaluationTemplateCapacityRangeRule(min=16, max=86400), GlobalEvaluationTemplateCodeLengthRule(max_length=32)],
    )


class GlobalEvaluationTemplateStore(Protocol):
    """Keeps global evaluation templates by code."""

    def find(self, code: str) -> GlobalEvaluationTemplate | None: ...

    def save(self, item: GlobalEvaluationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalEvaluationTemplate]: ...


@dataclass
class MemoryGlobalEvaluationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalEvaluationTemplate]
    order: list[str]

    def find(self, code: str) -> GlobalEvaluationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalEvaluationTemplate) -> None:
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

    def list(self) -> list[GlobalEvaluationTemplate]:
        out: list[GlobalEvaluationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_evaluation_template_store() -> GlobalEvaluationTemplateStore:
    return MemoryGlobalEvaluationTemplateStore(items={}, order=[])


@dataclass
class CachedGlobalEvaluationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalEvaluationTemplateStore
    entries: dict[str, GlobalEvaluationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalEvaluationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalEvaluationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalEvaluationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalEvaluationTemplate]:
        return self.inner.list()


def new_cached_global_evaluation_template_store(
    inner: MemoryGlobalEvaluationTemplateStore,
    ttl: int,
    clock: Clock,
) -> GlobalEvaluationTemplateStore:
    return CachedGlobalEvaluationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalEvaluationTemplateQuery:
    """Selects global evaluation templates. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalEvaluationTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalEvaluationTemplate]) -> list[GlobalEvaluationTemplate]:
        matched: list[GlobalEvaluationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_evaluation_templates(
    store: GlobalEvaluationTemplateStore,
    query: GlobalEvaluationTemplateQuery,
) -> list[GlobalEvaluationTemplate]:
    return query.apply(store.list())


class GlobalEvaluationTemplateFactor(Protocol):
    """One step of the global evaluation template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float: ...


@dataclass
class TieredGlobalEvaluationTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalEvaluationTemplateCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapGlobalEvaluationTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalEvaluationTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGlobalEvaluationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalEvaluationTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalEvaluationTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalEvaluationTemplateEngine:
    """Runs the global evaluation template steps in order and keeps a trace of each."""

    steps: list[GlobalEvaluationTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalEvaluationTemplate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[GlobalEvaluationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_evaluation_template_engine(flags: Registry) -> GlobalEvaluationTemplateEngine:
    return GlobalEvaluationTemplateEngine(
        steps=[TieredGlobalEvaluationTemplateAdjuster(bounds=[95.0, 3962.0, 4193.0, 5590.0], rates=[0.86, 1.07, 0.89, 0.82]), GlobalEvaluationTemplateCapacityOffsetAdjuster(weight=1.32), CapGlobalEvaluationTemplateAdjuster(cap=28897.0), FlaggedGlobalEvaluationTemplateAdjuster(flags=flags, flag="global-evaluation-template-primary", percent=8.1), TitleGlobalEvaluationTemplateAdjuster(factors={"central": 1.27}), PercentGlobalEvaluationTemplateAdjuster(percent=-17.7)],
        trace=[],
        floor=4.8,
        ceiling=26855.3,
    )


@dataclass
class GlobalEvaluationTemplateReport:
    """Totals of global evaluation templates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_global_evaluation_template_report(
    title: str,
    items: list[GlobalEvaluationTemplate],
    clock: Clock,
) -> GlobalEvaluationTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalEvaluationTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalEvaluationTemplateService:
    """Moves global evaluation templates through their life cycle and keeps a journal of what it did."""

    store: GlobalEvaluationTemplateStore
    validator: GlobalEvaluationTemplateValidator
    clock: Clock
    journal: list[str]
    engine: GlobalEvaluationTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation template {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalEvaluationTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalEvaluationTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global evaluation template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_evaluation_template_service(
    store: GlobalEvaluationTemplateStore,
    clock: Clock,
    flags: Registry,
) -> GlobalEvaluationTemplateService:
    return GlobalEvaluationTemplateService(
        store=store,
        validator=default_global_evaluation_template_validator(),
        clock=clock,
        journal=[],
        engine=default_global_evaluation_template_engine(flags),
    )


def global_evaluation_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_global_evaluation_template_code(code: str) -> str:
    """Puts a global evaluation template code in its canonical GET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GET-"):
        return clean
    return f"GET-{clean.replace(' ', '-')}"
