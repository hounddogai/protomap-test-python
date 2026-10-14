"""Classification plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ClassificationPlanStatus(StrEnum):
    """Where a classification plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationPlan:
    """The record of a classification plan and its current status."""

    code: str
    title: str
    visible: bool
    margin: float
    timezone: str
    status: ClassificationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationPlanStatus) -> bool:
        match self.status:
            case ClassificationPlanStatus.OPEN:
                match next_:
                    case ClassificationPlanStatus.REOPENED | ClassificationPlanStatus.ARCHIVED:
                        return True
                return False
            case ClassificationPlanStatus.IN_REVIEW:
                return next_ == ClassificationPlanStatus.REOPENED or next_ == ClassificationPlanStatus.ARCHIVED
            case ClassificationPlanStatus.RESOLVED:
                match next_:
                    case ClassificationPlanStatus.REOPENED | ClassificationPlanStatus.ARCHIVED:
                        return True
                return False
            case ClassificationPlanStatus.REOPENED:
                match next_:
                    case ClassificationPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> ClassificationPlan:
        return ClassificationPlan(
            code=self.code,
            title=self.title,
            visible=self.visible,
            margin=self.margin,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_plan(code: str, title: str) -> ClassificationPlan:
    """Starts a classification plan in status open."""
    return ClassificationPlan(
        code=code,
        title=title,
        visible=False,
        margin=0.0,
        timezone="",
        status=ClassificationPlanStatus.OPEN,
    )


class ClassificationPlanRule(Protocol):
    """A rule a classification plan must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationPlan) -> list[str]: ...


@dataclass
class ClassificationPlanRequiredTimezoneRule:
    message: str

    def check(self, item: ClassificationPlan) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationPlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationPlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ClassificationPlanAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ClassificationPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class ClassificationPlanCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationPlanTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationPlanValidator:
    """Runs every rule of a classification plan."""

    rules: list[ClassificationPlanRule]

    def validate(self, item: ClassificationPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_plan_validator() -> ClassificationPlanValidator:
    return ClassificationPlanValidator(
        rules=[ClassificationPlanRequiredTimezoneRule(message="classification plan needs this field"), ClassificationPlanMarginRangeRule(min=3.3, max=2509.1), ClassificationPlanAllowedTitleRule(allowed=["primary"]), ClassificationPlanCodePrefixRule(prefix="ACM"), ClassificationPlanTitleLengthRule(max_length=1000)],
    )


class ClassificationPlanStore(Protocol):
    """Keeps classification plans by code."""

    def find(self, code: str) -> ClassificationPlan | None: ...

    def save(self, item: ClassificationPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationPlan]: ...


@dataclass
class MemoryClassificationPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationPlan]
    order: list[str]

    def find(self, code: str) -> ClassificationPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationPlan) -> None:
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

    def list(self) -> list[ClassificationPlan]:
        out: list[ClassificationPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_plan_store() -> ClassificationPlanStore:
    return MemoryClassificationPlanStore(items={}, order=[])


@dataclass
class CachedClassificationPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationPlanStore
    entries: dict[str, ClassificationPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationPlan]:
        return self.inner.list()


def new_cached_classification_plan_store(
    inner: MemoryClassificationPlanStore,
    ttl: int,
    clock: Clock,
) -> ClassificationPlanStore:
    return CachedClassificationPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationPlanQuery:
    """Selects classification plans. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationPlan]) -> list[ClassificationPlan]:
        matched: list[ClassificationPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_plans(
    store: ClassificationPlanStore,
    query: ClassificationPlanQuery,
) -> list[ClassificationPlan]:
    return query.apply(store.list())


class ClassificationPlanModifier(Protocol):
    """One step of the classification plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationPlan, value: float) -> float: ...


@dataclass
class CapClassificationPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredClassificationPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ClassificationPlanMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ClassificationPlan, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class RoundingClassificationPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumClassificationPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationPlanEngine:
    """Runs the classification plan steps in order and keeps a trace of each."""

    steps: list[ClassificationPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ClassificationPlan) -> float:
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

    def evaluate_all(self, items: list[ClassificationPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_classification_plan_engine() -> ClassificationPlanEngine:
    return ClassificationPlanEngine(
        steps=[CapClassificationPlanAdjuster(cap=44507.0), TieredClassificationPlanAdjuster(bounds=[845.0, 6272.0, 7974.0, 8951.0], rates=[1.16, 0.81, 1.06, 0.85]), ClassificationPlanMarginOffsetAdjuster(weight=0.23), RoundingClassificationPlanAdjuster(step=1.0), MinimumClassificationPlanAdjuster(minimum=49.0)],
        trace=[],
        floor=0.2,
        ceiling=96860.3,
    )


@dataclass
class ClassificationPlanView:
    """How screens and exports show a classification plan."""

    code_text: str
    title: str
    visible: str
    margin: str
    timezone_text: str
    status_label: str


def to_classification_plan_view(item: ClassificationPlan) -> ClassificationPlanView:
    return ClassificationPlanView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 80),
        visible=f"{item.visible}",
        margin=format(item.margin, ".2f"),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_classification_plan_views(items: list[ClassificationPlan]) -> list[ClassificationPlanView]:
    views: list[ClassificationPlanView] = []
    for item in items:
        views.append(to_classification_plan_view(item))
    return views


def sum_classification_plan_view(view: ClassificationPlanView) -> float:
    parsed_margin = float(view.margin)
    return parsed_margin


@dataclass
class ClassificationPlanWorkflow:
    """Moves classification plans through their life cycle and keeps a journal of what it did."""

    store: ClassificationPlanStore
    validator: ClassificationPlanValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification plan {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_classification_plan_workflow(store: ClassificationPlanStore, clock: Clock) -> ClassificationPlanWorkflow:
    return ClassificationPlanWorkflow(
        store=store,
        validator=default_classification_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_plan_engine(),
    )


def classify_classification_plan(score: float) -> str:
    """Names the band a classification plan score falls in."""
    if score < 17.8:
        return "elevated"
    if score < 26.3:
        return "low"
    if score < 37.0:
        return "watch"
    return "ok"


def normalize_classification_plan_code(code: str) -> str:
    """Puts a classification plan code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"


def classification_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
