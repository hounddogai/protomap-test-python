"""Shadow rules: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.cycle.rollback_profile import RollbackProfile
from acme_data.domains.mlops.rollback.cycle.rolling_rollback_cycle import normalize_rolling_rollback_cycle_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowRuleStatus(StrEnum):
    """Where a shadow rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ShadowRule:
    """A shadow rule. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    null_ratio: float
    unit: str
    bytes_scanned: int
    floor_value: float
    status: ShadowRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ShadowRuleStatus) -> bool:
        match self.status:
            case ShadowRuleStatus.OPEN:
                match next_:
                    case ShadowRuleStatus.REOPENED | ShadowRuleStatus.ARCHIVED:
                        return True
                return False
            case ShadowRuleStatus.IN_REVIEW:
                match next_:
                    case ShadowRuleStatus.REOPENED | ShadowRuleStatus.ARCHIVED:
                        return True
                return False
            case ShadowRuleStatus.RESOLVED:
                return next_ == ShadowRuleStatus.REOPENED or next_ == ShadowRuleStatus.ARCHIVED
            case ShadowRuleStatus.REOPENED:
                return next_ == ShadowRuleStatus.ARCHIVED
        return False

    def move_to(self, next_: ShadowRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.bytes_scanned) - self.null_ratio, 2)

    def copy(self) -> ShadowRule:
        return ShadowRule(
            code=self.code,
            label=self.label,
            summary=self.summary,
            null_ratio=self.null_ratio,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_shadow_rule(code: str, label: str) -> ShadowRule:
    """Starts a shadow rule in status open."""
    return ShadowRule(
        code=code,
        label=label,
        summary="",
        null_ratio=0.0,
        unit="",
        bytes_scanned=0,
        floor_value=0.0,
        status=ShadowRuleStatus.OPEN,
    )


class ShadowRuleRule(Protocol):
    """A rule a shadow rule must pass. Check returns its problems, or none."""

    def check(self, item: ShadowRule) -> list[str]: ...


@dataclass
class ShadowRuleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ShadowRule) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ShadowRuleLabelLengthRule:
    max_length: int

    def check(self, item: ShadowRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowRuleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ShadowRule) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowRuleRequiredSummaryRule:
    message: str

    def check(self, item: ShadowRule) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowRuleRequiredUnitRule:
    message: str

    def check(self, item: ShadowRule) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowRuleCodePrefixRule:
    prefix: str

    def check(self, item: ShadowRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowRuleValidator:
    """Runs every rule of a shadow rule."""

    rules: list[ShadowRuleRule]

    def validate(self, item: ShadowRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_rule_validator() -> ShadowRuleValidator:
    return ShadowRuleValidator(
        rules=[ShadowRuleNullRatioRangeRule(min=9.4, max=3219.3), ShadowRuleLabelLengthRule(max_length=255), ShadowRuleBytesScannedRangeRule(min=86400, max=86400), ShadowRuleRequiredSummaryRule(message="shadow rule needs a value"), ShadowRuleRequiredUnitRule(message="shadow rule needs this field"), ShadowRuleCodePrefixRule(prefix="Q")],
    )


class ShadowRuleStore(Protocol):
    """Keeps shadow rules by code."""

    def find(self, code: str) -> ShadowRule | None: ...

    def save(self, item: ShadowRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowRule]: ...


@dataclass
class MemoryShadowRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowRule]
    order: list[str]

    def find(self, code: str) -> ShadowRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowRule) -> None:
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

    def list(self) -> list[ShadowRule]:
        out: list[ShadowRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_rule_store() -> ShadowRuleStore:
    return MemoryShadowRuleStore(items={}, order=[])


@dataclass
class CachedShadowRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowRuleStore
    entries: dict[str, ShadowRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowRule]:
        return self.inner.list()


def new_cached_shadow_rule_store(inner: MemoryShadowRuleStore, ttl: int, clock: Clock) -> ShadowRuleStore:
    return CachedShadowRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowRuleQuery:
    """Selects shadow rules. Empty fields match all."""

    unit: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowRule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowRule]) -> list[ShadowRule]:
        matched: list[ShadowRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_rules(store: ShadowRuleStore, query: ShadowRuleQuery) -> list[ShadowRule]:
    return query.apply(store.list())


class ShadowRuleFactor(Protocol):
    """One step of the shadow rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowRule, value: float) -> float: ...


@dataclass
class TieredShadowRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedShadowRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapShadowRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitShadowRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ShadowRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentShadowRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowRuleEngine:
    """Runs the shadow rule steps in order and keeps a trace of each."""

    steps: list[ShadowRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ShadowRule) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ShadowRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_shadow_rule_engine(flags: Registry) -> ShadowRuleEngine:
    return ShadowRuleEngine(
        steps=[TieredShadowRuleAdjuster(bounds=[1158.0, 1903.0, 6750.0], rates=[1.04, 1.01, 1.14]), FlaggedShadowRuleAdjuster(flags=flags, flag="shadow-rule-manual", percent=5.4), CapShadowRuleAdjuster(cap=33124.0), UnitShadowRuleAdjuster(factors={"east": 1.05, "south": 0.79}), PercentShadowRuleAdjuster(percent=-6.2)],
        trace=[],
        floor=3.4,
        ceiling=80465.0,
    )


@dataclass
class ShadowRuleReport:
    """Totals of shadow rules by unit."""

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


def build_shadow_rule_report(title: str, items: list[ShadowRule], clock: Clock) -> ShadowRuleReport:
    groups: dict[str, list[ShadowRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ShadowRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowRuleManager:
    """Moves shadow rules through their life cycle and keeps a journal of what it did."""

    store: ShadowRuleStore
    validator: ShadowRuleValidator
    clock: Clock
    journal: list[str]
    engine: ShadowRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow rule {code} not found")
        result = self.engine.price(item)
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


def new_shadow_rule_manager(store: ShadowRuleStore, clock: Clock, flags: Registry) -> ShadowRuleManager:
    return ShadowRuleManager(
        store=store,
        validator=default_shadow_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_rule_engine(flags),
    )


def shadow_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97992.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97992.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_shadow_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def shadow_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rollback_profiles_for_rule(items: list[RollbackProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_shadow_rules_from_profile(items: list[RollbackProfile]) -> list[ShadowRule]:
    out: list[ShadowRule] = []
    for item in items:
        derived = new_shadow_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_shadow_rule(item: ShadowRule) -> str:
    return normalize_rolling_rollback_cycle_code(item.code)
