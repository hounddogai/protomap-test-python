"""Manual dimension plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualDimensionPlanStatus(StrEnum):
    """Where a manual dimension plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualDimensionPlan:
    """A manual dimension plan. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    summary: str
    archived: bool
    name: str
    currency: str
    discount: float
    timezone: str
    ratio: float
    status: ManualDimensionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDimensionPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualDimensionPlanStatus) -> bool:
        match self.status:
            case ManualDimensionPlanStatus.PROPOSED:
                match next_:
                    case ManualDimensionPlanStatus.REJECTED:
                        return True
                return False
            case ManualDimensionPlanStatus.APPROVED:
                match next_:
                    case ManualDimensionPlanStatus.REJECTED:
                        return True
                return False
            case ManualDimensionPlanStatus.REJECTED:
                match next_:
                    case ManualDimensionPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDimensionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dimension plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual dimension plan'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.ratio - self.discount, 2)

    def copy(self) -> ManualDimensionPlan:
        return ManualDimensionPlan(
            code=self.code,
            title=self.title,
            notes=self.notes,
            summary=self.summary,
            archived=self.archived,
            name=self.name,
            currency=self.currency,
            discount=self.discount,
            timezone=self.timezone,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_dimension_plan(code: str, title: str) -> ManualDimensionPlan:
    """Starts a manual dimension plan in status proposed."""
    return ManualDimensionPlan(
        code=code,
        title=title,
        notes="",
        summary="",
        archived=False,
        name="",
        currency="",
        discount=0.0,
        timezone="",
        ratio=0.0,
        status=ManualDimensionPlanStatus.PROPOSED,
    )


class ManualDimensionPlanRule(Protocol):
    """A rule a manual dimension plan must pass. Check returns its problems, or none."""

    def check(self, item: ManualDimensionPlan) -> list[str]: ...


@dataclass
class ManualDimensionPlanCodePrefixRule:
    prefix: str

    def check(self, item: ManualDimensionPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDimensionPlanRequiredCodeRule:
    message: str

    def check(self, item: ManualDimensionPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDimensionPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualDimensionPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class ManualDimensionPlanNotesLengthRule:
    max_length: int

    def check(self, item: ManualDimensionPlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionPlanCodeLengthRule:
    max_length: int

    def check(self, item: ManualDimensionPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionPlanRequiredSummaryRule:
    message: str

    def check(self, item: ManualDimensionPlan) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDimensionPlanValidator:
    """Runs every rule of a manual dimension plan."""

    rules: list[ManualDimensionPlanRule]

    def validate(self, item: ManualDimensionPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualDimensionPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDimensionPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dimension_plan_validator() -> ManualDimensionPlanValidator:
    return ManualDimensionPlanValidator(
        rules=[ManualDimensionPlanCodePrefixRule(prefix="OPS"), ManualDimensionPlanRequiredCodeRule(message="manual dimension plan needs this field"), ManualDimensionPlanAllowedCodeRule(allowed=["weighted"]), ManualDimensionPlanNotesLengthRule(max_length=86400), ManualDimensionPlanCodeLengthRule(max_length=1000), ManualDimensionPlanRequiredSummaryRule(message="manual dimension plan needs a value")],
    )


class ManualDimensionPlanStore(Protocol):
    """Keeps manual dimension plans by code."""

    def find(self, code: str) -> ManualDimensionPlan | None: ...

    def save(self, item: ManualDimensionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDimensionPlan]: ...


@dataclass
class MemoryManualDimensionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDimensionPlan]
    order: list[str]

    def find(self, code: str) -> ManualDimensionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDimensionPlan) -> None:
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

    def list(self) -> list[ManualDimensionPlan]:
        out: list[ManualDimensionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_dimension_plan_store() -> ManualDimensionPlanStore:
    return MemoryManualDimensionPlanStore(items={}, order=[])


@dataclass
class CachedManualDimensionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDimensionPlanStore
    entries: dict[str, ManualDimensionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDimensionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDimensionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDimensionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDimensionPlan]:
        return self.inner.list()


def new_cached_manual_dimension_plan_store(
    inner: MemoryManualDimensionPlanStore,
    ttl: int,
    clock: Clock,
) -> ManualDimensionPlanStore:
    return CachedManualDimensionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDimensionPlanQuery:
    """Selects manual dimension plans. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDimensionPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDimensionPlan]) -> list[ManualDimensionPlan]:
        matched: list[ManualDimensionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_dimension_plans(
    store: ManualDimensionPlanStore,
    query: ManualDimensionPlanQuery,
) -> list[ManualDimensionPlan]:
    return query.apply(store.list())


class ManualDimensionPlanFactor(Protocol):
    """One step of the manual dimension plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDimensionPlan, value: float) -> float: ...


@dataclass
class CapManualDimensionPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDimensionPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualDimensionPlanRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ManualDimensionPlan, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RoundingManualDimensionPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDimensionPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualDimensionPlanEngine:
    """Runs the manual dimension plan steps in order and keeps a trace of each."""

    steps: list[ManualDimensionPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualDimensionPlan) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDimensionPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_dimension_plan_engine() -> ManualDimensionPlanEngine:
    return ManualDimensionPlanEngine(
        steps=[CapManualDimensionPlanAdjuster(cap=31886.0), ManualDimensionPlanRatioOffsetAdjuster(weight=1.63), RoundingManualDimensionPlanAdjuster(step=0.1)],
        trace=[],
        floor=3.6,
        ceiling=21027.8,
    )


@dataclass
class ManualDimensionPlanView:
    """How screens and exports show a manual dimension plan."""

    code: str
    title_text: str
    notes: str
    summary: str
    archived_text: str
    name: str
    currency: str
    discount: str
    timezone_text: str
    ratio_text: str
    status_label: str


def to_manual_dimension_plan_view(item: ManualDimensionPlan) -> ManualDimensionPlanView:
    return ManualDimensionPlanView(
        code=item.code,
        title_text=truncate(item.title, 40),
        notes=item.notes,
        summary=item.summary,
        archived_text=f"{item.archived}",
        name=truncate(item.name, 80),
        currency=item.currency,
        discount=format(item.discount, ".2f"),
        timezone_text=item.timezone,
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_dimension_plan_views(items: list[ManualDimensionPlan]) -> list[ManualDimensionPlanView]:
    views: list[ManualDimensionPlanView] = []
    for item in items:
        views.append(to_manual_dimension_plan_view(item))
    return views


def sum_manual_dimension_plan_view(view: ManualDimensionPlanView) -> float:
    parsed_discount = float(view.discount)
    parsed_ratio = float(view.ratio_text)
    return parsed_discount + parsed_ratio


@dataclass
class ManualDimensionPlanService:
    """Moves manual dimension plans through their life cycle and keeps a journal of what it did."""

    store: ManualDimensionPlanStore
    validator: ManualDimensionPlanValidator
    clock: Clock
    journal: list[str]
    engine: ManualDimensionPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dimension plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDimensionPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dimension plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDimensionPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual dimension plan {code} not found")
        result = self.engine.run(item)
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


def new_manual_dimension_plan_service(store: ManualDimensionPlanStore, clock: Clock) -> ManualDimensionPlanService:
    return ManualDimensionPlanService(
        store=store,
        validator=default_manual_dimension_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_dimension_plan_engine(),
    )


def normalize_manual_dimension_plan_code(code: str) -> str:
    """Puts a manual dimension plan code in its canonical MDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDP-"):
        return clean
    return f"MDP-{clean.replace(' ', '-')}"


def classify_manual_dimension_plan(score: float) -> str:
    """Names the band a manual dimension plan score falls in."""
    if score < 58.7:
        return "ok"
    if score < 94.9:
        return "low"
    return "elevated"
