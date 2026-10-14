"""Global query cost policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalQueryCostPolicyStatus(StrEnum):
    """Where a global query cost policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalQueryCostPolicy:
    """A global query cost policy. Its code is unique within a tenant."""

    code: str
    title: str
    tags: list[str]
    ratio: float
    category: str
    owner_id: str
    job_id: str
    status: GlobalQueryCostPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryCostPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryCostPolicyStatus) -> bool:
        match self.status:
            case GlobalQueryCostPolicyStatus.REQUESTED:
                match next_:
                    case GlobalQueryCostPolicyStatus.REVOKED:
                        return True
                return False
            case GlobalQueryCostPolicyStatus.GRANTED:
                match next_:
                    case GlobalQueryCostPolicyStatus.REVOKED | GlobalQueryCostPolicyStatus.EXPIRED:
                        return True
                return False
            case GlobalQueryCostPolicyStatus.REVOKED:
                match next_:
                    case GlobalQueryCostPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryCostPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query cost policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> GlobalQueryCostPolicy:
        return GlobalQueryCostPolicy(
            code=self.code,
            title=self.title,
            tags=self.tags,
            ratio=self.ratio,
            category=self.category,
            owner_id=self.owner_id,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_query_cost_policy(code: str, title: str) -> GlobalQueryCostPolicy:
    """Starts a global query cost policy in status requested."""
    return GlobalQueryCostPolicy(
        code=code,
        title=title,
        tags=[],
        ratio=0.0,
        category="",
        owner_id="",
        job_id="",
        status=GlobalQueryCostPolicyStatus.REQUESTED,
    )


class GlobalQueryCostPolicyRule(Protocol):
    """A rule a global query cost policy must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryCostPolicy) -> list[str]: ...


@dataclass
class GlobalQueryCostPolicyTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalQueryCostPolicy) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalQueryCostPolicyRequiredCodeRule:
    message: str

    def check(self, item: GlobalQueryCostPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryCostPolicyOwnerIdLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostPolicy) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostPolicyTitleLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostPolicyRequiredOwnerIdRule:
    message: str

    def check(self, item: GlobalQueryCostPolicy) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQueryCostPolicyCodePrefixRule:
    prefix: str

    def check(self, item: GlobalQueryCostPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalQueryCostPolicyValidator:
    """Runs every rule of a global query cost policy."""

    rules: list[GlobalQueryCostPolicyRule]

    def validate(self, item: GlobalQueryCostPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalQueryCostPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryCostPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_cost_policy_validator() -> GlobalQueryCostPolicyValidator:
    return GlobalQueryCostPolicyValidator(
        rules=[GlobalQueryCostPolicyTagsLimitRule(max_count=16, banned=[]), GlobalQueryCostPolicyRequiredCodeRule(message="global query cost policy needs this field"), GlobalQueryCostPolicyOwnerIdLengthRule(max_length=86400), GlobalQueryCostPolicyTitleLengthRule(max_length=255), GlobalQueryCostPolicyRequiredOwnerIdRule(message="global query cost policy needs an entry"), GlobalQueryCostPolicyCodePrefixRule(prefix="OPS")],
    )


class GlobalQueryCostPolicyStore(Protocol):
    """Keeps global query cost policies by code."""

    def find(self, code: str) -> GlobalQueryCostPolicy | None: ...

    def save(self, item: GlobalQueryCostPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryCostPolicy]: ...


@dataclass
class MemoryGlobalQueryCostPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryCostPolicy]
    order: list[str]

    def find(self, code: str) -> GlobalQueryCostPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryCostPolicy) -> None:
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

    def list(self) -> list[GlobalQueryCostPolicy]:
        out: list[GlobalQueryCostPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_cost_policy_store() -> GlobalQueryCostPolicyStore:
    return MemoryGlobalQueryCostPolicyStore(items={}, order=[])


@dataclass
class CachedGlobalQueryCostPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryCostPolicyStore
    entries: dict[str, GlobalQueryCostPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryCostPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryCostPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryCostPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryCostPolicy]:
        return self.inner.list()


def new_cached_global_query_cost_policy_store(
    inner: MemoryGlobalQueryCostPolicyStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryCostPolicyStore:
    return CachedGlobalQueryCostPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryCostPolicyQuery:
    """Selects global query cost policies. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryCostPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryCostPolicy]) -> list[GlobalQueryCostPolicy]:
        matched: list[GlobalQueryCostPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_cost_policies(
    store: GlobalQueryCostPolicyStore,
    query: GlobalQueryCostPolicyQuery,
) -> list[GlobalQueryCostPolicy]:
    return query.apply(store.list())


class GlobalQueryCostPolicyStep(Protocol):
    """One step of the global query cost policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryCostPolicy, value: float) -> float: ...


@dataclass
class CapGlobalQueryCostPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQueryCostPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalQueryCostPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQueryCostPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalQueryCostPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryCostPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalQueryCostPolicyEngine:
    """Runs the global query cost policy steps in order and keeps a trace of each."""

    steps: list[GlobalQueryCostPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalQueryCostPolicy) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalQueryCostPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_query_cost_policy_engine(flags: Registry) -> GlobalQueryCostPolicyEngine:
    return GlobalQueryCostPolicyEngine(
        steps=[CapGlobalQueryCostPolicyAdjuster(cap=32943.0), FlaggedGlobalQueryCostPolicyAdjuster(flags=flags, flag="global-query-cost-policy-primary", percent=-9.4), RoundingGlobalQueryCostPolicyAdjuster(step=0.25)],
        trace=[],
        floor=5.0,
        ceiling=63503.4,
    )


@dataclass
class GlobalQueryCostPolicyService:
    """Moves global query cost policies through their life cycle and keeps a journal of what it did."""

    store: GlobalQueryCostPolicyStore
    validator: GlobalQueryCostPolicyValidator
    clock: Clock
    journal: list[str]
    engine: GlobalQueryCostPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query cost policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalQueryCostPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query cost policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalQueryCostPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global query cost policy {code} not found")
        result = self.engine.price(item)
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


def new_global_query_cost_policy_service(
    store: GlobalQueryCostPolicyStore,
    clock: Clock,
    flags: Registry,
) -> GlobalQueryCostPolicyService:
    return GlobalQueryCostPolicyService(
        store=store,
        validator=default_global_query_cost_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_global_query_cost_policy_engine(flags),
    )


def global_query_cost_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_query_cost_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_query_cost_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
