"""Rule set tiers: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.checkpoint.check_run_audit import CheckRunAudit
from acme_data.domains.quality.check_run.checkpoint.check_run_checkpoint import check_run_checkpoint_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetTierStatus(StrEnum):
    """Where a rule set tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetTier:
    """The record of a rule set tier and its current status."""

    code: str
    label: str
    schema_version: int
    amount: float
    window_days: int
    updated_at: int
    maximum: float
    reviewer: str
    timezone: str
    pinned: bool
    currency: str
    status: RuleSetTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetTierStatus) -> bool:
        match self.status:
            case RuleSetTierStatus.OPEN:
                match next_:
                    case RuleSetTierStatus.ARCHIVED:
                        return True
                return False
            case RuleSetTierStatus.IN_REVIEW:
                return next_ == RuleSetTierStatus.REOPENED or next_ == RuleSetTierStatus.ARCHIVED
            case RuleSetTierStatus.RESOLVED:
                match next_:
                    case RuleSetTierStatus.REOPENED:
                        return True
                return False
            case RuleSetTierStatus.REOPENED:
                return next_ == RuleSetTierStatus.ARCHIVED
        return False

    def move_to(self, next_: RuleSetTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(float(self.window_days) * float(self.schema_version), 2)

    def copy(self) -> RuleSetTier:
        return RuleSetTier(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            amount=self.amount,
            window_days=self.window_days,
            updated_at=self.updated_at,
            maximum=self.maximum,
            reviewer=self.reviewer,
            timezone=self.timezone,
            pinned=self.pinned,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_tier(code: str, label: str) -> RuleSetTier:
    """Starts a rule set tier in status open."""
    return RuleSetTier(
        code=code,
        label=label,
        schema_version=0,
        amount=0.0,
        window_days=0,
        updated_at=0,
        maximum=0.0,
        reviewer="",
        timezone="",
        pinned=False,
        currency="",
        status=RuleSetTierStatus.OPEN,
    )


class RuleSetTierRule(Protocol):
    """A rule a rule set tier must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetTier) -> list[str]: ...


@dataclass
class RuleSetTierRequiredTimezoneRule:
    message: str

    def check(self, item: RuleSetTier) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetTierCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetTierRequiredLabelRule:
    message: str

    def check(self, item: RuleSetTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetTierValidator:
    """Runs every rule of a rule set tier."""

    rules: list[RuleSetTierRule]

    def validate(self, item: RuleSetTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_tier_validator() -> RuleSetTierValidator:
    return RuleSetTierValidator(
        rules=[RuleSetTierRequiredTimezoneRule(message="rule set tier needs a value"), RuleSetTierCodePrefixRule(prefix="X"), RuleSetTierRequiredLabelRule(message="rule set tier needs an entry")],
    )


class RuleSetTierStore(Protocol):
    """Keeps rule set tiers by code."""

    def find(self, code: str) -> RuleSetTier | None: ...

    def save(self, item: RuleSetTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetTier]: ...


@dataclass
class MemoryRuleSetTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetTier]
    order: list[str]

    def find(self, code: str) -> RuleSetTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetTier) -> None:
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

    def list(self) -> list[RuleSetTier]:
        out: list[RuleSetTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_tier_store() -> RuleSetTierStore:
    return MemoryRuleSetTierStore(items={}, order=[])


@dataclass
class CachedRuleSetTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetTierStore
    entries: dict[str, RuleSetTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetTier]:
        return self.inner.list()


def new_cached_rule_set_tier_store(inner: MemoryRuleSetTierStore, ttl: int, clock: Clock) -> RuleSetTierStore:
    return CachedRuleSetTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetTierQuery:
    """Selects rule set tiers. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetTier]) -> list[RuleSetTier]:
        matched: list[RuleSetTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_tiers(store: RuleSetTierStore, query: RuleSetTierQuery) -> list[RuleSetTier]:
    return query.apply(store.list())


class RuleSetTierFactor(Protocol):
    """One step of the rule set tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetTier, value: float) -> float: ...


@dataclass
class TieredRuleSetTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetTierSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: RuleSetTier, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class FlaggedRuleSetTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRuleSetTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetTierEngine:
    """Runs the rule set tier steps in order and keeps a trace of each."""

    steps: list[RuleSetTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetTier) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RuleSetTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_tier_engine(flags: Registry) -> RuleSetTierEngine:
    return RuleSetTierEngine(
        steps=[TieredRuleSetTierAdjuster(bounds=[2133.0, 4821.0, 9465.0], rates=[1.08, 0.81, 0.8]), RuleSetTierSchemaVersionOffsetAdjuster(weight=0.62), FlaggedRuleSetTierAdjuster(flags=flags, flag="rule-set-tier-manual", percent=2.6), RoundingRuleSetTierAdjuster(step=1.0)],
        trace=[],
        floor=2.8,
        ceiling=66746.8,
    )


@dataclass
class RuleSetTierReport:
    """Totals of rule set tiers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rule_set_tier_report(title: str, items: list[RuleSetTier], clock: Clock) -> RuleSetTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetTierService:
    """Moves rule set tiers through their life cycle and keeps a journal of what it did."""

    store: RuleSetTierStore
    validator: RuleSetTierValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetTierStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetTierStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set tier {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rule_set_tier_service(store: RuleSetTierStore, clock: Clock, flags: Registry) -> RuleSetTierService:
    return RuleSetTierService(
        store=store,
        validator=default_rule_set_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_tier_engine(flags),
    )


def rule_set_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rule_set_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_rule_set_tier_code(code: str) -> str:
    """Puts a rule set tier code in its canonical RST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RST-"):
        return clean
    return f"RST-{clean.replace(' ', '-')}"


def summarize_check_run_audits_for_tier(items: list[CheckRunAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_rule_set_tiers_from_audit(items: list[CheckRunAudit]) -> list[RuleSetTier]:
    out: list[RuleSetTier] = []
    for item in items:
        derived = new_rule_set_tier(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_rule_set_tier(item: RuleSetTier) -> str:
    return check_run_checkpoint_bucket(item.projected_volume())
