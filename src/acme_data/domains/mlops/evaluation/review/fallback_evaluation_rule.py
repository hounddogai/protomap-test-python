"""Fallback evaluation rules: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackEvaluationRuleStatus(StrEnum):
    """Where a fallback evaluation rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackEvaluationRule:
    """A fallback evaluation rule. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    floor_value: float
    external_ref: str
    window_days: int
    quantity: int
    checksum: str
    minimum: float
    watermark: int
    phone: str
    status: FallbackEvaluationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationRuleStatus) -> bool:
        match self.status:
            case FallbackEvaluationRuleStatus.IDLE:
                return next_ == FallbackEvaluationRuleStatus.WARMING
            case FallbackEvaluationRuleStatus.WARMING:
                return next_ == FallbackEvaluationRuleStatus.READY or next_ == FallbackEvaluationRuleStatus.STOPPED
            case FallbackEvaluationRuleStatus.READY:
                return next_ == FallbackEvaluationRuleStatus.DRAINING or next_ == FallbackEvaluationRuleStatus.STOPPED
            case FallbackEvaluationRuleStatus.DRAINING:
                match next_:
                    case FallbackEvaluationRuleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackEvaluationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.quantity) * float(self.limit), 2)

    def copy(self) -> FallbackEvaluationRule:
        return FallbackEvaluationRule(
            code=self.code,
            title=self.title,
            limit=self.limit,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            window_days=self.window_days,
            quantity=self.quantity,
            checksum=self.checksum,
            minimum=self.minimum,
            watermark=self.watermark,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_evaluation_rule(code: str, title: str) -> FallbackEvaluationRule:
    """Starts a fallback evaluation rule in status idle."""
    return FallbackEvaluationRule(
        code=code,
        title=title,
        limit=0,
        floor_value=0.0,
        external_ref="",
        window_days=0,
        quantity=0,
        checksum="",
        minimum=0.0,
        watermark=0,
        phone="",
        status=FallbackEvaluationRuleStatus.IDLE,
    )


class FallbackEvaluationRuleRule(Protocol):
    """A rule a fallback evaluation rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackEvaluationRule) -> list[str]: ...


@dataclass
class FallbackEvaluationRuleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackEvaluationRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackEvaluationRuleTitleLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationRuleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackEvaluationRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackEvaluationRuleRequiredCodeRule:
    message: str

    def check(self, item: FallbackEvaluationRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationRuleLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackEvaluationRule) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackEvaluationRuleValidator:
    """Runs every rule of a fallback evaluation rule."""

    rules: list[FallbackEvaluationRuleRule]

    def validate(self, item: FallbackEvaluationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackEvaluationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackEvaluationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_evaluation_rule_validator() -> FallbackEvaluationRuleValidator:
    return FallbackEvaluationRuleValidator(
        rules=[FallbackEvaluationRuleCodePrefixRule(prefix="X"), FallbackEvaluationRuleTitleLengthRule(max_length=64), FallbackEvaluationRuleCodeLengthRule(max_length=3600), FallbackEvaluationRuleRequiredCodeRule(message="fallback evaluation rule needs a value"), FallbackEvaluationRuleLimitRangeRule(min=1000, max=3600)],
    )


class FallbackEvaluationRuleStore(Protocol):
    """Keeps fallback evaluation rules by code."""

    def find(self, code: str) -> FallbackEvaluationRule | None: ...

    def save(self, item: FallbackEvaluationRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackEvaluationRule]: ...


@dataclass
class MemoryFallbackEvaluationRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackEvaluationRule]
    order: list[str]

    def find(self, code: str) -> FallbackEvaluationRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackEvaluationRule) -> None:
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

    def list(self) -> list[FallbackEvaluationRule]:
        out: list[FallbackEvaluationRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_evaluation_rule_store() -> FallbackEvaluationRuleStore:
    return MemoryFallbackEvaluationRuleStore(items={}, order=[])


@dataclass
class CachedFallbackEvaluationRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackEvaluationRuleStore
    entries: dict[str, FallbackEvaluationRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackEvaluationRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackEvaluationRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackEvaluationRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackEvaluationRule]:
        return self.inner.list()


def new_cached_fallback_evaluation_rule_store(
    inner: MemoryFallbackEvaluationRuleStore,
    ttl: int,
    clock: Clock,
) -> FallbackEvaluationRuleStore:
    return CachedFallbackEvaluationRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackEvaluationRuleQuery:
    """Selects fallback evaluation rules. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackEvaluationRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackEvaluationRule]) -> list[FallbackEvaluationRule]:
        matched: list[FallbackEvaluationRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_evaluation_rules(
    store: FallbackEvaluationRuleStore,
    query: FallbackEvaluationRuleQuery,
) -> list[FallbackEvaluationRule]:
    return query.apply(store.list())


class FallbackEvaluationRuleAdjuster(Protocol):
    """One step of the fallback evaluation rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackEvaluationRule, value: float) -> float: ...


@dataclass
class TieredFallbackEvaluationRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackEvaluationRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackEvaluationRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackEvaluationRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleFallbackEvaluationRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackEvaluationRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackEvaluationRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackEvaluationRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackEvaluationRuleEngine:
    """Runs the fallback evaluation rule steps in order and keeps a trace of each."""

    steps: list[FallbackEvaluationRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackEvaluationRule) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[FallbackEvaluationRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_evaluation_rule_engine(flags: Registry) -> FallbackEvaluationRuleEngine:
    return FallbackEvaluationRuleEngine(
        steps=[TieredFallbackEvaluationRuleAdjuster(bounds=[6928.0, 8431.0], rates=[1.01, 0.89]), FlaggedFallbackEvaluationRuleAdjuster(flags=flags, flag="fallback-evaluation-rule-adaptive", percent=-4.4), TitleFallbackEvaluationRuleAdjuster(factors={"north": 0.72, "central": 1.23}), MinimumFallbackEvaluationRuleAdjuster(minimum=22.6)],
        trace=[],
        floor=1.2,
        ceiling=55860.8,
    )


@dataclass
class FallbackEvaluationRuleView:
    """How screens and exports show a fallback evaluation rule."""

    code_text: str
    title: str
    limit_text: str
    floor_value: str
    external_ref: str
    window_days: str
    quantity: str
    checksum: str
    minimum: str
    watermark: str
    phone_text: str
    status_label: str


def to_fallback_evaluation_rule_view(item: FallbackEvaluationRule) -> FallbackEvaluationRuleView:
    return FallbackEvaluationRuleView(
        code_text=item.code,
        title=item.title,
        limit_text=str(item.limit),
        floor_value=format(item.floor_value, ".2f"),
        external_ref=item.external_ref,
        window_days=str(item.window_days),
        quantity=str(item.quantity),
        checksum=item.checksum,
        minimum=format(item.minimum, ".2f"),
        watermark=str(item.watermark),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_evaluation_rule_views(items: list[FallbackEvaluationRule]) -> list[FallbackEvaluationRuleView]:
    views: list[FallbackEvaluationRuleView] = []
    for item in items:
        views.append(to_fallback_evaluation_rule_view(item))
    return views


def sum_fallback_evaluation_rule_view(view: FallbackEvaluationRuleView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_floor_value = float(view.floor_value)
    parsed_window_days = int(view.window_days)
    return float(parsed_limit) + parsed_floor_value + float(parsed_window_days)


@dataclass
class FallbackEvaluationRuleReport:
    """Totals of fallback evaluation rules by title."""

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


def build_fallback_evaluation_rule_report(
    title: str,
    items: list[FallbackEvaluationRule],
    clock: Clock,
) -> FallbackEvaluationRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackEvaluationRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_evaluation_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_fallback_evaluation_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_evaluation_rule_code(code: str) -> str:
    """Puts a fallback evaluation rule code in its canonical FER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FER-"):
        return clean
    return f"FER-{clean.replace(' ', '-')}"
