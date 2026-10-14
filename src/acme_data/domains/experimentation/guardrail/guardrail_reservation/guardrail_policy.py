"""Guardrail policies: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.reservation.guardrail_reservation import (
    GuardrailReservation,
    normalize_guardrail_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailPolicyStatus(StrEnum):
    """Where a guardrail policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailPolicy:
    """One guardrail policy, with what the planners need to act on it."""

    code: str
    label: str
    checksum: str
    budget: float
    sequence: int
    country: str
    category: str
    approved: bool
    created_at: int
    margin: float
    status: GuardrailPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailPolicyStatus) -> bool:
        match self.status:
            case GuardrailPolicyStatus.CREATED:
                match next_:
                    case GuardrailPolicyStatus.RETIRED:
                        return True
                return False
            case GuardrailPolicyStatus.VALIDATED:
                return next_ == GuardrailPolicyStatus.PUBLISHED or next_ == GuardrailPolicyStatus.RETIRED
            case GuardrailPolicyStatus.PUBLISHED:
                return next_ == GuardrailPolicyStatus.RETIRED
        return False

    def move_to(self, next_: GuardrailPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'guardrail policy'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.sequence) * self.budget, 2)

    def copy(self) -> GuardrailPolicy:
        return GuardrailPolicy(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            budget=self.budget,
            sequence=self.sequence,
            country=self.country,
            category=self.category,
            approved=self.approved,
            created_at=self.created_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_guardrail_policy(code: str, label: str) -> GuardrailPolicy:
    """Starts a guardrail policy in status created."""
    return GuardrailPolicy(
        code=code,
        label=label,
        checksum="",
        budget=0.0,
        sequence=0,
        country="",
        category="",
        approved=False,
        created_at=0,
        margin=0.0,
        status=GuardrailPolicyStatus.CREATED,
    )


class GuardrailPolicyRule(Protocol):
    """A rule a guardrail policy must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailPolicy) -> list[str]: ...


@dataclass
class GuardrailPolicyApprovedGuardRule:
    limit: float

    def check(self, item: GuardrailPolicy) -> list[str]:
        if item.approved and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while approved"]
        return []


@dataclass
class GuardrailPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GuardrailPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class GuardrailPolicyCountryLengthRule:
    max_length: int

    def check(self, item: GuardrailPolicy) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailPolicyLabelLengthRule:
    max_length: int

    def check(self, item: GuardrailPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailPolicyRequiredCountryRule:
    message: str

    def check(self, item: GuardrailPolicy) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailPolicy) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailPolicyValidator:
    """Runs every rule of a guardrail policy."""

    rules: list[GuardrailPolicyRule]

    def validate(self, item: GuardrailPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_policy_validator() -> GuardrailPolicyValidator:
    return GuardrailPolicyValidator(
        rules=[GuardrailPolicyApprovedGuardRule(limit=6.9), GuardrailPolicyAllowedCodeRule(allowed=["capped", "adaptive"]), GuardrailPolicyCountryLengthRule(max_length=255), GuardrailPolicyLabelLengthRule(max_length=120), GuardrailPolicyRequiredCountryRule(message="guardrail policy needs an entry"), GuardrailPolicyMarginRangeRule(min=5.5, max=4909.2)],
    )


class GuardrailPolicyStore(Protocol):
    """Keeps guardrail policies by code."""

    def find(self, code: str) -> GuardrailPolicy | None: ...

    def save(self, item: GuardrailPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailPolicy]: ...


@dataclass
class MemoryGuardrailPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailPolicy]
    order: list[str]

    def find(self, code: str) -> GuardrailPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailPolicy) -> None:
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

    def list(self) -> list[GuardrailPolicy]:
        out: list[GuardrailPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_policy_store() -> GuardrailPolicyStore:
    return MemoryGuardrailPolicyStore(items={}, order=[])


@dataclass
class CachedGuardrailPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailPolicyStore
    entries: dict[str, GuardrailPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailPolicy]:
        return self.inner.list()


def new_cached_guardrail_policy_store(
    inner: MemoryGuardrailPolicyStore,
    ttl: int,
    clock: Clock,
) -> GuardrailPolicyStore:
    return CachedGuardrailPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailPolicyQuery:
    """Selects guardrail policies. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailPolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailPolicy]) -> list[GuardrailPolicy]:
        matched: list[GuardrailPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_policies(store: GuardrailPolicyStore, query: GuardrailPolicyQuery) -> list[GuardrailPolicy]:
    return query.apply(store.list())


class GuardrailPolicyModifier(Protocol):
    """One step of the guardrail policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailPolicy, value: float) -> float: ...


@dataclass
class CountryGuardrailPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GuardrailPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGuardrailPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGuardrailPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGuardrailPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailPolicyEngine:
    """Runs the guardrail policy steps in order and keeps a trace of each."""

    steps: list[GuardrailPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailPolicy) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_policy_engine(flags: Registry) -> GuardrailPolicyEngine:
    return GuardrailPolicyEngine(
        steps=[CountryGuardrailPolicyAdjuster(factors={"retail": 0.87, "east": 0.86, "west": 1.33}), MinimumGuardrailPolicyAdjuster(minimum=27.6), PercentGuardrailPolicyAdjuster(percent=-12.3), TieredGuardrailPolicyAdjuster(bounds=[8374.0, 9426.0], rates=[1.13, 1.1]), FlaggedGuardrailPolicyAdjuster(flags=flags, flag="guardrail-policy-manual", percent=9.1)],
        trace=[],
        floor=3.3,
        ceiling=58732.7,
    )


@dataclass
class GuardrailPolicyView:
    """How screens and exports show a guardrail policy."""

    code: str
    label: str
    checksum_text: str
    budget: str
    sequence: str
    country_text: str
    category: str
    approved_text: str
    created_at: str
    margin: str
    status_label: str


def to_guardrail_policy_view(item: GuardrailPolicy) -> GuardrailPolicyView:
    return GuardrailPolicyView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 64),
        checksum_text=item.checksum,
        budget=format(item.budget, ".2f"),
        sequence=str(item.sequence),
        country_text=item.country,
        category=truncate(item.category, 80),
        approved_text=f"{item.approved}",
        created_at=str(item.created_at),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_policy_views(items: list[GuardrailPolicy]) -> list[GuardrailPolicyView]:
    views: list[GuardrailPolicyView] = []
    for item in items:
        views.append(to_guardrail_policy_view(item))
    return views


def sum_guardrail_policy_view(view: GuardrailPolicyView) -> float:
    parsed_budget = float(view.budget)
    parsed_sequence = int(view.sequence)
    parsed_created_at = int(view.created_at)
    return parsed_budget + float(parsed_sequence) + float(parsed_created_at)


@dataclass
class GuardrailPolicyReport:
    """Totals of guardrail policies by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_guardrail_policy_report(title: str, items: list[GuardrailPolicy], clock: Clock) -> GuardrailPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailPolicyDesk:
    """Moves guardrail policies through their life cycle and keeps a journal of what it did."""

    store: GuardrailPolicyStore
    validator: GuardrailPolicyValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailPolicyStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailPolicyStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail policy {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_guardrail_policy_desk(store: GuardrailPolicyStore, clock: Clock, flags: Registry) -> GuardrailPolicyDesk:
    return GuardrailPolicyDesk(
        store=store,
        validator=default_guardrail_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_policy_engine(flags),
    )


def normalize_guardrail_policy_code(code: str) -> str:
    """Puts a guardrail policy code in its canonical GP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GP-"):
        return clean
    return f"GP-{clean.replace(' ', '-')}"


def guardrail_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69004.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69004.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_guardrail_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_guardrail_reservations_for_policy(items: list[GuardrailReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_guardrail_policies_from_reservation(items: list[GuardrailReservation]) -> list[GuardrailPolicy]:
    out: list[GuardrailPolicy] = []
    for item in items:
        derived = new_guardrail_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_guardrail_policy(item: GuardrailPolicy) -> str:
    return normalize_guardrail_reservation_code(item.code)
