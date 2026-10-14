"""Lenient audit budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.variance.consent_variance import normalize_consent_variance_code
from acme_data.domains.governance.consent.variance.lenient_consent_forecast import LenientConsentForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientAuditBudgetStatus(StrEnum):
    """Where a lenient audit budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientAuditBudget:
    """A lenient audit budget. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    version: int
    tags: list[str]
    sequence: int
    status: LenientAuditBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAuditBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientAuditBudgetStatus) -> bool:
        match self.status:
            case LenientAuditBudgetStatus.CREATED:
                return next_ == LenientAuditBudgetStatus.PUBLISHED
            case LenientAuditBudgetStatus.VALIDATED:
                return next_ == LenientAuditBudgetStatus.RETIRED
            case LenientAuditBudgetStatus.PUBLISHED:
                match next_:
                    case LenientAuditBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAuditBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient audit budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'lenient audit budget'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.sequence) - float(self.expires_at), 2)

    def copy(self) -> LenientAuditBudget:
        return LenientAuditBudget(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            version=self.version,
            tags=self.tags,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_audit_budget(code: str, name: str) -> LenientAuditBudget:
    """Starts a lenient audit budget in status created."""
    return LenientAuditBudget(
        code=code,
        name=name,
        expires_at=0,
        version=0,
        tags=[],
        sequence=0,
        status=LenientAuditBudgetStatus.CREATED,
    )


class LenientAuditBudgetRule(Protocol):
    """A rule a lenient audit budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientAuditBudget) -> list[str]: ...


@dataclass
class LenientAuditBudgetCodePrefixRule:
    prefix: str

    def check(self, item: LenientAuditBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientAuditBudgetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LenientAuditBudget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LenientAuditBudgetSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientAuditBudget) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAuditBudgetRequiredNameRule:
    message: str

    def check(self, item: LenientAuditBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: LenientAuditBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class LenientAuditBudgetValidator:
    """Runs every rule of a lenient audit budget."""

    rules: list[LenientAuditBudgetRule]

    def validate(self, item: LenientAuditBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientAuditBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAuditBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_audit_budget_validator() -> LenientAuditBudgetValidator:
    return LenientAuditBudgetValidator(
        rules=[LenientAuditBudgetCodePrefixRule(prefix="Q"), LenientAuditBudgetTagsLimitRule(max_count=64, banned=["scheduled", "seasonal", "rolling"]), LenientAuditBudgetSequenceRangeRule(min=16, max=120), LenientAuditBudgetRequiredNameRule(message="lenient audit budget needs a value"), LenientAuditBudgetAllowedNameRule(allowed=["tiered", "scheduled", "global"])],
    )


class LenientAuditBudgetStore(Protocol):
    """Keeps lenient audit budgets by code."""

    def find(self, code: str) -> LenientAuditBudget | None: ...

    def save(self, item: LenientAuditBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAuditBudget]: ...


@dataclass
class MemoryLenientAuditBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAuditBudget]
    order: list[str]

    def find(self, code: str) -> LenientAuditBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAuditBudget) -> None:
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

    def list(self) -> list[LenientAuditBudget]:
        out: list[LenientAuditBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_audit_budget_store() -> LenientAuditBudgetStore:
    return MemoryLenientAuditBudgetStore(items={}, order=[])


@dataclass
class CachedLenientAuditBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAuditBudgetStore
    entries: dict[str, LenientAuditBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAuditBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAuditBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAuditBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAuditBudget]:
        return self.inner.list()


def new_cached_lenient_audit_budget_store(
    inner: MemoryLenientAuditBudgetStore,
    ttl: int,
    clock: Clock,
) -> LenientAuditBudgetStore:
    return CachedLenientAuditBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAuditBudgetQuery:
    """Selects lenient audit budgets. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAuditBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAuditBudget]) -> list[LenientAuditBudget]:
        matched: list[LenientAuditBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_audit_budgets(
    store: LenientAuditBudgetStore,
    query: LenientAuditBudgetQuery,
) -> list[LenientAuditBudget]:
    return query.apply(store.list())


class LenientAuditBudgetAdjuster(Protocol):
    """One step of the lenient audit budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAuditBudget, value: float) -> float: ...


@dataclass
class FlaggedLenientAuditBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAuditBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLenientAuditBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientAuditBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientAuditBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAuditBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientAuditBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAuditBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientAuditBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAuditBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientAuditBudgetEngine:
    """Runs the lenient audit budget steps in order and keeps a trace of each."""

    steps: list[LenientAuditBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientAuditBudget) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientAuditBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_audit_budget_engine(flags: Registry) -> LenientAuditBudgetEngine:
    return LenientAuditBudgetEngine(
        steps=[FlaggedLenientAuditBudgetAdjuster(flags=flags, flag="lenient-audit-budget-seasonal", percent=7.4), NameLenientAuditBudgetAdjuster(factors={"north": 1.05}), PercentLenientAuditBudgetAdjuster(percent=-19.3), RoundingLenientAuditBudgetAdjuster(step=0.5), MinimumLenientAuditBudgetAdjuster(minimum=29.1)],
        trace=[],
        floor=4.6,
        ceiling=40561.9,
    )


@dataclass
class LenientAuditBudgetView:
    """How screens and exports show a lenient audit budget."""

    code: str
    name: str
    expires_at_text: str
    version: str
    sequence: str
    status_label: str


def to_lenient_audit_budget_view(item: LenientAuditBudget) -> LenientAuditBudgetView:
    return LenientAuditBudgetView(
        code=item.code,
        name=truncate(item.name, 64),
        expires_at_text=str(item.expires_at),
        version=str(item.version),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_audit_budget_views(items: list[LenientAuditBudget]) -> list[LenientAuditBudgetView]:
    views: list[LenientAuditBudgetView] = []
    for item in items:
        views.append(to_lenient_audit_budget_view(item))
    return views


def sum_lenient_audit_budget_view(view: LenientAuditBudgetView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_version = int(view.version)
    parsed_sequence = int(view.sequence)
    return float(parsed_expires_at) + float(parsed_version) + float(parsed_sequence)


@dataclass
class LenientAuditBudgetDesk:
    """Moves lenient audit budgets through their life cycle and keeps a journal of what it did."""

    store: LenientAuditBudgetStore
    validator: LenientAuditBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LenientAuditBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAuditBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAuditBudgetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_audit_budget_desk(
    store: LenientAuditBudgetStore,
    clock: Clock,
    flags: Registry,
) -> LenientAuditBudgetDesk:
    return LenientAuditBudgetDesk(
        store=store,
        validator=default_lenient_audit_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_audit_budget_engine(flags),
    )


def lenient_audit_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_lenient_audit_budget_code(code: str) -> str:
    """Puts a lenient audit budget code in its canonical LAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LAB-"):
        return clean
    return f"LAB-{clean.replace(' ', '-')}"


def probe_lenient_audit_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-audit-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_consent_forecasts_for_budget(items: list[LenientConsentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_audit_budgets_from_forecast(items: list[LenientConsentForecast]) -> list[LenientAuditBudget]:
    out: list[LenientAuditBudget] = []
    for item in items:
        derived = new_lenient_audit_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_lenient_audit_budget(item: LenientAuditBudget) -> str:
    return normalize_consent_variance_code(item.code)
