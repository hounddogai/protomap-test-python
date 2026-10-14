"""Access request estimates: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class AccessRequestEstimateStatus(StrEnum):
    """Where a access request estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AccessRequestEstimate:
    """One access request estimate, with what the planners need to act on it."""

    code: str
    name: str
    maximum: float
    created_at: int
    budget: float
    drift: float
    version: int
    ratio: float
    status: AccessRequestEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestEstimateStatus) -> bool:
        match self.status:
            case AccessRequestEstimateStatus.REQUESTED:
                match next_:
                    case AccessRequestEstimateStatus.GRANTED | AccessRequestEstimateStatus.REVOKED:
                        return True
                return False
            case AccessRequestEstimateStatus.GRANTED:
                return next_ == AccessRequestEstimateStatus.REVOKED or next_ == AccessRequestEstimateStatus.EXPIRED
            case AccessRequestEstimateStatus.REVOKED:
                match next_:
                    case AccessRequestEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'access request estimate'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.version) * self.budget, 2)

    def copy(self) -> AccessRequestEstimate:
        return AccessRequestEstimate(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            created_at=self.created_at,
            budget=self.budget,
            drift=self.drift,
            version=self.version,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_access_request_estimate(code: str, name: str) -> AccessRequestEstimate:
    """Starts a access request estimate in status requested."""
    return AccessRequestEstimate(
        code=code,
        name=name,
        maximum=0.0,
        created_at=0,
        budget=0.0,
        drift=0.0,
        version=0,
        ratio=0.0,
        status=AccessRequestEstimateStatus.REQUESTED,
    )


class AccessRequestEstimateRule(Protocol):
    """A rule a access request estimate must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestEstimate) -> list[str]: ...


@dataclass
class AccessRequestEstimateBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestEstimate) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestEstimateCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestEstimateNameLengthRule:
    max_length: int

    def check(self, item: AccessRequestEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestEstimateRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestEstimateCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestEstimateMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestEstimate) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestEstimateValidator:
    """Runs every rule of a access request estimate."""

    rules: list[AccessRequestEstimateRule]

    def validate(self, item: AccessRequestEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_estimate_validator() -> AccessRequestEstimateValidator:
    return AccessRequestEstimateValidator(
        rules=[AccessRequestEstimateBudgetRangeRule(min=7.9, max=4609.5), AccessRequestEstimateCodePrefixRule(prefix="OPS"), AccessRequestEstimateNameLengthRule(max_length=1000), AccessRequestEstimateRequiredCodeRule(message="access request estimate needs an entry"), AccessRequestEstimateCodeLengthRule(max_length=3600), AccessRequestEstimateMaximumRangeRule(min=8.4, max=4269.4)],
    )


class AccessRequestEstimateStore(Protocol):
    """Keeps access request estimates by code."""

    def find(self, code: str) -> AccessRequestEstimate | None: ...

    def save(self, item: AccessRequestEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestEstimate]: ...


@dataclass
class MemoryAccessRequestEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestEstimate]
    order: list[str]

    def find(self, code: str) -> AccessRequestEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestEstimate) -> None:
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

    def list(self) -> list[AccessRequestEstimate]:
        out: list[AccessRequestEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_estimate_store() -> AccessRequestEstimateStore:
    return MemoryAccessRequestEstimateStore(items={}, order=[])


@dataclass
class CachedAccessRequestEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestEstimateStore
    entries: dict[str, AccessRequestEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestEstimate]:
        return self.inner.list()


def new_cached_access_request_estimate_store(
    inner: MemoryAccessRequestEstimateStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestEstimateStore:
    return CachedAccessRequestEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestEstimateQuery:
    """Selects access request estimates. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestEstimate]) -> list[AccessRequestEstimate]:
        matched: list[AccessRequestEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_estimates(
    store: AccessRequestEstimateStore,
    query: AccessRequestEstimateQuery,
) -> list[AccessRequestEstimate]:
    return query.apply(store.list())


def normalize_access_request_estimate_code(code: str) -> str:
    """Puts a access request estimate code in its canonical ARE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARE-"):
        return clean
    return f"ARE-{clean.replace(' ', '-')}"


def access_request_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_access_request_estimate(score: float) -> str:
    """Names the band a access request estimate score falls in."""
    if score < 9.5:
        return "medium"
    if score < 18.3:
        return "elevated"
    if score < 34.1:
        return "low"
    return "watch"
