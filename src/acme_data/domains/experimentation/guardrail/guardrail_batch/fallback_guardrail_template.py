"""Fallback guardrail templates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackGuardrailTemplateStatus(StrEnum):
    """Where a fallback guardrail template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackGuardrailTemplate:
    """One fallback guardrail template, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    contact_email: str
    source: str
    locale: str
    job_id: str
    pinned: bool
    segment: str
    owner_team: str
    quantity: int
    status: FallbackGuardrailTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGuardrailTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackGuardrailTemplateStatus) -> bool:
        match self.status:
            case FallbackGuardrailTemplateStatus.REQUESTED:
                match next_:
                    case FallbackGuardrailTemplateStatus.GRANTED | FallbackGuardrailTemplateStatus.REVOKED:
                        return True
                return False
            case FallbackGuardrailTemplateStatus.GRANTED:
                match next_:
                    case FallbackGuardrailTemplateStatus.REVOKED | FallbackGuardrailTemplateStatus.EXPIRED:
                        return True
                return False
            case FallbackGuardrailTemplateStatus.REVOKED:
                return next_ == FallbackGuardrailTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackGuardrailTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback guardrail template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> FallbackGuardrailTemplate:
        return FallbackGuardrailTemplate(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            contact_email=self.contact_email,
            source=self.source,
            locale=self.locale,
            job_id=self.job_id,
            pinned=self.pinned,
            segment=self.segment,
            owner_team=self.owner_team,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_guardrail_template(code: str, label: str) -> FallbackGuardrailTemplate:
    """Starts a fallback guardrail template in status requested."""
    return FallbackGuardrailTemplate(
        code=code,
        label=label,
        reviewer="",
        contact_email="",
        source="",
        locale="",
        job_id="",
        pinned=False,
        segment="",
        owner_team="",
        quantity=0,
        status=FallbackGuardrailTemplateStatus.REQUESTED,
    )


class FallbackGuardrailTemplateRule(Protocol):
    """A rule a fallback guardrail template must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGuardrailTemplate) -> list[str]: ...


@dataclass
class FallbackGuardrailTemplateLabelLengthRule:
    max_length: int

    def check(self, item: FallbackGuardrailTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGuardrailTemplateContactEmailLengthRule:
    max_length: int

    def check(self, item: FallbackGuardrailTemplate) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGuardrailTemplateReviewerLengthRule:
    max_length: int

    def check(self, item: FallbackGuardrailTemplate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGuardrailTemplateValidator:
    """Runs every rule of a fallback guardrail template."""

    rules: list[FallbackGuardrailTemplateRule]

    def validate(self, item: FallbackGuardrailTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackGuardrailTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGuardrailTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_guardrail_template_validator() -> FallbackGuardrailTemplateValidator:
    return FallbackGuardrailTemplateValidator(
        rules=[FallbackGuardrailTemplateLabelLengthRule(max_length=80), FallbackGuardrailTemplateContactEmailLengthRule(max_length=32), FallbackGuardrailTemplateReviewerLengthRule(max_length=120)],
    )


class FallbackGuardrailTemplateStore(Protocol):
    """Keeps fallback guardrail templates by code."""

    def find(self, code: str) -> FallbackGuardrailTemplate | None: ...

    def save(self, item: FallbackGuardrailTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGuardrailTemplate]: ...


@dataclass
class MemoryFallbackGuardrailTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGuardrailTemplate]
    order: list[str]

    def find(self, code: str) -> FallbackGuardrailTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGuardrailTemplate) -> None:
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

    def list(self) -> list[FallbackGuardrailTemplate]:
        out: list[FallbackGuardrailTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_guardrail_template_store() -> FallbackGuardrailTemplateStore:
    return MemoryFallbackGuardrailTemplateStore(items={}, order=[])


@dataclass
class CachedFallbackGuardrailTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGuardrailTemplateStore
    entries: dict[str, FallbackGuardrailTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGuardrailTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGuardrailTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGuardrailTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGuardrailTemplate]:
        return self.inner.list()


def new_cached_fallback_guardrail_template_store(
    inner: MemoryFallbackGuardrailTemplateStore,
    ttl: int,
    clock: Clock,
) -> FallbackGuardrailTemplateStore:
    return CachedFallbackGuardrailTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGuardrailTemplateQuery:
    """Selects fallback guardrail templates. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGuardrailTemplate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGuardrailTemplate]) -> list[FallbackGuardrailTemplate]:
        matched: list[FallbackGuardrailTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_guardrail_templates(
    store: FallbackGuardrailTemplateStore,
    query: FallbackGuardrailTemplateQuery,
) -> list[FallbackGuardrailTemplate]:
    return query.apply(store.list())


class FallbackGuardrailTemplateStep(Protocol):
    """One step of the fallback guardrail template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGuardrailTemplate, value: float) -> float: ...


@dataclass
class FallbackGuardrailTemplateQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: FallbackGuardrailTemplate, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class SourceFallbackGuardrailTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: FallbackGuardrailTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackGuardrailTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackGuardrailTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackGuardrailTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackGuardrailTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackGuardrailTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackGuardrailTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackGuardrailTemplateEngine:
    """Runs the fallback guardrail template steps in order and keeps a trace of each."""

    steps: list[FallbackGuardrailTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackGuardrailTemplate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackGuardrailTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_guardrail_template_engine() -> FallbackGuardrailTemplateEngine:
    return FallbackGuardrailTemplateEngine(
        steps=[FallbackGuardrailTemplateQuantityOffsetAdjuster(weight=0.98), SourceFallbackGuardrailTemplateAdjuster(factors={"west": 1.38, "central": 1.31, "retail": 0.75}), RoundingFallbackGuardrailTemplateAdjuster(step=0.25), PercentFallbackGuardrailTemplateAdjuster(percent=-18.9), CapFallbackGuardrailTemplateAdjuster(cap=47822.0)],
        trace=[],
        floor=0.9,
        ceiling=62828.0,
    )


@dataclass
class FallbackGuardrailTemplateView:
    """How screens and exports show a fallback guardrail template."""

    code_text: str
    label: str
    reviewer: str
    contact_email: str
    source: str
    locale_text: str
    job_id: str
    pinned: str
    segment: str
    owner_team: str
    quantity: str
    status_label: str


def to_fallback_guardrail_template_view(item: FallbackGuardrailTemplate) -> FallbackGuardrailTemplateView:
    return FallbackGuardrailTemplateView(
        code_text=item.code,
        label=truncate(item.label, 80),
        reviewer=item.reviewer,
        contact_email=item.contact_email,
        source=item.source,
        locale_text=truncate(item.locale, 120),
        job_id=item.job_id,
        pinned=f"{item.pinned}",
        segment=truncate(item.segment, 120),
        owner_team=item.owner_team,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_guardrail_template_views(
    items: list[FallbackGuardrailTemplate],
) -> list[FallbackGuardrailTemplateView]:
    views: list[FallbackGuardrailTemplateView] = []
    for item in items:
        views.append(to_fallback_guardrail_template_view(item))
    return views


def sum_fallback_guardrail_template_view(view: FallbackGuardrailTemplateView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class FallbackGuardrailTemplateWorkflow:
    """Moves fallback guardrail templates through their life cycle and keeps a journal of what it did."""

    store: FallbackGuardrailTemplateStore
    validator: FallbackGuardrailTemplateValidator
    clock: Clock
    journal: list[str]
    engine: FallbackGuardrailTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail template {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackGuardrailTemplateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackGuardrailTemplateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail template {code} not found")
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


def new_fallback_guardrail_template_workflow(
    store: FallbackGuardrailTemplateStore,
    clock: Clock,
) -> FallbackGuardrailTemplateWorkflow:
    return FallbackGuardrailTemplateWorkflow(
        store=store,
        validator=default_fallback_guardrail_template_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_guardrail_template_engine(),
    )


def classify_fallback_guardrail_template(score: float) -> str:
    """Names the band a fallback guardrail template score falls in."""
    if score < 42.1:
        return "elevated"
    if score < 53.7:
        return "critical"
    if score < 72.0:
        return "high"
    return "medium"


def probe_fallback_guardrail_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-guardrail-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_guardrail_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
