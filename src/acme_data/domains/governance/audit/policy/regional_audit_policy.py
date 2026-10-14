"""Regional audit policies: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.group.access_request_checkpoint import (
    access_request_checkpoint_weight,
)
from acme_data.domains.governance.access_request.group.access_request_notice import AccessRequestNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalAuditPolicyStatus(StrEnum):
    """Where a regional audit policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalAuditPolicy:
    """The record of a regional audit policy and its current status."""

    code: str
    name: str
    pinned: bool
    window_days: int
    external_ref: str
    status: RegionalAuditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAuditPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalAuditPolicyStatus) -> bool:
        match self.status:
            case RegionalAuditPolicyStatus.NEW:
                match next_:
                    case RegionalAuditPolicyStatus.QUEUED:
                        return True
                return False
            case RegionalAuditPolicyStatus.QUEUED:
                return next_ == RegionalAuditPolicyStatus.DONE
            case RegionalAuditPolicyStatus.RUNNING:
                return next_ == RegionalAuditPolicyStatus.DONE or next_ == RegionalAuditPolicyStatus.FAILED
            case RegionalAuditPolicyStatus.DONE:
                match next_:
                    case RegionalAuditPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalAuditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional audit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> RegionalAuditPolicy:
        return RegionalAuditPolicy(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            window_days=self.window_days,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_audit_policy(code: str, name: str) -> RegionalAuditPolicy:
    """Starts a regional audit policy in status new."""
    return RegionalAuditPolicy(
        code=code,
        name=name,
        pinned=False,
        window_days=0,
        external_ref="",
        status=RegionalAuditPolicyStatus.NEW,
    )


class RegionalAuditPolicyRule(Protocol):
    """A rule a regional audit policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAuditPolicy) -> list[str]: ...


@dataclass
class RegionalAuditPolicyRequiredCodeRule:
    message: str

    def check(self, item: RegionalAuditPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAuditPolicyWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalAuditPolicy) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RegionalAuditPolicyPinnedGuardRule:
    limit: int

    def check(self, item: RegionalAuditPolicy) -> list[str]:
        if item.pinned and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RegionalAuditPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalAuditPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class RegionalAuditPolicyValidator:
    """Runs every rule of a regional audit policy."""

    rules: list[RegionalAuditPolicyRule]

    def validate(self, item: RegionalAuditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalAuditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAuditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_audit_policy_validator() -> RegionalAuditPolicyValidator:
    return RegionalAuditPolicyValidator(
        rules=[RegionalAuditPolicyRequiredCodeRule(message="regional audit policy needs an entry"), RegionalAuditPolicyWindowDaysRangeRule(min=16, max=80), RegionalAuditPolicyPinnedGuardRule(limit=120), RegionalAuditPolicyAllowedCodeRule(allowed=["regional", "capped"])],
    )


class RegionalAuditPolicyStore(Protocol):
    """Keeps regional audit policies by code."""

    def find(self, code: str) -> RegionalAuditPolicy | None: ...

    def save(self, item: RegionalAuditPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAuditPolicy]: ...


@dataclass
class MemoryRegionalAuditPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAuditPolicy]
    order: list[str]

    def find(self, code: str) -> RegionalAuditPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAuditPolicy) -> None:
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

    def list(self) -> list[RegionalAuditPolicy]:
        out: list[RegionalAuditPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_audit_policy_store() -> RegionalAuditPolicyStore:
    return MemoryRegionalAuditPolicyStore(items={}, order=[])


@dataclass
class CachedRegionalAuditPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAuditPolicyStore
    entries: dict[str, RegionalAuditPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAuditPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAuditPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAuditPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAuditPolicy]:
        return self.inner.list()


def new_cached_regional_audit_policy_store(
    inner: MemoryRegionalAuditPolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalAuditPolicyStore:
    return CachedRegionalAuditPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAuditPolicyQuery:
    """Selects regional audit policies. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAuditPolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAuditPolicy]) -> list[RegionalAuditPolicy]:
        matched: list[RegionalAuditPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_audit_policies(
    store: RegionalAuditPolicyStore,
    query: RegionalAuditPolicyQuery,
) -> list[RegionalAuditPolicy]:
    return query.apply(store.list())


class RegionalAuditPolicyFactor(Protocol):
    """One step of the regional audit policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAuditPolicy, value: float) -> float: ...


@dataclass
class TieredRegionalAuditPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalAuditPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalAuditPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAuditPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalAuditPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalAuditPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalAuditPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalAuditPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRegionalAuditPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalAuditPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalAuditPolicyEngine:
    """Runs the regional audit policy steps in order and keeps a trace of each."""

    steps: list[RegionalAuditPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalAuditPolicy) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalAuditPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_audit_policy_engine(flags: Registry) -> RegionalAuditPolicyEngine:
    return RegionalAuditPolicyEngine(
        steps=[TieredRegionalAuditPolicyAdjuster(bounds=[2282.0, 7364.0, 9832.0], rates=[1.19, 1.14, 0.83]), RoundingRegionalAuditPolicyAdjuster(step=1.0), FlaggedRegionalAuditPolicyAdjuster(flags=flags, flag="regional-audit-policy-adaptive", percent=-3.0), CapRegionalAuditPolicyAdjuster(cap=33056.0), NameRegionalAuditPolicyAdjuster(factors={"south": 1.28, "retail": 1.23})],
        trace=[],
        floor=4.7,
        ceiling=27311.8,
    )


@dataclass
class RegionalAuditPolicyView:
    """How screens and exports show a regional audit policy."""

    code: str
    name: str
    pinned_text: str
    window_days: str
    external_ref: str
    status_label: str


def to_regional_audit_policy_view(item: RegionalAuditPolicy) -> RegionalAuditPolicyView:
    return RegionalAuditPolicyView(
        code=truncate(item.code, 120),
        name=item.name,
        pinned_text=f"{item.pinned}",
        window_days=str(item.window_days),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_regional_audit_policy_views(items: list[RegionalAuditPolicy]) -> list[RegionalAuditPolicyView]:
    views: list[RegionalAuditPolicyView] = []
    for item in items:
        views.append(to_regional_audit_policy_view(item))
    return views


def sum_regional_audit_policy_view(view: RegionalAuditPolicyView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


def regional_audit_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_audit_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-audit-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_access_request_notices_for_policy(items: list[AccessRequestNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_regional_audit_policies_from_notice(items: list[AccessRequestNotice]) -> list[RegionalAuditPolicy]:
    out: list[RegionalAuditPolicy] = []
    for item in items:
        derived = new_regional_audit_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_regional_audit_policy(item: RegionalAuditPolicy) -> float:
    return access_request_checkpoint_weight(6, True)
