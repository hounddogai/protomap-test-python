"""Masking rule thresholds: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleThresholdStatus(StrEnum):
    """Where a masking rule threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MaskingRuleThreshold:
    """One masking rule threshold, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    maximum: float
    attributes: dict[str, str]
    currency: str
    amount: float
    status: MaskingRuleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleThresholdStatus) -> bool:
        match self.status:
            case MaskingRuleThresholdStatus.PROPOSED:
                match next_:
                    case MaskingRuleThresholdStatus.APPROVED:
                        return True
                return False
            case MaskingRuleThresholdStatus.APPROVED:
                match next_:
                    case MaskingRuleThresholdStatus.REJECTED | MaskingRuleThresholdStatus.WITHDRAWN:
                        return True
                return False
            case MaskingRuleThresholdStatus.REJECTED:
                match next_:
                    case MaskingRuleThresholdStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.maximum * self.amount, 2)

    def copy(self) -> MaskingRuleThreshold:
        return MaskingRuleThreshold(
            code=self.code,
            title=self.title,
            notes=self.notes,
            maximum=self.maximum,
            attributes=self.attributes,
            currency=self.currency,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_threshold(code: str, title: str) -> MaskingRuleThreshold:
    """Starts a masking rule threshold in status proposed."""
    return MaskingRuleThreshold(
        code=code,
        title=title,
        notes="",
        maximum=0.0,
        attributes={},
        currency="",
        amount=0.0,
        status=MaskingRuleThresholdStatus.PROPOSED,
    )


class MaskingRuleThresholdRule(Protocol):
    """A rule a masking rule threshold must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleThreshold) -> list[str]: ...


@dataclass
class MaskingRuleThresholdNotesLengthRule:
    max_length: int

    def check(self, item: MaskingRuleThreshold) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleThresholdCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleThresholdMaximumRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleThreshold) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleThresholdCurrencyLengthRule:
    max_length: int

    def check(self, item: MaskingRuleThreshold) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleThresholdValidator:
    """Runs every rule of a masking rule threshold."""

    rules: list[MaskingRuleThresholdRule]

    def validate(self, item: MaskingRuleThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_threshold_validator() -> MaskingRuleThresholdValidator:
    return MaskingRuleThresholdValidator(
        rules=[MaskingRuleThresholdNotesLengthRule(max_length=255), MaskingRuleThresholdCodeLengthRule(max_length=120), MaskingRuleThresholdMaximumRangeRule(min=4.8, max=4182.1), MaskingRuleThresholdCurrencyLengthRule(max_length=3600)],
    )


class MaskingRuleThresholdStore(Protocol):
    """Keeps masking rule thresholds by code."""

    def find(self, code: str) -> MaskingRuleThreshold | None: ...

    def save(self, item: MaskingRuleThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleThreshold]: ...


@dataclass
class MemoryMaskingRuleThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleThreshold]
    order: list[str]

    def find(self, code: str) -> MaskingRuleThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleThreshold) -> None:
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

    def list(self) -> list[MaskingRuleThreshold]:
        out: list[MaskingRuleThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_threshold_store() -> MaskingRuleThresholdStore:
    return MemoryMaskingRuleThresholdStore(items={}, order=[])


@dataclass
class CachedMaskingRuleThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleThresholdStore
    entries: dict[str, MaskingRuleThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleThreshold]:
        return self.inner.list()


def new_cached_masking_rule_threshold_store(
    inner: MemoryMaskingRuleThresholdStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleThresholdStore:
    return CachedMaskingRuleThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleThresholdQuery:
    """Selects masking rule thresholds. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleThreshold]) -> list[MaskingRuleThreshold]:
        matched: list[MaskingRuleThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_thresholds(
    store: MaskingRuleThresholdStore,
    query: MaskingRuleThresholdQuery,
) -> list[MaskingRuleThreshold]:
    return query.apply(store.list())


class MaskingRuleThresholdFactor(Protocol):
    """One step of the masking rule threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleThreshold, value: float) -> float: ...


@dataclass
class PercentMaskingRuleThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMaskingRuleThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleMaskingRuleThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MaskingRuleThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleThresholdEngine:
    """Runs the masking rule threshold steps in order and keeps a trace of each."""

    steps: list[MaskingRuleThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleThreshold) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[MaskingRuleThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_threshold_engine() -> MaskingRuleThresholdEngine:
    return MaskingRuleThresholdEngine(
        steps=[PercentMaskingRuleThresholdAdjuster(percent=22.2), CapMaskingRuleThresholdAdjuster(cap=14581.0), TitleMaskingRuleThresholdAdjuster(factors={"east": 0.9, "online": 1.3, "retail": 1.14})],
        trace=[],
        floor=0.3,
        ceiling=10423.7,
    )


@dataclass
class MaskingRuleThresholdView:
    """How screens and exports show a masking rule threshold."""

    code_text: str
    title: str
    notes: str
    maximum: str
    currency: str
    amount: str
    status_label: str


def to_masking_rule_threshold_view(item: MaskingRuleThreshold) -> MaskingRuleThresholdView:
    return MaskingRuleThresholdView(
        code_text=item.code,
        title=truncate(item.title, 64),
        notes=truncate(item.notes, 120),
        maximum=format(item.maximum, ".2f"),
        currency=item.currency,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_threshold_views(items: list[MaskingRuleThreshold]) -> list[MaskingRuleThresholdView]:
    views: list[MaskingRuleThresholdView] = []
    for item in items:
        views.append(to_masking_rule_threshold_view(item))
    return views


def sum_masking_rule_threshold_view(view: MaskingRuleThresholdView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_amount = float(view.amount)
    return parsed_maximum + parsed_amount


@dataclass
class MaskingRuleThresholdReport:
    """Totals of masking rule thresholds by title."""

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


def build_masking_rule_threshold_report(
    title: str,
    items: list[MaskingRuleThreshold],
    clock: Clock,
) -> MaskingRuleThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_masking_rule_threshold_code(code: str) -> str:
    """Puts a masking rule threshold code in its canonical MRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRT-"):
        return clean
    return f"MRT-{clean.replace(' ', '-')}"


def masking_rule_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13197.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13197.0:
            break
        spent += amount
        accepted += 1
    return accepted
