"""Capped incident policies: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.ledger.capped_incident_agreement import (
    CappedIncidentAgreement,
    normalize_capped_incident_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class CappedIncidentPolicyStatus(StrEnum):
    """Where a capped incident policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedIncidentPolicy:
    """A capped incident policy. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    model_id: str
    sequence: int
    margin: float
    checksum: str
    budget: float
    status: CappedIncidentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentPolicyStatus) -> bool:
        match self.status:
            case CappedIncidentPolicyStatus.DRAFT:
                match next_:
                    case CappedIncidentPolicyStatus.PENDING | CappedIncidentPolicyStatus.CLOSED:
                        return True
                return False
            case CappedIncidentPolicyStatus.PENDING:
                match next_:
                    case CappedIncidentPolicyStatus.ACTIVE | CappedIncidentPolicyStatus.CLOSED:
                        return True
                return False
            case CappedIncidentPolicyStatus.ACTIVE:
                match next_:
                    case CappedIncidentPolicyStatus.SUSPENDED:
                        return True
                return False
            case CappedIncidentPolicyStatus.SUSPENDED:
                match next_:
                    case CappedIncidentPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedIncidentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.budget + float(self.sequence), 2)

    def copy(self) -> CappedIncidentPolicy:
        return CappedIncidentPolicy(
            code=self.code,
            title=self.title,
            category=self.category,
            model_id=self.model_id,
            sequence=self.sequence,
            margin=self.margin,
            checksum=self.checksum,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_incident_policy(code: str, title: str) -> CappedIncidentPolicy:
    """Starts a capped incident policy in status draft."""
    return CappedIncidentPolicy(
        code=code,
        title=title,
        category="",
        model_id="",
        sequence=0,
        margin=0.0,
        checksum="",
        budget=0.0,
        status=CappedIncidentPolicyStatus.DRAFT,
    )


class CappedIncidentPolicyRule(Protocol):
    """A rule a capped incident policy must pass. Check returns its problems, or none."""

    def check(self, item: CappedIncidentPolicy) -> list[str]: ...


@dataclass
class CappedIncidentPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedIncidentPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class CappedIncidentPolicyBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CappedIncidentPolicy) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CappedIncidentPolicyRequiredCodeRule:
    message: str

    def check(self, item: CappedIncidentPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIncidentPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedIncidentPolicy) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedIncidentPolicyCodeLengthRule:
    max_length: int

    def check(self, item: CappedIncidentPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIncidentPolicyValidator:
    """Runs every rule of a capped incident policy."""

    rules: list[CappedIncidentPolicyRule]

    def validate(self, item: CappedIncidentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedIncidentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIncidentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_incident_policy_validator() -> CappedIncidentPolicyValidator:
    return CappedIncidentPolicyValidator(
        rules=[CappedIncidentPolicyAllowedCodeRule(allowed=["lenient"]), CappedIncidentPolicyBudgetRangeRule(min=9.0, max=3320.9), CappedIncidentPolicyRequiredCodeRule(message="capped incident policy needs this field"), CappedIncidentPolicyMarginRangeRule(min=8.5, max=341.0), CappedIncidentPolicyCodeLengthRule(max_length=255)],
    )


class CappedIncidentPolicyStore(Protocol):
    """Keeps capped incident policies by code."""

    def find(self, code: str) -> CappedIncidentPolicy | None: ...

    def save(self, item: CappedIncidentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIncidentPolicy]: ...


@dataclass
class MemoryCappedIncidentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIncidentPolicy]
    order: list[str]

    def find(self, code: str) -> CappedIncidentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIncidentPolicy) -> None:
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

    def list(self) -> list[CappedIncidentPolicy]:
        out: list[CappedIncidentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_incident_policy_store() -> CappedIncidentPolicyStore:
    return MemoryCappedIncidentPolicyStore(items={}, order=[])


@dataclass
class CachedCappedIncidentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIncidentPolicyStore
    entries: dict[str, CappedIncidentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIncidentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIncidentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIncidentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIncidentPolicy]:
        return self.inner.list()


def new_cached_capped_incident_policy_store(
    inner: MemoryCappedIncidentPolicyStore,
    ttl: int,
    clock: Clock,
) -> CappedIncidentPolicyStore:
    return CachedCappedIncidentPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIncidentPolicyQuery:
    """Selects capped incident policies. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIncidentPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIncidentPolicy]) -> list[CappedIncidentPolicy]:
        matched: list[CappedIncidentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_incident_policies(
    store: CappedIncidentPolicyStore,
    query: CappedIncidentPolicyQuery,
) -> list[CappedIncidentPolicy]:
    return query.apply(store.list())


class CappedIncidentPolicyStep(Protocol):
    """One step of the capped incident policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIncidentPolicy, value: float) -> float: ...


@dataclass
class FlaggedCappedIncidentPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedIncidentPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedIncidentPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedIncidentPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedIncidentPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedIncidentPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedIncidentPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedIncidentPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedIncidentPolicyEngine:
    """Runs the capped incident policy steps in order and keeps a trace of each."""

    steps: list[CappedIncidentPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedIncidentPolicy) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedIncidentPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_incident_policy_engine(flags: Registry) -> CappedIncidentPolicyEngine:
    return CappedIncidentPolicyEngine(
        steps=[FlaggedCappedIncidentPolicyAdjuster(flags=flags, flag="capped-incident-policy-seasonal", percent=3.6), CapCappedIncidentPolicyAdjuster(cap=4933.0), PercentCappedIncidentPolicyAdjuster(percent=-6.9), TieredCappedIncidentPolicyAdjuster(bounds=[2257.0, 9166.0], rates=[1.11, 0.86])],
        trace=[],
        floor=1.2,
        ceiling=94757.5,
    )


@dataclass
class CappedIncidentPolicyView:
    """How screens and exports show a capped incident policy."""

    code_text: str
    title_text: str
    category_text: str
    model_id: str
    sequence: str
    margin: str
    checksum: str
    budget: str
    status_label: str


def to_capped_incident_policy_view(item: CappedIncidentPolicy) -> CappedIncidentPolicyView:
    return CappedIncidentPolicyView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        category_text=item.category,
        model_id=item.model_id,
        sequence=str(item.sequence),
        margin=format(item.margin, ".2f"),
        checksum=item.checksum,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_policy_views(items: list[CappedIncidentPolicy]) -> list[CappedIncidentPolicyView]:
    views: list[CappedIncidentPolicyView] = []
    for item in items:
        views.append(to_capped_incident_policy_view(item))
    return views


def sum_capped_incident_policy_view(view: CappedIncidentPolicyView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_margin = float(view.margin)
    parsed_budget = float(view.budget)
    return float(parsed_sequence) + parsed_margin + parsed_budget


@dataclass
class CappedIncidentPolicyCoordinator:
    """Moves capped incident policies through their life cycle and keeps a journal of what it did."""

    store: CappedIncidentPolicyStore
    validator: CappedIncidentPolicyValidator
    clock: Clock
    journal: list[str]
    engine: CappedIncidentPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedIncidentPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedIncidentPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped incident policy {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_capped_incident_policy_coordinator(
    store: CappedIncidentPolicyStore,
    clock: Clock,
    flags: Registry,
) -> CappedIncidentPolicyCoordinator:
    return CappedIncidentPolicyCoordinator(
        store=store,
        validator=default_capped_incident_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_incident_policy_engine(flags),
    )


def capped_incident_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def capped_incident_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69912.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69912.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_capped_incident_policy_code(code: str) -> str:
    """Puts a capped incident policy code in its canonical CIP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CIP-"):
        return clean
    return f"CIP-{clean.replace(' ', '-')}"


def summarize_capped_incident_agreements_for_policy(items: list[CappedIncidentAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_capped_incident_policies_from_agreement(
    items: list[CappedIncidentAgreement],
) -> list[CappedIncidentPolicy]:
    out: list[CappedIncidentPolicy] = []
    for item in items:
        derived = new_capped_incident_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_capped_incident_policy(item: CappedIncidentPolicy) -> str:
    return normalize_capped_incident_agreement_code(item.code)
