"""Pending check run rules: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.mapping.capped_check_run_draft import normalize_capped_check_run_draft_code
from acme_data.domains.quality.check_run.mapping.legacy_check_run_mapping import LegacyCheckRunMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingCheckRunRuleStatus(StrEnum):
    """Where a pending check run rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingCheckRunRule:
    """The record of a pending check run rule and its current status."""

    code: str
    label: str
    budget: float
    description: str
    row_count: int
    ceiling: float
    segment: str
    grace_days: int
    drift: float
    status: PendingCheckRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunRuleStatus) -> bool:
        match self.status:
            case PendingCheckRunRuleStatus.DRAFT:
                match next_:
                    case PendingCheckRunRuleStatus.ACTIVE:
                        return True
                return False
            case PendingCheckRunRuleStatus.PENDING:
                return next_ == PendingCheckRunRuleStatus.SUSPENDED or next_ == PendingCheckRunRuleStatus.CLOSED
            case PendingCheckRunRuleStatus.ACTIVE:
                match next_:
                    case PendingCheckRunRuleStatus.SUSPENDED | PendingCheckRunRuleStatus.CLOSED:
                        return True
                return False
            case PendingCheckRunRuleStatus.SUSPENDED:
                match next_:
                    case PendingCheckRunRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCheckRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.row_count) - float(self.grace_days), 2)

    def copy(self) -> PendingCheckRunRule:
        return PendingCheckRunRule(
            code=self.code,
            label=self.label,
            budget=self.budget,
            description=self.description,
            row_count=self.row_count,
            ceiling=self.ceiling,
            segment=self.segment,
            grace_days=self.grace_days,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_check_run_rule(code: str, label: str) -> PendingCheckRunRule:
    """Starts a pending check run rule in status draft."""
    return PendingCheckRunRule(
        code=code,
        label=label,
        budget=0.0,
        description="",
        row_count=0,
        ceiling=0.0,
        segment="",
        grace_days=0,
        drift=0.0,
        status=PendingCheckRunRuleStatus.DRAFT,
    )


class PendingCheckRunRuleRule(Protocol):
    """A rule a pending check run rule must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunRule) -> list[str]: ...


@dataclass
class PendingCheckRunRuleAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: PendingCheckRunRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is expired"]
        return []


@dataclass
class PendingCheckRunRuleCodeLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunRuleDescriptionLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunRule) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunRuleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunRule) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCheckRunRuleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PendingCheckRunRule) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCheckRunRuleValidator:
    """Runs every rule of a pending check run rule."""

    rules: list[PendingCheckRunRuleRule]

    def validate(self, item: PendingCheckRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCheckRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_rule_validator() -> PendingCheckRunRuleValidator:
    return PendingCheckRunRuleValidator(
        rules=[PendingCheckRunRuleAllowedDescriptionRule(allowed=[]), PendingCheckRunRuleCodeLengthRule(max_length=80), PendingCheckRunRuleDescriptionLengthRule(max_length=3600), PendingCheckRunRuleGraceDaysRangeRule(min=32, max=80), PendingCheckRunRuleBudgetRangeRule(min=0.8, max=1960.8)],
    )


class PendingCheckRunRuleStore(Protocol):
    """Keeps pending check run rules by code."""

    def find(self, code: str) -> PendingCheckRunRule | None: ...

    def save(self, item: PendingCheckRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCheckRunRule]: ...


@dataclass
class MemoryPendingCheckRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCheckRunRule]
    order: list[str]

    def find(self, code: str) -> PendingCheckRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCheckRunRule) -> None:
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

    def list(self) -> list[PendingCheckRunRule]:
        out: list[PendingCheckRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_check_run_rule_store() -> PendingCheckRunRuleStore:
    return MemoryPendingCheckRunRuleStore(items={}, order=[])


@dataclass
class CachedPendingCheckRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCheckRunRuleStore
    entries: dict[str, PendingCheckRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCheckRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCheckRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCheckRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCheckRunRule]:
        return self.inner.list()


def new_cached_pending_check_run_rule_store(
    inner: MemoryPendingCheckRunRuleStore,
    ttl: int,
    clock: Clock,
) -> PendingCheckRunRuleStore:
    return CachedPendingCheckRunRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCheckRunRuleQuery:
    """Selects pending check run rules. Empty fields match all."""

    segment: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCheckRunRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCheckRunRule]) -> list[PendingCheckRunRule]:
        matched: list[PendingCheckRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_check_run_rules(
    store: PendingCheckRunRuleStore,
    query: PendingCheckRunRuleQuery,
) -> list[PendingCheckRunRule]:
    return query.apply(store.list())


class PendingCheckRunRuleFactor(Protocol):
    """One step of the pending check run rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCheckRunRule, value: float) -> float: ...


@dataclass
class FlaggedPendingCheckRunRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCheckRunRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingCheckRunRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCheckRunRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingCheckRunRuleGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PendingCheckRunRule, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PendingCheckRunRuleEngine:
    """Runs the pending check run rule steps in order and keeps a trace of each."""

    steps: list[PendingCheckRunRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingCheckRunRule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCheckRunRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_check_run_rule_engine(flags: Registry) -> PendingCheckRunRuleEngine:
    return PendingCheckRunRuleEngine(
        steps=[FlaggedPendingCheckRunRuleAdjuster(flags=flags, flag="pending-check-run-rule-capped", percent=-0.6), TieredPendingCheckRunRuleAdjuster(bounds=[655.0, 4426.0, 7492.0, 8533.0], rates=[1.15, 1.15, 1.04, 0.91]), PendingCheckRunRuleGraceDaysOffsetAdjuster(weight=1.46)],
        trace=[],
        floor=4.1,
        ceiling=75937.9,
    )


@dataclass
class PendingCheckRunRuleView:
    """How screens and exports show a pending check run rule."""

    code: str
    label: str
    budget: str
    description: str
    row_count_text: str
    ceiling: str
    segment: str
    grace_days: str
    drift_text: str
    status_label: str


def to_pending_check_run_rule_view(item: PendingCheckRunRule) -> PendingCheckRunRuleView:
    return PendingCheckRunRuleView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        budget=format(item.budget, ".2f"),
        description=truncate(item.description, 64),
        row_count_text=str(item.row_count),
        ceiling=format(item.ceiling, ".2f"),
        segment=item.segment,
        grace_days=str(item.grace_days),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_check_run_rule_views(items: list[PendingCheckRunRule]) -> list[PendingCheckRunRuleView]:
    views: list[PendingCheckRunRuleView] = []
    for item in items:
        views.append(to_pending_check_run_rule_view(item))
    return views


def sum_pending_check_run_rule_view(view: PendingCheckRunRuleView) -> float:
    parsed_budget = float(view.budget)
    parsed_row_count = int(view.row_count_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_budget + float(parsed_row_count) + parsed_ceiling


@dataclass
class PendingCheckRunRuleService:
    """Moves pending check run rules through their life cycle and keeps a journal of what it did."""

    store: PendingCheckRunRuleStore
    validator: PendingCheckRunRuleValidator
    clock: Clock
    journal: list[str]
    engine: PendingCheckRunRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCheckRunRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCheckRunRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run rule {code} not found")
        result = self.engine.run(item)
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


def new_pending_check_run_rule_service(
    store: PendingCheckRunRuleStore,
    clock: Clock,
    flags: Registry,
) -> PendingCheckRunRuleService:
    return PendingCheckRunRuleService(
        store=store,
        validator=default_pending_check_run_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_check_run_rule_engine(flags),
    )


def normalize_pending_check_run_rule_code(code: str) -> str:
    """Puts a pending check run rule code in its canonical PCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCRR-"):
        return clean
    return f"PCRR-{clean.replace(' ', '-')}"


def pending_check_run_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_pending_check_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-check-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_check_run_mappings_for_rule(items: list[LegacyCheckRunMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_check_run_rules_from_mapping(items: list[LegacyCheckRunMapping]) -> list[PendingCheckRunRule]:
    out: list[PendingCheckRunRule] = []
    for item in items:
        derived = new_pending_check_run_rule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_pending_check_run_rule(item: PendingCheckRunRule) -> str:
    return normalize_capped_check_run_draft_code(item.code)
