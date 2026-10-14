"""Regional guardrail policies: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.policy.manual_variant_policy import ManualVariantPolicy
from acme_data.domains.experimentation.variant.policy.variant_score import variant_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalGuardrailPolicyStatus(StrEnum):
    """Where a regional guardrail policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalGuardrailPolicy:
    """The record of a regional guardrail policy and its current status."""

    code: str
    name: str
    summary: str
    cost: float
    duration_minutes: int
    margin: float
    partition: str
    locale: str
    status: RegionalGuardrailPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGuardrailPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalGuardrailPolicyStatus) -> bool:
        match self.status:
            case RegionalGuardrailPolicyStatus.DRAFT:
                return next_ == RegionalGuardrailPolicyStatus.PENDING or next_ == RegionalGuardrailPolicyStatus.ACTIVE
            case RegionalGuardrailPolicyStatus.PENDING:
                return next_ == RegionalGuardrailPolicyStatus.SUSPENDED or next_ == RegionalGuardrailPolicyStatus.CLOSED
            case RegionalGuardrailPolicyStatus.ACTIVE:
                return next_ == RegionalGuardrailPolicyStatus.SUSPENDED
            case RegionalGuardrailPolicyStatus.SUSPENDED:
                return next_ == RegionalGuardrailPolicyStatus.CLOSED
        return False

    def move_to(self, next_: RegionalGuardrailPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional guardrail policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) + self.cost, 2)

    def copy(self) -> RegionalGuardrailPolicy:
        return RegionalGuardrailPolicy(
            code=self.code,
            name=self.name,
            summary=self.summary,
            cost=self.cost,
            duration_minutes=self.duration_minutes,
            margin=self.margin,
            partition=self.partition,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_guardrail_policy(code: str, name: str) -> RegionalGuardrailPolicy:
    """Starts a regional guardrail policy in status draft."""
    return RegionalGuardrailPolicy(
        code=code,
        name=name,
        summary="",
        cost=0.0,
        duration_minutes=0,
        margin=0.0,
        partition="",
        locale="",
        status=RegionalGuardrailPolicyStatus.DRAFT,
    )


class RegionalGuardrailPolicyRule(Protocol):
    """A rule a regional guardrail policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGuardrailPolicy) -> list[str]: ...


@dataclass
class RegionalGuardrailPolicyRequiredPartitionRule:
    message: str

    def check(self, item: RegionalGuardrailPolicy) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalGuardrailPolicy) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RegionalGuardrailPolicyCodePrefixRule:
    prefix: str

    def check(self, item: RegionalGuardrailPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalGuardrailPolicyValidator:
    """Runs every rule of a regional guardrail policy."""

    rules: list[RegionalGuardrailPolicyRule]

    def validate(self, item: RegionalGuardrailPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGuardrailPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGuardrailPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_guardrail_policy_validator() -> RegionalGuardrailPolicyValidator:
    return RegionalGuardrailPolicyValidator(
        rules=[RegionalGuardrailPolicyRequiredPartitionRule(message="regional guardrail policy needs a value"), RegionalGuardrailPolicyMarginRangeRule(min=7.9, max=2853.8), RegionalGuardrailPolicyCodePrefixRule(prefix="X")],
    )


class RegionalGuardrailPolicyStore(Protocol):
    """Keeps regional guardrail policies by code."""

    def find(self, code: str) -> RegionalGuardrailPolicy | None: ...

    def save(self, item: RegionalGuardrailPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGuardrailPolicy]: ...


@dataclass
class MemoryRegionalGuardrailPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGuardrailPolicy]
    order: list[str]

    def find(self, code: str) -> RegionalGuardrailPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGuardrailPolicy) -> None:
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

    def list(self) -> list[RegionalGuardrailPolicy]:
        out: list[RegionalGuardrailPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_guardrail_policy_store() -> RegionalGuardrailPolicyStore:
    return MemoryRegionalGuardrailPolicyStore(items={}, order=[])


@dataclass
class CachedRegionalGuardrailPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGuardrailPolicyStore
    entries: dict[str, RegionalGuardrailPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGuardrailPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGuardrailPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGuardrailPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGuardrailPolicy]:
        return self.inner.list()


def new_cached_regional_guardrail_policy_store(
    inner: MemoryRegionalGuardrailPolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalGuardrailPolicyStore:
    return CachedRegionalGuardrailPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGuardrailPolicyQuery:
    """Selects regional guardrail policies. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGuardrailPolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGuardrailPolicy]) -> list[RegionalGuardrailPolicy]:
        matched: list[RegionalGuardrailPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_guardrail_policies(
    store: RegionalGuardrailPolicyStore,
    query: RegionalGuardrailPolicyQuery,
) -> list[RegionalGuardrailPolicy]:
    return query.apply(store.list())


class RegionalGuardrailPolicyModifier(Protocol):
    """One step of the regional guardrail policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGuardrailPolicy, value: float) -> float: ...


@dataclass
class TieredRegionalGuardrailPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalGuardrailPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalGuardrailPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalGuardrailPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalGuardrailPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGuardrailPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleRegionalGuardrailPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalGuardrailPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalGuardrailPolicyEngine:
    """Runs the regional guardrail policy steps in order and keeps a trace of each."""

    steps: list[RegionalGuardrailPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalGuardrailPolicy) -> float:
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

    def evaluate_all(self, items: list[RegionalGuardrailPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_guardrail_policy_engine() -> RegionalGuardrailPolicyEngine:
    return RegionalGuardrailPolicyEngine(
        steps=[TieredRegionalGuardrailPolicyAdjuster(bounds=[1050.0, 1807.0, 8438.0], rates=[1.07, 0.85, 1.14]), RoundingRegionalGuardrailPolicyAdjuster(step=5.0), MinimumRegionalGuardrailPolicyAdjuster(minimum=41.5), LocaleRegionalGuardrailPolicyAdjuster(factors={"online": 1.08})],
        trace=[],
        floor=4.0,
        ceiling=94212.8,
    )


@dataclass
class RegionalGuardrailPolicyView:
    """How screens and exports show a regional guardrail policy."""

    code: str
    name: str
    summary: str
    cost: str
    duration_minutes: str
    margin_text: str
    partition: str
    locale_text: str
    status_label: str


def to_regional_guardrail_policy_view(item: RegionalGuardrailPolicy) -> RegionalGuardrailPolicyView:
    return RegionalGuardrailPolicyView(
        code=item.code,
        name=item.name,
        summary=truncate(item.summary, 40),
        cost=format(item.cost, ".2f"),
        duration_minutes=str(item.duration_minutes),
        margin_text=format(item.margin, ".2f"),
        partition=item.partition,
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_regional_guardrail_policy_views(items: list[RegionalGuardrailPolicy]) -> list[RegionalGuardrailPolicyView]:
    views: list[RegionalGuardrailPolicyView] = []
    for item in items:
        views.append(to_regional_guardrail_policy_view(item))
    return views


def sum_regional_guardrail_policy_view(view: RegionalGuardrailPolicyView) -> float:
    parsed_cost = float(view.cost)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_margin = float(view.margin_text)
    return parsed_cost + float(parsed_duration_minutes) + parsed_margin


@dataclass
class RegionalGuardrailPolicyService:
    """Moves regional guardrail policies through their life cycle and keeps a journal of what it did."""

    store: RegionalGuardrailPolicyStore
    validator: RegionalGuardrailPolicyValidator
    clock: Clock
    journal: list[str]
    engine: RegionalGuardrailPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalGuardrailPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalGuardrailPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail policy {code} not found")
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


def new_regional_guardrail_policy_service(
    store: RegionalGuardrailPolicyStore,
    clock: Clock,
) -> RegionalGuardrailPolicyService:
    return RegionalGuardrailPolicyService(
        store=store,
        validator=default_regional_guardrail_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_guardrail_policy_engine(),
    )


def merge_regional_guardrail_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_guardrail_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70524.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70524.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_guardrail_policy_code(code: str) -> str:
    """Puts a regional guardrail policy code in its canonical RGP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGP-"):
        return clean
    return f"RGP-{clean.replace(' ', '-')}"


def regional_guardrail_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_manual_variant_policies_for_policy(items: list[ManualVariantPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_regional_guardrail_policies_from_policy(
    items: list[ManualVariantPolicy],
) -> list[RegionalGuardrailPolicy]:
    out: list[RegionalGuardrailPolicy] = []
    for item in items:
        derived = new_regional_guardrail_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_regional_guardrail_policy(item: RegionalGuardrailPolicy) -> float:
    return variant_score_weight(3, True)
