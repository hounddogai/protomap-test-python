"""Legacy glossary term plans: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.targets.default_steward_allocation import DefaultStewardAllocation
from acme_data.domains.catalogops.steward.targets.strict_steward_ledger import normalize_strict_steward_ledger_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyGlossaryTermPlanStatus(StrEnum):
    """Where a legacy glossary term plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyGlossaryTermPlan:
    """The record of a legacy glossary term plan and its current status."""

    code: str
    name: str
    channel: str
    owner_id: str
    amount: float
    approved: bool
    drift: float
    limit: int
    country: str
    status: LegacyGlossaryTermPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGlossaryTermPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyGlossaryTermPlanStatus) -> bool:
        match self.status:
            case LegacyGlossaryTermPlanStatus.DRAFT:
                match next_:
                    case LegacyGlossaryTermPlanStatus.CLOSED:
                        return True
                return False
            case LegacyGlossaryTermPlanStatus.PENDING:
                match next_:
                    case LegacyGlossaryTermPlanStatus.CLOSED:
                        return True
                return False
            case LegacyGlossaryTermPlanStatus.ACTIVE:
                match next_:
                    case LegacyGlossaryTermPlanStatus.SUSPENDED | LegacyGlossaryTermPlanStatus.CLOSED:
                        return True
                return False
            case LegacyGlossaryTermPlanStatus.SUSPENDED:
                match next_:
                    case LegacyGlossaryTermPlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyGlossaryTermPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy glossary term plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(self.drift + self.amount, 2)

    def copy(self) -> LegacyGlossaryTermPlan:
        return LegacyGlossaryTermPlan(
            code=self.code,
            name=self.name,
            channel=self.channel,
            owner_id=self.owner_id,
            amount=self.amount,
            approved=self.approved,
            drift=self.drift,
            limit=self.limit,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_glossary_term_plan(code: str, name: str) -> LegacyGlossaryTermPlan:
    """Starts a legacy glossary term plan in status draft."""
    return LegacyGlossaryTermPlan(
        code=code,
        name=name,
        channel="",
        owner_id="",
        amount=0.0,
        approved=False,
        drift=0.0,
        limit=0,
        country="",
        status=LegacyGlossaryTermPlanStatus.DRAFT,
    )


class LegacyGlossaryTermPlanRule(Protocol):
    """A rule a legacy glossary term plan must pass. Check returns its problems, or none."""

    def check(self, item: LegacyGlossaryTermPlan) -> list[str]: ...


@dataclass
class LegacyGlossaryTermPlanRequiredCodeRule:
    message: str

    def check(self, item: LegacyGlossaryTermPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGlossaryTermPlanCodeLengthRule:
    max_length: int

    def check(self, item: LegacyGlossaryTermPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyGlossaryTermPlanAllowedCountryRule:
    allowed: list[str]

    def check(self, item: LegacyGlossaryTermPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is out of range"]
        return []


@dataclass
class LegacyGlossaryTermPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyGlossaryTermPlan) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyGlossaryTermPlanRequiredChannelRule:
    message: str

    def check(self, item: LegacyGlossaryTermPlan) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGlossaryTermPlanValidator:
    """Runs every rule of a legacy glossary term plan."""

    rules: list[LegacyGlossaryTermPlanRule]

    def validate(self, item: LegacyGlossaryTermPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyGlossaryTermPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyGlossaryTermPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_glossary_term_plan_validator() -> LegacyGlossaryTermPlanValidator:
    return LegacyGlossaryTermPlanValidator(
        rules=[LegacyGlossaryTermPlanRequiredCodeRule(message="legacy glossary term plan needs this field"), LegacyGlossaryTermPlanCodeLengthRule(max_length=16), LegacyGlossaryTermPlanAllowedCountryRule(allowed=["capped", "scheduled"]), LegacyGlossaryTermPlanDriftRangeRule(min=2.0, max=1108.7), LegacyGlossaryTermPlanRequiredChannelRule(message="legacy glossary term plan needs an entry")],
    )


class LegacyGlossaryTermPlanStore(Protocol):
    """Keeps legacy glossary term plans by code."""

    def find(self, code: str) -> LegacyGlossaryTermPlan | None: ...

    def save(self, item: LegacyGlossaryTermPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGlossaryTermPlan]: ...


@dataclass
class MemoryLegacyGlossaryTermPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGlossaryTermPlan]
    order: list[str]

    def find(self, code: str) -> LegacyGlossaryTermPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGlossaryTermPlan) -> None:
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

    def list(self) -> list[LegacyGlossaryTermPlan]:
        out: list[LegacyGlossaryTermPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_glossary_term_plan_store() -> LegacyGlossaryTermPlanStore:
    return MemoryLegacyGlossaryTermPlanStore(items={}, order=[])


@dataclass
class CachedLegacyGlossaryTermPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGlossaryTermPlanStore
    entries: dict[str, LegacyGlossaryTermPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGlossaryTermPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGlossaryTermPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGlossaryTermPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGlossaryTermPlan]:
        return self.inner.list()


def new_cached_legacy_glossary_term_plan_store(
    inner: MemoryLegacyGlossaryTermPlanStore,
    ttl: int,
    clock: Clock,
) -> LegacyGlossaryTermPlanStore:
    return CachedLegacyGlossaryTermPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGlossaryTermPlanQuery:
    """Selects legacy glossary term plans. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGlossaryTermPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGlossaryTermPlan]) -> list[LegacyGlossaryTermPlan]:
        matched: list[LegacyGlossaryTermPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_glossary_term_plans(
    store: LegacyGlossaryTermPlanStore,
    query: LegacyGlossaryTermPlanQuery,
) -> list[LegacyGlossaryTermPlan]:
    return query.apply(store.list())


@dataclass
class LegacyGlossaryTermPlanView:
    """How screens and exports show a legacy glossary term plan."""

    code: str
    name_text: str
    channel: str
    owner_id_text: str
    amount: str
    approved: str
    drift_text: str
    limit: str
    country: str
    status_label: str


def to_legacy_glossary_term_plan_view(item: LegacyGlossaryTermPlan) -> LegacyGlossaryTermPlanView:
    return LegacyGlossaryTermPlanView(
        code=item.code,
        name_text=item.name,
        channel=item.channel,
        owner_id_text=truncate(item.owner_id, 80),
        amount=format(item.amount, ".2f"),
        approved=f"{item.approved}",
        drift_text=format(item.drift, ".2f"),
        limit=str(item.limit),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_glossary_term_plan_views(items: list[LegacyGlossaryTermPlan]) -> list[LegacyGlossaryTermPlanView]:
    views: list[LegacyGlossaryTermPlanView] = []
    for item in items:
        views.append(to_legacy_glossary_term_plan_view(item))
    return views


def sum_legacy_glossary_term_plan_view(view: LegacyGlossaryTermPlanView) -> float:
    parsed_amount = float(view.amount)
    parsed_drift = float(view.drift_text)
    parsed_limit = int(view.limit)
    return parsed_amount + parsed_drift + float(parsed_limit)


@dataclass
class LegacyGlossaryTermPlanManager:
    """Moves legacy glossary term plans through their life cycle and keeps a journal of what it did."""

    store: LegacyGlossaryTermPlanStore
    validator: LegacyGlossaryTermPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyGlossaryTermPlanStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyGlossaryTermPlanStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_glossary_term_plan_manager(
    store: LegacyGlossaryTermPlanStore,
    clock: Clock,
) -> LegacyGlossaryTermPlanManager:
    return LegacyGlossaryTermPlanManager(
        store=store,
        validator=default_legacy_glossary_term_plan_validator(),
        clock=clock,
        journal=[],
    )


def classify_legacy_glossary_term_plan(score: float) -> str:
    """Names the band a legacy glossary term plan score falls in."""
    if score < 3.8:
        return "high"
    if score < 17.4:
        return "watch"
    return "minimal"


def probe_legacy_glossary_term_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-glossary-term-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_steward_allocations_for_plan(items: list[DefaultStewardAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_legacy_glossary_term_plans_from_allocation(
    items: list[DefaultStewardAllocation],
) -> list[LegacyGlossaryTermPlan]:
    out: list[LegacyGlossaryTermPlan] = []
    for item in items:
        derived = new_legacy_glossary_term_plan(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_legacy_glossary_term_plan(item: LegacyGlossaryTermPlan) -> str:
    return normalize_strict_steward_ledger_code(item.code)
