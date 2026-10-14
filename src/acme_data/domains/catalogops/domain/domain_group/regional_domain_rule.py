"""Regional domain rules: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.milestone.fallback_domain_rule import FallbackDomainRule
from acme_data.domains.catalogops.domain.milestone.tiered_domain_milestone import tiered_domain_milestone_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalDomainRuleStatus(StrEnum):
    """Where a regional domain rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalDomainRule:
    """A regional domain rule. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    ends_at: int
    bytes_scanned: int
    floor_value: float
    created_at: int
    status: RegionalDomainRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDomainRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalDomainRuleStatus) -> bool:
        match self.status:
            case RegionalDomainRuleStatus.PLANNED:
                return next_ == RegionalDomainRuleStatus.SCHEDULED
            case RegionalDomainRuleStatus.SCHEDULED:
                return next_ == RegionalDomainRuleStatus.IN_PROGRESS or next_ == RegionalDomainRuleStatus.COMPLETED
            case RegionalDomainRuleStatus.IN_PROGRESS:
                return next_ == RegionalDomainRuleStatus.COMPLETED or next_ == RegionalDomainRuleStatus.CANCELLED
            case RegionalDomainRuleStatus.COMPLETED:
                match next_:
                    case RegionalDomainRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDomainRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional domain rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.ends_at) + self.floor_value, 2)

    def copy(self) -> RegionalDomainRule:
        return RegionalDomainRule(
            code=self.code,
            name=self.name,
            locale=self.locale,
            ends_at=self.ends_at,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_domain_rule(code: str, name: str) -> RegionalDomainRule:
    """Starts a regional domain rule in status planned."""
    return RegionalDomainRule(
        code=code,
        name=name,
        locale="",
        ends_at=0,
        bytes_scanned=0,
        floor_value=0.0,
        created_at=0,
        status=RegionalDomainRuleStatus.PLANNED,
    )


class RegionalDomainRuleRule(Protocol):
    """A rule a regional domain rule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDomainRule) -> list[str]: ...


@dataclass
class RegionalDomainRuleRequiredNameRule:
    message: str

    def check(self, item: RegionalDomainRule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDomainRuleRequiredCodeRule:
    message: str

    def check(self, item: RegionalDomainRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDomainRuleAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: RegionalDomainRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is above maximum"]
        return []


@dataclass
class RegionalDomainRuleLocaleLengthRule:
    max_length: int

    def check(self, item: RegionalDomainRule) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainRuleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDomainRule) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RegionalDomainRuleValidator:
    """Runs every rule of a regional domain rule."""

    rules: list[RegionalDomainRuleRule]

    def validate(self, item: RegionalDomainRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalDomainRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDomainRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_domain_rule_validator() -> RegionalDomainRuleValidator:
    return RegionalDomainRuleValidator(
        rules=[RegionalDomainRuleRequiredNameRule(message="regional domain rule needs a value"), RegionalDomainRuleRequiredCodeRule(message="regional domain rule needs this field"), RegionalDomainRuleAllowedLocaleRule(allowed=[]), RegionalDomainRuleLocaleLengthRule(max_length=3600), RegionalDomainRuleFloorValueRangeRule(min=1.3, max=3386.9)],
    )


class RegionalDomainRuleStore(Protocol):
    """Keeps regional domain rules by code."""

    def find(self, code: str) -> RegionalDomainRule | None: ...

    def save(self, item: RegionalDomainRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDomainRule]: ...


@dataclass
class MemoryRegionalDomainRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDomainRule]
    order: list[str]

    def find(self, code: str) -> RegionalDomainRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDomainRule) -> None:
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

    def list(self) -> list[RegionalDomainRule]:
        out: list[RegionalDomainRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_domain_rule_store() -> RegionalDomainRuleStore:
    return MemoryRegionalDomainRuleStore(items={}, order=[])


@dataclass
class CachedRegionalDomainRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDomainRuleStore
    entries: dict[str, RegionalDomainRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDomainRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDomainRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDomainRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDomainRule]:
        return self.inner.list()


def new_cached_regional_domain_rule_store(
    inner: MemoryRegionalDomainRuleStore,
    ttl: int,
    clock: Clock,
) -> RegionalDomainRuleStore:
    return CachedRegionalDomainRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDomainRuleQuery:
    """Selects regional domain rules. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDomainRule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDomainRule]) -> list[RegionalDomainRule]:
        matched: list[RegionalDomainRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_domain_rules(
    store: RegionalDomainRuleStore,
    query: RegionalDomainRuleQuery,
) -> list[RegionalDomainRule]:
    return query.apply(store.list())


class RegionalDomainRuleFactor(Protocol):
    """One step of the regional domain rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDomainRule, value: float) -> float: ...


@dataclass
class LocaleRegionalDomainRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalDomainRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalDomainRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalDomainRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalDomainRuleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RegionalDomainRule, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapRegionalDomainRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalDomainRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalDomainRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalDomainRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalDomainRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalDomainRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalDomainRuleEngine:
    """Runs the regional domain rule steps in order and keeps a trace of each."""

    steps: list[RegionalDomainRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalDomainRule) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalDomainRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_domain_rule_engine(flags: Registry) -> RegionalDomainRuleEngine:
    return RegionalDomainRuleEngine(
        steps=[LocaleRegionalDomainRuleAdjuster(factors={"online": 0.72, "south": 1.33}), FlaggedRegionalDomainRuleAdjuster(flags=flags, flag="regional-domain-rule-fallback", percent=-6.7), RegionalDomainRuleEndsAtOffsetAdjuster(weight=1.21), CapRegionalDomainRuleAdjuster(cap=27687.0), TieredRegionalDomainRuleAdjuster(bounds=[4290.0, 5250.0, 6492.0], rates=[1.19, 1.1, 1.03]), RoundingRegionalDomainRuleAdjuster(step=0.25)],
        trace=[],
        floor=4.0,
        ceiling=65430.3,
    )


@dataclass
class RegionalDomainRuleView:
    """How screens and exports show a regional domain rule."""

    code: str
    name: str
    locale: str
    ends_at_text: str
    bytes_scanned: str
    floor_value_text: str
    created_at_text: str
    status_label: str


def to_regional_domain_rule_view(item: RegionalDomainRule) -> RegionalDomainRuleView:
    return RegionalDomainRuleView(
        code=item.code,
        name=item.name,
        locale=truncate(item.locale, 40),
        ends_at_text=str(item.ends_at),
        bytes_scanned=str(item.bytes_scanned),
        floor_value_text=format(item.floor_value, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_domain_rule_views(items: list[RegionalDomainRule]) -> list[RegionalDomainRuleView]:
    views: list[RegionalDomainRuleView] = []
    for item in items:
        views.append(to_regional_domain_rule_view(item))
    return views


def sum_regional_domain_rule_view(view: RegionalDomainRuleView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_ends_at) + float(parsed_bytes_scanned) + parsed_floor_value


@dataclass
class RegionalDomainRuleReport:
    """Totals of regional domain rules by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_domain_rule_report(
    title: str,
    items: list[RegionalDomainRule],
    clock: Clock,
) -> RegionalDomainRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalDomainRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalDomainRuleManager:
    """Moves regional domain rules through their life cycle and keeps a journal of what it did."""

    store: RegionalDomainRuleStore
    validator: RegionalDomainRuleValidator
    clock: Clock
    journal: list[str]
    engine: RegionalDomainRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDomainRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDomainRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional domain rule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_domain_rule_manager(
    store: RegionalDomainRuleStore,
    clock: Clock,
    flags: Registry,
) -> RegionalDomainRuleManager:
    return RegionalDomainRuleManager(
        store=store,
        validator=default_regional_domain_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_domain_rule_engine(flags),
    )


def regional_domain_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_domain_rule(score: float) -> str:
    """Names the band a regional domain rule score falls in."""
    if score < 12.7:
        return "critical"
    if score < 36.3:
        return "watch"
    return "high"


def regional_domain_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32885.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32885.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_domain_rules_for_rule(items: list[FallbackDomainRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_regional_domain_rules_from_rule(items: list[FallbackDomainRule]) -> list[RegionalDomainRule]:
    out: list[RegionalDomainRule] = []
    for item in items:
        derived = new_regional_domain_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_regional_domain_rule(item: RegionalDomainRule) -> str:
    return tiered_domain_milestone_bucket(item.projected_value())
