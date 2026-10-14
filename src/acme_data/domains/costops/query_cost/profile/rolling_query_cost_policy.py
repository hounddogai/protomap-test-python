"""Rolling query cost policies: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RollingQueryCostPolicyStatus(StrEnum):
    """Where a rolling query cost policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingQueryCostPolicy:
    """A rolling query cost policy. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    phone: str
    watermark: int
    amount: float
    visible: bool
    duration_minutes: int
    summary: str
    description: str
    status: RollingQueryCostPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryCostPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingQueryCostPolicyStatus) -> bool:
        match self.status:
            case RollingQueryCostPolicyStatus.PROPOSED:
                match next_:
                    case RollingQueryCostPolicyStatus.REJECTED:
                        return True
                return False
            case RollingQueryCostPolicyStatus.APPROVED:
                match next_:
                    case RollingQueryCostPolicyStatus.REJECTED:
                        return True
                return False
            case RollingQueryCostPolicyStatus.REJECTED:
                return next_ == RollingQueryCostPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingQueryCostPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query cost policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.amount + float(self.watermark), 2)

    def copy(self) -> RollingQueryCostPolicy:
        return RollingQueryCostPolicy(
            code=self.code,
            title=self.title,
            drift=self.drift,
            phone=self.phone,
            watermark=self.watermark,
            amount=self.amount,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            summary=self.summary,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_query_cost_policy(code: str, title: str) -> RollingQueryCostPolicy:
    """Starts a rolling query cost policy in status proposed."""
    return RollingQueryCostPolicy(
        code=code,
        title=title,
        drift=0.0,
        phone="",
        watermark=0,
        amount=0.0,
        visible=False,
        duration_minutes=0,
        summary="",
        description="",
        status=RollingQueryCostPolicyStatus.PROPOSED,
    )


class RollingQueryCostPolicyRule(Protocol):
    """A rule a rolling query cost policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingQueryCostPolicy) -> list[str]: ...


@dataclass
class RollingQueryCostPolicyRequiredCodeRule:
    message: str

    def check(self, item: RollingQueryCostPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryCostPolicyRequiredSummaryRule:
    message: str

    def check(self, item: RollingQueryCostPolicy) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryCostPolicyPhoneLengthRule:
    max_length: int

    def check(self, item: RollingQueryCostPolicy) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryCostPolicyValidator:
    """Runs every rule of a rolling query cost policy."""

    rules: list[RollingQueryCostPolicyRule]

    def validate(self, item: RollingQueryCostPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingQueryCostPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQueryCostPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_query_cost_policy_validator() -> RollingQueryCostPolicyValidator:
    return RollingQueryCostPolicyValidator(
        rules=[RollingQueryCostPolicyRequiredCodeRule(message="rolling query cost policy needs a value"), RollingQueryCostPolicyRequiredSummaryRule(message="rolling query cost policy needs an entry"), RollingQueryCostPolicyPhoneLengthRule(max_length=1000)],
    )


class RollingQueryCostPolicyStore(Protocol):
    """Keeps rolling query cost policies by code."""

    def find(self, code: str) -> RollingQueryCostPolicy | None: ...

    def save(self, item: RollingQueryCostPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQueryCostPolicy]: ...


@dataclass
class MemoryRollingQueryCostPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQueryCostPolicy]
    order: list[str]

    def find(self, code: str) -> RollingQueryCostPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQueryCostPolicy) -> None:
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

    def list(self) -> list[RollingQueryCostPolicy]:
        out: list[RollingQueryCostPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_query_cost_policy_store() -> RollingQueryCostPolicyStore:
    return MemoryRollingQueryCostPolicyStore(items={}, order=[])


@dataclass
class CachedRollingQueryCostPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQueryCostPolicyStore
    entries: dict[str, RollingQueryCostPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQueryCostPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQueryCostPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQueryCostPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQueryCostPolicy]:
        return self.inner.list()


def new_cached_rolling_query_cost_policy_store(
    inner: MemoryRollingQueryCostPolicyStore,
    ttl: int,
    clock: Clock,
) -> RollingQueryCostPolicyStore:
    return CachedRollingQueryCostPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQueryCostPolicyQuery:
    """Selects rolling query cost policies. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQueryCostPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQueryCostPolicy]) -> list[RollingQueryCostPolicy]:
        matched: list[RollingQueryCostPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_query_cost_policies(
    store: RollingQueryCostPolicyStore,
    query: RollingQueryCostPolicyQuery,
) -> list[RollingQueryCostPolicy]:
    return query.apply(store.list())


class RollingQueryCostPolicyModifier(Protocol):
    """One step of the rolling query cost policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float: ...


@dataclass
class MinimumRollingQueryCostPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingQueryCostPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingQueryCostPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleRollingQueryCostPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingQueryCostPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingQueryCostPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingQueryCostPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingQueryCostPolicyEngine:
    """Runs the rolling query cost policy steps in order and keeps a trace of each."""

    steps: list[RollingQueryCostPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingQueryCostPolicy) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingQueryCostPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_query_cost_policy_engine(flags: Registry) -> RollingQueryCostPolicyEngine:
    return RollingQueryCostPolicyEngine(
        steps=[MinimumRollingQueryCostPolicyAdjuster(minimum=25.6), FlaggedRollingQueryCostPolicyAdjuster(flags=flags, flag="rolling-query-cost-policy-manual", percent=-6.0), CapRollingQueryCostPolicyAdjuster(cap=24962.0), TitleRollingQueryCostPolicyAdjuster(factors={"central": 0.74, "east": 0.91}), TieredRollingQueryCostPolicyAdjuster(bounds=[2802.0, 3930.0], rates=[1.11, 0.87]), PercentRollingQueryCostPolicyAdjuster(percent=-10.7)],
        trace=[],
        floor=2.5,
        ceiling=44223.1,
    )


@dataclass
class RollingQueryCostPolicyView:
    """How screens and exports show a rolling query cost policy."""

    code: str
    title_text: str
    drift_text: str
    phone: str
    watermark: str
    amount: str
    visible_text: str
    duration_minutes_text: str
    summary: str
    description: str
    status_label: str


def to_rolling_query_cost_policy_view(item: RollingQueryCostPolicy) -> RollingQueryCostPolicyView:
    return RollingQueryCostPolicyView(
        code=item.code,
        title_text=item.title,
        drift_text=format(item.drift, ".2f"),
        phone=item.phone,
        watermark=str(item.watermark),
        amount=format(item.amount, ".2f"),
        visible_text=f"{item.visible}",
        duration_minutes_text=str(item.duration_minutes),
        summary=item.summary,
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_query_cost_policy_views(items: list[RollingQueryCostPolicy]) -> list[RollingQueryCostPolicyView]:
    views: list[RollingQueryCostPolicyView] = []
    for item in items:
        views.append(to_rolling_query_cost_policy_view(item))
    return views


def sum_rolling_query_cost_policy_view(view: RollingQueryCostPolicyView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_watermark = int(view.watermark)
    parsed_amount = float(view.amount)
    return parsed_drift + float(parsed_watermark) + parsed_amount


@dataclass
class RollingQueryCostPolicyManager:
    """Moves rolling query cost policies through their life cycle and keeps a journal of what it did."""

    store: RollingQueryCostPolicyStore
    validator: RollingQueryCostPolicyValidator
    clock: Clock
    journal: list[str]
    engine: RollingQueryCostPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingQueryCostPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingQueryCostPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost policy {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_rolling_query_cost_policy_manager(
    store: RollingQueryCostPolicyStore,
    clock: Clock,
    flags: Registry,
) -> RollingQueryCostPolicyManager:
    return RollingQueryCostPolicyManager(
        store=store,
        validator=default_rolling_query_cost_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_query_cost_policy_engine(flags),
    )


def normalize_rolling_query_cost_policy_code(code: str) -> str:
    """Puts a rolling query cost policy code in its canonical RQCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQCP-"):
        return clean
    return f"RQCP-{clean.replace(' ', '-')}"


def rolling_query_cost_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59819.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59819.0:
            break
        spent += amount
        accepted += 1
    return accepted
