"""Capped analysis rules: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedAnalysisRuleStatus(StrEnum):
    """Where a capped analysis rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedAnalysisRule:
    """The record of a capped analysis rule and its current status."""

    code: str
    title: str
    description: str
    bytes_scanned: int
    timezone: str
    batch_size: int
    maximum: float
    notes: str
    revision: int
    amount: float
    unit: str
    status: CappedAnalysisRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAnalysisRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedAnalysisRuleStatus) -> bool:
        match self.status:
            case CappedAnalysisRuleStatus.DRAFT:
                match next_:
                    case CappedAnalysisRuleStatus.SUSPENDED | CappedAnalysisRuleStatus.CLOSED:
                        return True
                return False
            case CappedAnalysisRuleStatus.PENDING:
                return next_ == CappedAnalysisRuleStatus.CLOSED
            case CappedAnalysisRuleStatus.ACTIVE:
                return next_ == CappedAnalysisRuleStatus.SUSPENDED or next_ == CappedAnalysisRuleStatus.CLOSED
            case CappedAnalysisRuleStatus.SUSPENDED:
                return next_ == CappedAnalysisRuleStatus.CLOSED
        return False

    def move_to(self, next_: CappedAnalysisRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped analysis rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.batch_size) * self.amount, 2)

    def copy(self) -> CappedAnalysisRule:
        return CappedAnalysisRule(
            code=self.code,
            title=self.title,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            timezone=self.timezone,
            batch_size=self.batch_size,
            maximum=self.maximum,
            notes=self.notes,
            revision=self.revision,
            amount=self.amount,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_analysis_rule(code: str, title: str) -> CappedAnalysisRule:
    """Starts a capped analysis rule in status draft."""
    return CappedAnalysisRule(
        code=code,
        title=title,
        description="",
        bytes_scanned=0,
        timezone="",
        batch_size=0,
        maximum=0.0,
        notes="",
        revision=0,
        amount=0.0,
        unit="",
        status=CappedAnalysisRuleStatus.DRAFT,
    )


class CappedAnalysisRuleRule(Protocol):
    """A rule a capped analysis rule must pass. Check returns its problems, or none."""

    def check(self, item: CappedAnalysisRule) -> list[str]: ...


@dataclass
class CappedAnalysisRuleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedAnalysisRule) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAnalysisRuleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedAnalysisRule) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class CappedAnalysisRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedAnalysisRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class CappedAnalysisRuleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedAnalysisRule) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CappedAnalysisRuleRequiredTimezoneRule:
    message: str

    def check(self, item: CappedAnalysisRule) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAnalysisRuleRequiredTitleRule:
    message: str

    def check(self, item: CappedAnalysisRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAnalysisRuleValidator:
    """Runs every rule of a capped analysis rule."""

    rules: list[CappedAnalysisRuleRule]

    def validate(self, item: CappedAnalysisRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAnalysisRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAnalysisRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_analysis_rule_validator() -> CappedAnalysisRuleValidator:
    return CappedAnalysisRuleValidator(
        rules=[CappedAnalysisRuleBytesScannedRangeRule(min=64, max=86400), CappedAnalysisRuleMaximumRangeRule(min=7.9, max=1297.4), CappedAnalysisRuleAllowedCodeRule(allowed=["primary", "default", "rolling"]), CappedAnalysisRuleBatchSizeRangeRule(min=3600, max=86400), CappedAnalysisRuleRequiredTimezoneRule(message="capped analysis rule needs this field"), CappedAnalysisRuleRequiredTitleRule(message="capped analysis rule needs a value")],
    )


class CappedAnalysisRuleStore(Protocol):
    """Keeps capped analysis rules by code."""

    def find(self, code: str) -> CappedAnalysisRule | None: ...

    def save(self, item: CappedAnalysisRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAnalysisRule]: ...


@dataclass
class MemoryCappedAnalysisRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAnalysisRule]
    order: list[str]

    def find(self, code: str) -> CappedAnalysisRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAnalysisRule) -> None:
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

    def list(self) -> list[CappedAnalysisRule]:
        out: list[CappedAnalysisRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_analysis_rule_store() -> CappedAnalysisRuleStore:
    return MemoryCappedAnalysisRuleStore(items={}, order=[])


@dataclass
class CachedCappedAnalysisRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAnalysisRuleStore
    entries: dict[str, CappedAnalysisRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAnalysisRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAnalysisRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAnalysisRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAnalysisRule]:
        return self.inner.list()


def new_cached_capped_analysis_rule_store(
    inner: MemoryCappedAnalysisRuleStore,
    ttl: int,
    clock: Clock,
) -> CappedAnalysisRuleStore:
    return CachedCappedAnalysisRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAnalysisRuleQuery:
    """Selects capped analysis rules. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAnalysisRule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAnalysisRule]) -> list[CappedAnalysisRule]:
        matched: list[CappedAnalysisRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_analysis_rules(
    store: CappedAnalysisRuleStore,
    query: CappedAnalysisRuleQuery,
) -> list[CappedAnalysisRule]:
    return query.apply(store.list())


class CappedAnalysisRuleFactor(Protocol):
    """One step of the capped analysis rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAnalysisRule, value: float) -> float: ...


@dataclass
class RoundingCappedAnalysisRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedAnalysisRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitCappedAnalysisRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedAnalysisRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedAnalysisRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAnalysisRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedAnalysisRuleEngine:
    """Runs the capped analysis rule steps in order and keeps a trace of each."""

    steps: list[CappedAnalysisRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedAnalysisRule) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAnalysisRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_analysis_rule_engine() -> CappedAnalysisRuleEngine:
    return CappedAnalysisRuleEngine(
        steps=[RoundingCappedAnalysisRuleAdjuster(step=0.1), UnitCappedAnalysisRuleAdjuster(factors={"west": 1.24, "online": 0.88}), TieredCappedAnalysisRuleAdjuster(bounds=[732.0, 6319.0], rates=[0.9, 1.16])],
        trace=[],
        floor=0.0,
        ceiling=77350.2,
    )


@dataclass
class CappedAnalysisRuleView:
    """How screens and exports show a capped analysis rule."""

    code: str
    title: str
    description_text: str
    bytes_scanned_text: str
    timezone: str
    batch_size: str
    maximum: str
    notes_text: str
    revision: str
    amount: str
    unit: str
    status_label: str


def to_capped_analysis_rule_view(item: CappedAnalysisRule) -> CappedAnalysisRuleView:
    return CappedAnalysisRuleView(
        code=truncate(item.code, 80),
        title=item.title,
        description_text=item.description,
        bytes_scanned_text=str(item.bytes_scanned),
        timezone=item.timezone,
        batch_size=str(item.batch_size),
        maximum=format(item.maximum, ".2f"),
        notes_text=truncate(item.notes, 120),
        revision=str(item.revision),
        amount=format(item.amount, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_capped_analysis_rule_views(items: list[CappedAnalysisRule]) -> list[CappedAnalysisRuleView]:
    views: list[CappedAnalysisRuleView] = []
    for item in items:
        views.append(to_capped_analysis_rule_view(item))
    return views


def sum_capped_analysis_rule_view(view: CappedAnalysisRuleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_batch_size = int(view.batch_size)
    parsed_maximum = float(view.maximum)
    return float(parsed_bytes_scanned) + float(parsed_batch_size) + parsed_maximum


@dataclass
class CappedAnalysisRuleReport:
    """Totals of capped analysis rules by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_capped_analysis_rule_report(
    title: str,
    items: list[CappedAnalysisRule],
    clock: Clock,
) -> CappedAnalysisRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedAnalysisRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_analysis_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_analysis_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_capped_analysis_rule(score: float) -> str:
    """Names the band a capped analysis rule score falls in."""
    if score < 27.1:
        return "critical"
    if score < 85.5:
        return "high"
    return "ok"


def merge_capped_analysis_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
