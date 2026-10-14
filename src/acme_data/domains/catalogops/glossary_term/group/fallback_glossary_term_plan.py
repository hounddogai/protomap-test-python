"""Fallback glossary term plans: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackGlossaryTermPlanStatus(StrEnum):
    """Where a fallback glossary term plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackGlossaryTermPlan:
    """A fallback glossary term plan. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    limit: int
    budget: float
    discount: float
    notes: str
    attempts: int
    status: FallbackGlossaryTermPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGlossaryTermPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackGlossaryTermPlanStatus) -> bool:
        match self.status:
            case FallbackGlossaryTermPlanStatus.PLANNED:
                return next_ == FallbackGlossaryTermPlanStatus.IN_PROGRESS
            case FallbackGlossaryTermPlanStatus.SCHEDULED:
                match next_:
                    case FallbackGlossaryTermPlanStatus.IN_PROGRESS | FallbackGlossaryTermPlanStatus.COMPLETED:
                        return True
                return False
            case FallbackGlossaryTermPlanStatus.IN_PROGRESS:
                return next_ == FallbackGlossaryTermPlanStatus.CANCELLED
            case FallbackGlossaryTermPlanStatus.COMPLETED:
                return next_ == FallbackGlossaryTermPlanStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackGlossaryTermPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback glossary term plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(self.discount - self.budget, 2)

    def copy(self) -> FallbackGlossaryTermPlan:
        return FallbackGlossaryTermPlan(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            limit=self.limit,
            budget=self.budget,
            discount=self.discount,
            notes=self.notes,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_glossary_term_plan(code: str, name: str) -> FallbackGlossaryTermPlan:
    """Starts a fallback glossary term plan in status planned."""
    return FallbackGlossaryTermPlan(
        code=code,
        name=name,
        feature_name="",
        limit=0,
        budget=0.0,
        discount=0.0,
        notes="",
        attempts=0,
        status=FallbackGlossaryTermPlanStatus.PLANNED,
    )


class FallbackGlossaryTermPlanRule(Protocol):
    """A rule a fallback glossary term plan must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]: ...


@dataclass
class FallbackGlossaryTermPlanNameLengthRule:
    max_length: int

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGlossaryTermPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGlossaryTermPlanRequiredNameRule:
    message: str

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGlossaryTermPlanRequiredCodeRule:
    message: str

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGlossaryTermPlanLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class FallbackGlossaryTermPlanCodePrefixRule:
    prefix: str

    def check(self, item: FallbackGlossaryTermPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackGlossaryTermPlanValidator:
    """Runs every rule of a fallback glossary term plan."""

    rules: list[FallbackGlossaryTermPlanRule]

    def validate(self, item: FallbackGlossaryTermPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackGlossaryTermPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGlossaryTermPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_glossary_term_plan_validator() -> FallbackGlossaryTermPlanValidator:
    return FallbackGlossaryTermPlanValidator(
        rules=[FallbackGlossaryTermPlanNameLengthRule(max_length=120), FallbackGlossaryTermPlanAttemptsRangeRule(min=80, max=86400), FallbackGlossaryTermPlanRequiredNameRule(message="fallback glossary term plan needs this field"), FallbackGlossaryTermPlanRequiredCodeRule(message="fallback glossary term plan needs an entry"), FallbackGlossaryTermPlanLimitRangeRule(min=32, max=255), FallbackGlossaryTermPlanCodePrefixRule(prefix="OPS")],
    )


class FallbackGlossaryTermPlanStore(Protocol):
    """Keeps fallback glossary term plans by code."""

    def find(self, code: str) -> FallbackGlossaryTermPlan | None: ...

    def save(self, item: FallbackGlossaryTermPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGlossaryTermPlan]: ...


@dataclass
class MemoryFallbackGlossaryTermPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGlossaryTermPlan]
    order: list[str]

    def find(self, code: str) -> FallbackGlossaryTermPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGlossaryTermPlan) -> None:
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

    def list(self) -> list[FallbackGlossaryTermPlan]:
        out: list[FallbackGlossaryTermPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_glossary_term_plan_store() -> FallbackGlossaryTermPlanStore:
    return MemoryFallbackGlossaryTermPlanStore(items={}, order=[])


@dataclass
class CachedFallbackGlossaryTermPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGlossaryTermPlanStore
    entries: dict[str, FallbackGlossaryTermPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGlossaryTermPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGlossaryTermPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGlossaryTermPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGlossaryTermPlan]:
        return self.inner.list()


def new_cached_fallback_glossary_term_plan_store(
    inner: MemoryFallbackGlossaryTermPlanStore,
    ttl: int,
    clock: Clock,
) -> FallbackGlossaryTermPlanStore:
    return CachedFallbackGlossaryTermPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGlossaryTermPlanQuery:
    """Selects fallback glossary term plans. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGlossaryTermPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGlossaryTermPlan]) -> list[FallbackGlossaryTermPlan]:
        matched: list[FallbackGlossaryTermPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_glossary_term_plans(
    store: FallbackGlossaryTermPlanStore,
    query: FallbackGlossaryTermPlanQuery,
) -> list[FallbackGlossaryTermPlan]:
    return query.apply(store.list())


class FallbackGlossaryTermPlanAdjuster(Protocol):
    """One step of the fallback glossary term plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGlossaryTermPlan, value: float) -> float: ...


@dataclass
class CapFallbackGlossaryTermPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackGlossaryTermPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameFallbackGlossaryTermPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackGlossaryTermPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackGlossaryTermPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackGlossaryTermPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackGlossaryTermPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackGlossaryTermPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackGlossaryTermPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackGlossaryTermPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackGlossaryTermPlanEngine:
    """Runs the fallback glossary term plan steps in order and keeps a trace of each."""

    steps: list[FallbackGlossaryTermPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackGlossaryTermPlan) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[FallbackGlossaryTermPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_glossary_term_plan_engine(flags: Registry) -> FallbackGlossaryTermPlanEngine:
    return FallbackGlossaryTermPlanEngine(
        steps=[CapFallbackGlossaryTermPlanAdjuster(cap=20326.0), NameFallbackGlossaryTermPlanAdjuster(factors={"east": 1.39, "north": 0.79}), RoundingFallbackGlossaryTermPlanAdjuster(step=0.1), FlaggedFallbackGlossaryTermPlanAdjuster(flags=flags, flag="fallback-glossary-term-plan-strict", percent=8.4), MinimumFallbackGlossaryTermPlanAdjuster(minimum=6.5)],
        trace=[],
        floor=0.3,
        ceiling=77965.2,
    )


@dataclass
class FallbackGlossaryTermPlanView:
    """How screens and exports show a fallback glossary term plan."""

    code_text: str
    name_text: str
    feature_name: str
    limit: str
    budget: str
    discount: str
    notes: str
    attempts: str
    status_label: str


def to_fallback_glossary_term_plan_view(item: FallbackGlossaryTermPlan) -> FallbackGlossaryTermPlanView:
    return FallbackGlossaryTermPlanView(
        code_text=truncate(item.code, 40),
        name_text=truncate(item.name, 120),
        feature_name=truncate(item.feature_name, 64),
        limit=str(item.limit),
        budget=format(item.budget, ".2f"),
        discount=format(item.discount, ".2f"),
        notes=item.notes,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_glossary_term_plan_views(
    items: list[FallbackGlossaryTermPlan],
) -> list[FallbackGlossaryTermPlanView]:
    views: list[FallbackGlossaryTermPlanView] = []
    for item in items:
        views.append(to_fallback_glossary_term_plan_view(item))
    return views


def sum_fallback_glossary_term_plan_view(view: FallbackGlossaryTermPlanView) -> float:
    parsed_limit = int(view.limit)
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    return float(parsed_limit) + parsed_budget + parsed_discount


def merge_fallback_glossary_term_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_glossary_term_plan_code(code: str) -> str:
    """Puts a fallback glossary term plan code in its canonical FGTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FGTP-"):
        return clean
    return f"FGTP-{clean.replace(' ', '-')}"


def classify_fallback_glossary_term_plan(score: float) -> str:
    """Names the band a fallback glossary term plan score falls in."""
    if score < 60.0:
        return "ok"
    if score < 63.0:
        return "elevated"
    return "low"
