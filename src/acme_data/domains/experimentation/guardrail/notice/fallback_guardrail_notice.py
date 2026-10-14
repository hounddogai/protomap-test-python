"""Fallback guardrail notices: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_draft.weighted_exposure_draft import (
    WeightedExposureDraft,
    normalize_weighted_exposure_draft_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackGuardrailNoticeStatus(StrEnum):
    """Where a fallback guardrail notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackGuardrailNotice:
    """A fallback guardrail notice as the guardrail team keeps it."""

    code: str
    name: str
    window_days: int
    amount: float
    column: str
    status: FallbackGuardrailNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGuardrailNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackGuardrailNoticeStatus) -> bool:
        match self.status:
            case FallbackGuardrailNoticeStatus.CREATED:
                return next_ == FallbackGuardrailNoticeStatus.PUBLISHED
            case FallbackGuardrailNoticeStatus.VALIDATED:
                match next_:
                    case FallbackGuardrailNoticeStatus.PUBLISHED | FallbackGuardrailNoticeStatus.RETIRED:
                        return True
                return False
            case FallbackGuardrailNoticeStatus.PUBLISHED:
                return next_ == FallbackGuardrailNoticeStatus.RETIRED
        return False

    def move_to(self, next_: FallbackGuardrailNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback guardrail notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(self.amount * float(self.window_days), 2)

    def copy(self) -> FallbackGuardrailNotice:
        return FallbackGuardrailNotice(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            amount=self.amount,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_guardrail_notice(code: str, name: str) -> FallbackGuardrailNotice:
    """Starts a fallback guardrail notice in status created."""
    return FallbackGuardrailNotice(
        code=code,
        name=name,
        window_days=0,
        amount=0.0,
        column="",
        status=FallbackGuardrailNoticeStatus.CREATED,
    )


class FallbackGuardrailNoticeRule(Protocol):
    """A rule a fallback guardrail notice must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGuardrailNotice) -> list[str]: ...


@dataclass
class FallbackGuardrailNoticeAllowedColumnRule:
    allowed: list[str]

    def check(self, item: FallbackGuardrailNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is above maximum"]
        return []


@dataclass
class FallbackGuardrailNoticeCodeLengthRule:
    max_length: int

    def check(self, item: FallbackGuardrailNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGuardrailNoticeCodePrefixRule:
    prefix: str

    def check(self, item: FallbackGuardrailNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackGuardrailNoticeRequiredCodeRule:
    message: str

    def check(self, item: FallbackGuardrailNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGuardrailNoticeValidator:
    """Runs every rule of a fallback guardrail notice."""

    rules: list[FallbackGuardrailNoticeRule]

    def validate(self, item: FallbackGuardrailNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackGuardrailNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGuardrailNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_guardrail_notice_validator() -> FallbackGuardrailNoticeValidator:
    return FallbackGuardrailNoticeValidator(
        rules=[FallbackGuardrailNoticeAllowedColumnRule(allowed=[]), FallbackGuardrailNoticeCodeLengthRule(max_length=32), FallbackGuardrailNoticeCodePrefixRule(prefix="OPS"), FallbackGuardrailNoticeRequiredCodeRule(message="fallback guardrail notice needs an entry")],
    )


class FallbackGuardrailNoticeStore(Protocol):
    """Keeps fallback guardrail notices by code."""

    def find(self, code: str) -> FallbackGuardrailNotice | None: ...

    def save(self, item: FallbackGuardrailNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGuardrailNotice]: ...


@dataclass
class MemoryFallbackGuardrailNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGuardrailNotice]
    order: list[str]

    def find(self, code: str) -> FallbackGuardrailNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGuardrailNotice) -> None:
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

    def list(self) -> list[FallbackGuardrailNotice]:
        out: list[FallbackGuardrailNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_guardrail_notice_store() -> FallbackGuardrailNoticeStore:
    return MemoryFallbackGuardrailNoticeStore(items={}, order=[])


@dataclass
class CachedFallbackGuardrailNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGuardrailNoticeStore
    entries: dict[str, FallbackGuardrailNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGuardrailNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGuardrailNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGuardrailNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGuardrailNotice]:
        return self.inner.list()


def new_cached_fallback_guardrail_notice_store(
    inner: MemoryFallbackGuardrailNoticeStore,
    ttl: int,
    clock: Clock,
) -> FallbackGuardrailNoticeStore:
    return CachedFallbackGuardrailNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGuardrailNoticeQuery:
    """Selects fallback guardrail notices. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGuardrailNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGuardrailNotice]) -> list[FallbackGuardrailNotice]:
        matched: list[FallbackGuardrailNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_guardrail_notices(
    store: FallbackGuardrailNoticeStore,
    query: FallbackGuardrailNoticeQuery,
) -> list[FallbackGuardrailNotice]:
    return query.apply(store.list())


class FallbackGuardrailNoticeStep(Protocol):
    """One step of the fallback guardrail notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float: ...


@dataclass
class FlaggedFallbackGuardrailNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackGuardrailNoticeAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class RoundingFallbackGuardrailNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackGuardrailNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackGuardrailNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackGuardrailNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackGuardrailNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackGuardrailNoticeEngine:
    """Runs the fallback guardrail notice steps in order and keeps a trace of each."""

    steps: list[FallbackGuardrailNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackGuardrailNotice) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackGuardrailNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_guardrail_notice_engine(flags: Registry) -> FallbackGuardrailNoticeEngine:
    return FallbackGuardrailNoticeEngine(
        steps=[FlaggedFallbackGuardrailNoticeAdjuster(flags=flags, flag="fallback-guardrail-notice-global", percent=0.6), FallbackGuardrailNoticeAmountOffsetAdjuster(weight=0.88), RoundingFallbackGuardrailNoticeAdjuster(step=0.1), PercentFallbackGuardrailNoticeAdjuster(percent=16.9), CapFallbackGuardrailNoticeAdjuster(cap=13219.0), MinimumFallbackGuardrailNoticeAdjuster(minimum=42.8)],
        trace=[],
        floor=4.7,
        ceiling=11644.7,
    )


@dataclass
class FallbackGuardrailNoticeView:
    """How screens and exports show a fallback guardrail notice."""

    code: str
    name_text: str
    window_days: str
    amount: str
    column_text: str
    status_label: str


def to_fallback_guardrail_notice_view(item: FallbackGuardrailNotice) -> FallbackGuardrailNoticeView:
    return FallbackGuardrailNoticeView(
        code=item.code,
        name_text=truncate(item.name, 64),
        window_days=str(item.window_days),
        amount=format(item.amount, ".2f"),
        column_text=truncate(item.column, 80),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_guardrail_notice_views(items: list[FallbackGuardrailNotice]) -> list[FallbackGuardrailNoticeView]:
    views: list[FallbackGuardrailNoticeView] = []
    for item in items:
        views.append(to_fallback_guardrail_notice_view(item))
    return views


def sum_fallback_guardrail_notice_view(view: FallbackGuardrailNoticeView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_amount = float(view.amount)
    return float(parsed_window_days) + parsed_amount


@dataclass
class FallbackGuardrailNoticeReport:
    """Totals of fallback guardrail notices by name."""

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


def build_fallback_guardrail_notice_report(
    title: str,
    items: list[FallbackGuardrailNotice],
    clock: Clock,
) -> FallbackGuardrailNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackGuardrailNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackGuardrailNoticeWorkflow:
    """Moves fallback guardrail notices through their life cycle and keeps a journal of what it did."""

    store: FallbackGuardrailNoticeStore
    validator: FallbackGuardrailNoticeValidator
    clock: Clock
    journal: list[str]
    engine: FallbackGuardrailNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackGuardrailNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackGuardrailNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback guardrail notice {code} not found")
        result = self.engine.evaluate(item)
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


def new_fallback_guardrail_notice_workflow(
    store: FallbackGuardrailNoticeStore,
    clock: Clock,
    flags: Registry,
) -> FallbackGuardrailNoticeWorkflow:
    return FallbackGuardrailNoticeWorkflow(
        store=store,
        validator=default_fallback_guardrail_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_guardrail_notice_engine(flags),
    )


def fallback_guardrail_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def fallback_guardrail_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_fallback_guardrail_notice_code(code: str) -> str:
    """Puts a fallback guardrail notice code in its canonical FGN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FGN-"):
        return clean
    return f"FGN-{clean.replace(' ', '-')}"


def fallback_guardrail_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_exposure_drafts_for_notice(items: list[WeightedExposureDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_fallback_guardrail_notices_from_draft(
    items: list[WeightedExposureDraft],
) -> list[FallbackGuardrailNotice]:
    out: list[FallbackGuardrailNotice] = []
    for item in items:
        derived = new_fallback_guardrail_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_fallback_guardrail_notice(item: FallbackGuardrailNotice) -> str:
    return normalize_weighted_exposure_draft_code(item.code)
