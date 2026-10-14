"""Pending variant rules: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.checkpoint.guardrail_schedule import guardrail_schedule_weight
from acme_data.domains.experimentation.guardrail.checkpoint.pending_guardrail_quota import PendingGuardrailQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PendingVariantRuleStatus(StrEnum):
    """Where a pending variant rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingVariantRule:
    """A pending variant rule. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    discount: float
    locale: str
    phone: str
    notes: str
    retries: int
    status: PendingVariantRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingVariantRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingVariantRuleStatus) -> bool:
        match self.status:
            case PendingVariantRuleStatus.NEW:
                match next_:
                    case PendingVariantRuleStatus.FAILED:
                        return True
                return False
            case PendingVariantRuleStatus.QUEUED:
                match next_:
                    case PendingVariantRuleStatus.DONE:
                        return True
                return False
            case PendingVariantRuleStatus.RUNNING:
                match next_:
                    case PendingVariantRuleStatus.DONE | PendingVariantRuleStatus.FAILED:
                        return True
                return False
            case PendingVariantRuleStatus.DONE:
                return next_ == PendingVariantRuleStatus.FAILED
        return False

    def move_to(self, next_: PendingVariantRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending variant rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(self.discount + float(self.retries), 2)

    def copy(self) -> PendingVariantRule:
        return PendingVariantRule(
            code=self.code,
            label=self.label,
            partition=self.partition,
            discount=self.discount,
            locale=self.locale,
            phone=self.phone,
            notes=self.notes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_variant_rule(code: str, label: str) -> PendingVariantRule:
    """Starts a pending variant rule in status new."""
    return PendingVariantRule(
        code=code,
        label=label,
        partition="",
        discount=0.0,
        locale="",
        phone="",
        notes="",
        retries=0,
        status=PendingVariantRuleStatus.NEW,
    )


class PendingVariantRuleRule(Protocol):
    """A rule a pending variant rule must pass. Check returns its problems, or none."""

    def check(self, item: PendingVariantRule) -> list[str]: ...


@dataclass
class PendingVariantRuleRequiredLabelRule:
    message: str

    def check(self, item: PendingVariantRule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantRuleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingVariantRule) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingVariantRuleRequiredCodeRule:
    message: str

    def check(self, item: PendingVariantRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantRuleRequiredLocaleRule:
    message: str

    def check(self, item: PendingVariantRule) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingVariantRuleValidator:
    """Runs every rule of a pending variant rule."""

    rules: list[PendingVariantRuleRule]

    def validate(self, item: PendingVariantRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingVariantRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingVariantRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_variant_rule_validator() -> PendingVariantRuleValidator:
    return PendingVariantRuleValidator(
        rules=[PendingVariantRuleRequiredLabelRule(message="pending variant rule needs a value"), PendingVariantRuleDiscountRangeRule(min=5.2, max=2909.6), PendingVariantRuleRequiredCodeRule(message="pending variant rule needs a value"), PendingVariantRuleRequiredLocaleRule(message="pending variant rule needs an entry")],
    )


class PendingVariantRuleStore(Protocol):
    """Keeps pending variant rules by code."""

    def find(self, code: str) -> PendingVariantRule | None: ...

    def save(self, item: PendingVariantRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingVariantRule]: ...


@dataclass
class MemoryPendingVariantRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingVariantRule]
    order: list[str]

    def find(self, code: str) -> PendingVariantRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingVariantRule) -> None:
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

    def list(self) -> list[PendingVariantRule]:
        out: list[PendingVariantRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_variant_rule_store() -> PendingVariantRuleStore:
    return MemoryPendingVariantRuleStore(items={}, order=[])


@dataclass
class CachedPendingVariantRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingVariantRuleStore
    entries: dict[str, PendingVariantRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingVariantRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingVariantRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingVariantRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingVariantRule]:
        return self.inner.list()


def new_cached_pending_variant_rule_store(
    inner: MemoryPendingVariantRuleStore,
    ttl: int,
    clock: Clock,
) -> PendingVariantRuleStore:
    return CachedPendingVariantRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingVariantRuleQuery:
    """Selects pending variant rules. Empty fields match all."""

    locale: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingVariantRule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingVariantRule]) -> list[PendingVariantRule]:
        matched: list[PendingVariantRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_variant_rules(
    store: PendingVariantRuleStore,
    query: PendingVariantRuleQuery,
) -> list[PendingVariantRule]:
    return query.apply(store.list())


class PendingVariantRuleFactor(Protocol):
    """One step of the pending variant rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingVariantRule, value: float) -> float: ...


@dataclass
class RoundingPendingVariantRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingVariantRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingVariantRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingVariantRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingVariantRuleDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: PendingVariantRule, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class MinimumPendingVariantRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingVariantRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingVariantRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingVariantRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocalePendingVariantRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingVariantRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingVariantRuleEngine:
    """Runs the pending variant rule steps in order and keeps a trace of each."""

    steps: list[PendingVariantRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingVariantRule) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingVariantRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_variant_rule_engine() -> PendingVariantRuleEngine:
    return PendingVariantRuleEngine(
        steps=[RoundingPendingVariantRuleAdjuster(step=0.5), CapPendingVariantRuleAdjuster(cap=1870.0), PendingVariantRuleDiscountOffsetAdjuster(weight=1.82), MinimumPendingVariantRuleAdjuster(minimum=42.4), TieredPendingVariantRuleAdjuster(bounds=[496.0, 2331.0, 4056.0, 8373.0], rates=[1.15, 0.96, 0.87, 1.06]), LocalePendingVariantRuleAdjuster(factors={"east": 0.94, "online": 1.31, "north": 1.21})],
        trace=[],
        floor=1.5,
        ceiling=22886.7,
    )


@dataclass
class PendingVariantRuleService:
    """Moves pending variant rules through their life cycle and keeps a journal of what it did."""

    store: PendingVariantRuleStore
    validator: PendingVariantRuleValidator
    clock: Clock
    journal: list[str]
    engine: PendingVariantRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending variant rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingVariantRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending variant rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingVariantRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending variant rule {code} not found")
        result = self.engine.compute(item)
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


def new_pending_variant_rule_service(store: PendingVariantRuleStore, clock: Clock) -> PendingVariantRuleService:
    return PendingVariantRuleService(
        store=store,
        validator=default_pending_variant_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_variant_rule_engine(),
    )


def normalize_pending_variant_rule_code(code: str) -> str:
    """Puts a pending variant rule code in its canonical PVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVR-"):
        return clean
    return f"PVR-{clean.replace(' ', '-')}"


def pending_variant_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29984.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29984.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_guardrail_quotas_for_rule(items: list[PendingGuardrailQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_pending_variant_rules_from_quota(items: list[PendingGuardrailQuota]) -> list[PendingVariantRule]:
    out: list[PendingVariantRule] = []
    for item in items:
        derived = new_pending_variant_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_pending_variant_rule(item: PendingVariantRule) -> float:
    return guardrail_schedule_weight(1, True)
