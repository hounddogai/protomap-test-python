"""Guardrail notices: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GuardrailNoticeStatus(StrEnum):
    """Where a guardrail notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GuardrailNotice:
    """A guardrail notice as the guardrail team keeps it."""

    code: str
    name: str
    quantity: int
    drift: float
    approved: bool
    owner_team: str
    category: str
    null_ratio: float
    cost: float
    row_count: int
    status: GuardrailNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GuardrailNoticeStatus) -> bool:
        match self.status:
            case GuardrailNoticeStatus.OPEN:
                match next_:
                    case GuardrailNoticeStatus.RESOLVED | GuardrailNoticeStatus.REOPENED:
                        return True
                return False
            case GuardrailNoticeStatus.IN_REVIEW:
                match next_:
                    case GuardrailNoticeStatus.REOPENED:
                        return True
                return False
            case GuardrailNoticeStatus.RESOLVED:
                match next_:
                    case GuardrailNoticeStatus.REOPENED:
                        return True
                return False
            case GuardrailNoticeStatus.REOPENED:
                match next_:
                    case GuardrailNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(float(self.quantity) - float(self.row_count), 2)

    def copy(self) -> GuardrailNotice:
        return GuardrailNotice(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            drift=self.drift,
            approved=self.approved,
            owner_team=self.owner_team,
            category=self.category,
            null_ratio=self.null_ratio,
            cost=self.cost,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_guardrail_notice(code: str, name: str) -> GuardrailNotice:
    """Starts a guardrail notice in status open."""
    return GuardrailNotice(
        code=code,
        name=name,
        quantity=0,
        drift=0.0,
        approved=False,
        owner_team="",
        category="",
        null_ratio=0.0,
        cost=0.0,
        row_count=0,
        status=GuardrailNoticeStatus.OPEN,
    )


class GuardrailNoticeRule(Protocol):
    """A rule a guardrail notice must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailNotice) -> list[str]: ...


@dataclass
class GuardrailNoticeQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailNotice) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailNoticeDriftRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailNotice) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailNoticeCategoryLengthRule:
    max_length: int

    def check(self, item: GuardrailNotice) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailNoticeApprovedGuardRule:
    limit: int

    def check(self, item: GuardrailNotice) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class GuardrailNoticeValidator:
    """Runs every rule of a guardrail notice."""

    rules: list[GuardrailNoticeRule]

    def validate(self, item: GuardrailNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_notice_validator() -> GuardrailNoticeValidator:
    return GuardrailNoticeValidator(
        rules=[GuardrailNoticeQuantityRangeRule(min=255, max=1000), GuardrailNoticeDriftRangeRule(min=2.2, max=3181.7), GuardrailNoticeCategoryLengthRule(max_length=86400), GuardrailNoticeApprovedGuardRule(limit=255)],
    )


class GuardrailNoticeStore(Protocol):
    """Keeps guardrail notices by code."""

    def find(self, code: str) -> GuardrailNotice | None: ...

    def save(self, item: GuardrailNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailNotice]: ...


@dataclass
class MemoryGuardrailNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailNotice]
    order: list[str]

    def find(self, code: str) -> GuardrailNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailNotice) -> None:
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

    def list(self) -> list[GuardrailNotice]:
        out: list[GuardrailNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_notice_store() -> GuardrailNoticeStore:
    return MemoryGuardrailNoticeStore(items={}, order=[])


@dataclass
class CachedGuardrailNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailNoticeStore
    entries: dict[str, GuardrailNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailNotice]:
        return self.inner.list()


def new_cached_guardrail_notice_store(
    inner: MemoryGuardrailNoticeStore,
    ttl: int,
    clock: Clock,
) -> GuardrailNoticeStore:
    return CachedGuardrailNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailNoticeQuery:
    """Selects guardrail notices. Empty fields match all."""

    owner_team: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailNotice]) -> list[GuardrailNotice]:
        matched: list[GuardrailNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_notices(store: GuardrailNoticeStore, query: GuardrailNoticeQuery) -> list[GuardrailNotice]:
    return query.apply(store.list())


class GuardrailNoticeModifier(Protocol):
    """One step of the guardrail notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailNotice, value: float) -> float: ...


@dataclass
class RoundingGuardrailNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGuardrailNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GuardrailNoticeCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: GuardrailNotice, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class GuardrailNoticeEngine:
    """Runs the guardrail notice steps in order and keeps a trace of each."""

    steps: list[GuardrailNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailNotice) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[GuardrailNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_notice_engine() -> GuardrailNoticeEngine:
    return GuardrailNoticeEngine(
        steps=[RoundingGuardrailNoticeAdjuster(step=0.05), CapGuardrailNoticeAdjuster(cap=29936.0), GuardrailNoticeCostOffsetAdjuster(weight=1.86)],
        trace=[],
        floor=1.1,
        ceiling=12366.8,
    )


@dataclass
class GuardrailNoticeView:
    """How screens and exports show a guardrail notice."""

    code_text: str
    name_text: str
    quantity: str
    drift: str
    approved_text: str
    owner_team_text: str
    category_text: str
    null_ratio_text: str
    cost: str
    row_count: str
    status_label: str


def to_guardrail_notice_view(item: GuardrailNotice) -> GuardrailNoticeView:
    return GuardrailNoticeView(
        code_text=item.code,
        name_text=truncate(item.name, 80),
        quantity=str(item.quantity),
        drift=format(item.drift, ".2f"),
        approved_text=f"{item.approved}",
        owner_team_text=item.owner_team,
        category_text=item.category,
        null_ratio_text=format(item.null_ratio, ".2f"),
        cost=format(item.cost, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_notice_views(items: list[GuardrailNotice]) -> list[GuardrailNoticeView]:
    views: list[GuardrailNoticeView] = []
    for item in items:
        views.append(to_guardrail_notice_view(item))
    return views


def sum_guardrail_notice_view(view: GuardrailNoticeView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_drift = float(view.drift)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_quantity) + parsed_drift + parsed_null_ratio


@dataclass
class GuardrailNoticeService:
    """Moves guardrail notices through their life cycle and keeps a journal of what it did."""

    store: GuardrailNoticeStore
    validator: GuardrailNoticeValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_guardrail_notice_service(store: GuardrailNoticeStore, clock: Clock) -> GuardrailNoticeService:
    return GuardrailNoticeService(
        store=store,
        validator=default_guardrail_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_notice_engine(),
    )


def normalize_guardrail_notice_code(code: str) -> str:
    """Puts a guardrail notice code in its canonical GN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GN-"):
        return clean
    return f"GN-{clean.replace(' ', '-')}"


def classify_guardrail_notice(score: float) -> str:
    """Names the band a guardrail notice score falls in."""
    if score < 33.6:
        return "minimal"
    if score < 61.0:
        return "low"
    if score < 85.7:
        return "high"
    if score < 86.6:
        return "watch"
    return "elevated"
