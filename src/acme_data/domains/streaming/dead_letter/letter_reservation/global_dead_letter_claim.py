"""Global dead letter claims: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalDeadLetterClaimStatus(StrEnum):
    """Where a global dead letter claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalDeadLetterClaim:
    """A global dead letter claim as the dead letter team keeps it."""

    code: str
    name: str
    expires_at: int
    description: str
    external_ref: str
    model_id: str
    attempts: int
    floor_value: float
    status: GlobalDeadLetterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterClaimStatus) -> bool:
        match self.status:
            case GlobalDeadLetterClaimStatus.OPEN:
                return next_ == GlobalDeadLetterClaimStatus.ARCHIVED
            case GlobalDeadLetterClaimStatus.IN_REVIEW:
                return next_ == GlobalDeadLetterClaimStatus.ARCHIVED
            case GlobalDeadLetterClaimStatus.RESOLVED:
                return next_ == GlobalDeadLetterClaimStatus.REOPENED or next_ == GlobalDeadLetterClaimStatus.ARCHIVED
            case GlobalDeadLetterClaimStatus.REOPENED:
                match next_:
                    case GlobalDeadLetterClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.attempts) - float(self.expires_at), 2)

    def copy(self) -> GlobalDeadLetterClaim:
        return GlobalDeadLetterClaim(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            description=self.description,
            external_ref=self.external_ref,
            model_id=self.model_id,
            attempts=self.attempts,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_dead_letter_claim(code: str, name: str) -> GlobalDeadLetterClaim:
    """Starts a global dead letter claim in status open."""
    return GlobalDeadLetterClaim(
        code=code,
        name=name,
        expires_at=0,
        description="",
        external_ref="",
        model_id="",
        attempts=0,
        floor_value=0.0,
        status=GlobalDeadLetterClaimStatus.OPEN,
    )


class GlobalDeadLetterClaimRule(Protocol):
    """A rule a global dead letter claim must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterClaim) -> list[str]: ...


@dataclass
class GlobalDeadLetterClaimRequiredExternalRefRule:
    message: str

    def check(self, item: GlobalDeadLetterClaim) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterClaimCodePrefixRule:
    prefix: str

    def check(self, item: GlobalDeadLetterClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalDeadLetterClaimRequiredNameRule:
    message: str

    def check(self, item: GlobalDeadLetterClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterClaimAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: GlobalDeadLetterClaim) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class GlobalDeadLetterClaimValidator:
    """Runs every rule of a global dead letter claim."""

    rules: list[GlobalDeadLetterClaimRule]

    def validate(self, item: GlobalDeadLetterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDeadLetterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_claim_validator() -> GlobalDeadLetterClaimValidator:
    return GlobalDeadLetterClaimValidator(
        rules=[GlobalDeadLetterClaimRequiredExternalRefRule(message="global dead letter claim needs an entry"), GlobalDeadLetterClaimCodePrefixRule(prefix="ACM"), GlobalDeadLetterClaimRequiredNameRule(message="global dead letter claim needs an entry"), GlobalDeadLetterClaimAttemptsRangeRule(min=64, max=3600)],
    )


class GlobalDeadLetterClaimStore(Protocol):
    """Keeps global dead letter claims by code."""

    def find(self, code: str) -> GlobalDeadLetterClaim | None: ...

    def save(self, item: GlobalDeadLetterClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeadLetterClaim]: ...


@dataclass
class MemoryGlobalDeadLetterClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeadLetterClaim]
    order: list[str]

    def find(self, code: str) -> GlobalDeadLetterClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeadLetterClaim) -> None:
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

    def list(self) -> list[GlobalDeadLetterClaim]:
        out: list[GlobalDeadLetterClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_dead_letter_claim_store() -> GlobalDeadLetterClaimStore:
    return MemoryGlobalDeadLetterClaimStore(items={}, order=[])


@dataclass
class CachedGlobalDeadLetterClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeadLetterClaimStore
    entries: dict[str, GlobalDeadLetterClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeadLetterClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeadLetterClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeadLetterClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeadLetterClaim]:
        return self.inner.list()


def new_cached_global_dead_letter_claim_store(
    inner: MemoryGlobalDeadLetterClaimStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeadLetterClaimStore:
    return CachedGlobalDeadLetterClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeadLetterClaimQuery:
    """Selects global dead letter claims. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeadLetterClaim) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeadLetterClaim]) -> list[GlobalDeadLetterClaim]:
        matched: list[GlobalDeadLetterClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_dead_letter_claims(
    store: GlobalDeadLetterClaimStore,
    query: GlobalDeadLetterClaimQuery,
) -> list[GlobalDeadLetterClaim]:
    return query.apply(store.list())


class GlobalDeadLetterClaimAdjuster(Protocol):
    """One step of the global dead letter claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float: ...


@dataclass
class RoundingGlobalDeadLetterClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalDeadLetterClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalDeadLetterClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalDeadLetterClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalDeadLetterClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalDeadLetterClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeadLetterClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalDeadLetterClaimEngine:
    """Runs the global dead letter claim steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalDeadLetterClaim) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalDeadLetterClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_dead_letter_claim_engine(flags: Registry) -> GlobalDeadLetterClaimEngine:
    return GlobalDeadLetterClaimEngine(
        steps=[RoundingGlobalDeadLetterClaimAdjuster(step=5.0), CapGlobalDeadLetterClaimAdjuster(cap=33403.0), PercentGlobalDeadLetterClaimAdjuster(percent=13.9), MinimumGlobalDeadLetterClaimAdjuster(minimum=47.0), FlaggedGlobalDeadLetterClaimAdjuster(flags=flags, flag="global-dead-letter-claim-rolling", percent=10.0), TieredGlobalDeadLetterClaimAdjuster(bounds=[2154.0, 2819.0, 4971.0, 9228.0], rates=[1.06, 0.98, 0.92, 0.86])],
        trace=[],
        floor=2.1,
        ceiling=98755.7,
    )


@dataclass
class GlobalDeadLetterClaimView:
    """How screens and exports show a global dead letter claim."""

    code: str
    name_text: str
    expires_at: str
    description_text: str
    external_ref: str
    model_id: str
    attempts: str
    floor_value: str
    status_label: str


def to_global_dead_letter_claim_view(item: GlobalDeadLetterClaim) -> GlobalDeadLetterClaimView:
    return GlobalDeadLetterClaimView(
        code=truncate(item.code, 40),
        name_text=truncate(item.name, 120),
        expires_at=str(item.expires_at),
        description_text=truncate(item.description, 64),
        external_ref=truncate(item.external_ref, 80),
        model_id=item.model_id,
        attempts=str(item.attempts),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_dead_letter_claim_views(items: list[GlobalDeadLetterClaim]) -> list[GlobalDeadLetterClaimView]:
    views: list[GlobalDeadLetterClaimView] = []
    for item in items:
        views.append(to_global_dead_letter_claim_view(item))
    return views


def sum_global_dead_letter_claim_view(view: GlobalDeadLetterClaimView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_expires_at) + float(parsed_attempts) + parsed_floor_value


@dataclass
class GlobalDeadLetterClaimManager:
    """Moves global dead letter claims through their life cycle and keeps a journal of what it did."""

    store: GlobalDeadLetterClaimStore
    validator: GlobalDeadLetterClaimValidator
    clock: Clock
    journal: list[str]
    engine: GlobalDeadLetterClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDeadLetterClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDeadLetterClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter claim {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_global_dead_letter_claim_manager(
    store: GlobalDeadLetterClaimStore,
    clock: Clock,
    flags: Registry,
) -> GlobalDeadLetterClaimManager:
    return GlobalDeadLetterClaimManager(
        store=store,
        validator=default_global_dead_letter_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_global_dead_letter_claim_engine(flags),
    )


def global_dead_letter_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16663.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_dead_letter_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
