"""Global domain estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalDomainEstimateStatus(StrEnum):
    """Where a global domain estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalDomainEstimate:
    """One global domain estimate, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    row_count: int
    external_ref: str
    attributes: dict[str, str]
    checksum: str
    status: GlobalDomainEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDomainEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalDomainEstimateStatus) -> bool:
        match self.status:
            case GlobalDomainEstimateStatus.DRAFT:
                match next_:
                    case GlobalDomainEstimateStatus.SUSPENDED:
                        return True
                return False
            case GlobalDomainEstimateStatus.PENDING:
                return next_ == GlobalDomainEstimateStatus.ACTIVE
            case GlobalDomainEstimateStatus.ACTIVE:
                return next_ == GlobalDomainEstimateStatus.SUSPENDED or next_ == GlobalDomainEstimateStatus.CLOSED
            case GlobalDomainEstimateStatus.SUSPENDED:
                match next_:
                    case GlobalDomainEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDomainEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global domain estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> GlobalDomainEstimate:
        return GlobalDomainEstimate(
            code=self.code,
            name=self.name,
            locale=self.locale,
            row_count=self.row_count,
            external_ref=self.external_ref,
            attributes=self.attributes,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_domain_estimate(code: str, name: str) -> GlobalDomainEstimate:
    """Starts a global domain estimate in status draft."""
    return GlobalDomainEstimate(
        code=code,
        name=name,
        locale="",
        row_count=0,
        external_ref="",
        attributes={},
        checksum="",
        status=GlobalDomainEstimateStatus.DRAFT,
    )


class GlobalDomainEstimateRule(Protocol):
    """A rule a global domain estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDomainEstimate) -> list[str]: ...


@dataclass
class GlobalDomainEstimateRequiredLocaleRule:
    message: str

    def check(self, item: GlobalDomainEstimate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDomainEstimateRequiredCodeRule:
    message: str

    def check(self, item: GlobalDomainEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDomainEstimateCodePrefixRule:
    prefix: str

    def check(self, item: GlobalDomainEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalDomainEstimateRequiredExternalRefRule:
    message: str

    def check(self, item: GlobalDomainEstimate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDomainEstimateLocaleLengthRule:
    max_length: int

    def check(self, item: GlobalDomainEstimate) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDomainEstimateValidator:
    """Runs every rule of a global domain estimate."""

    rules: list[GlobalDomainEstimateRule]

    def validate(self, item: GlobalDomainEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDomainEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDomainEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_domain_estimate_validator() -> GlobalDomainEstimateValidator:
    return GlobalDomainEstimateValidator(
        rules=[GlobalDomainEstimateRequiredLocaleRule(message="global domain estimate needs a value"), GlobalDomainEstimateRequiredCodeRule(message="global domain estimate needs a value"), GlobalDomainEstimateCodePrefixRule(prefix="ACM"), GlobalDomainEstimateRequiredExternalRefRule(message="global domain estimate needs a value"), GlobalDomainEstimateLocaleLengthRule(max_length=3600)],
    )


class GlobalDomainEstimateStore(Protocol):
    """Keeps global domain estimates by code."""

    def find(self, code: str) -> GlobalDomainEstimate | None: ...

    def save(self, item: GlobalDomainEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDomainEstimate]: ...


@dataclass
class MemoryGlobalDomainEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDomainEstimate]
    order: list[str]

    def find(self, code: str) -> GlobalDomainEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDomainEstimate) -> None:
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

    def list(self) -> list[GlobalDomainEstimate]:
        out: list[GlobalDomainEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_domain_estimate_store() -> GlobalDomainEstimateStore:
    return MemoryGlobalDomainEstimateStore(items={}, order=[])


@dataclass
class CachedGlobalDomainEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDomainEstimateStore
    entries: dict[str, GlobalDomainEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDomainEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDomainEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDomainEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDomainEstimate]:
        return self.inner.list()


def new_cached_global_domain_estimate_store(
    inner: MemoryGlobalDomainEstimateStore,
    ttl: int,
    clock: Clock,
) -> GlobalDomainEstimateStore:
    return CachedGlobalDomainEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDomainEstimateQuery:
    """Selects global domain estimates. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDomainEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDomainEstimate]) -> list[GlobalDomainEstimate]:
        matched: list[GlobalDomainEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_domain_estimates(
    store: GlobalDomainEstimateStore,
    query: GlobalDomainEstimateQuery,
) -> list[GlobalDomainEstimate]:
    return query.apply(store.list())


class GlobalDomainEstimateStep(Protocol):
    """One step of the global domain estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDomainEstimate, value: float) -> float: ...


@dataclass
class CapGlobalDomainEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalDomainEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalDomainEstimateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: GlobalDomainEstimate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class FlaggedGlobalDomainEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDomainEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalDomainEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalDomainEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleGlobalDomainEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalDomainEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalDomainEstimateEngine:
    """Runs the global domain estimate steps in order and keeps a trace of each."""

    steps: list[GlobalDomainEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalDomainEstimate) -> float:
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

    def evaluate_all(self, items: list[GlobalDomainEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_domain_estimate_engine(flags: Registry) -> GlobalDomainEstimateEngine:
    return GlobalDomainEstimateEngine(
        steps=[CapGlobalDomainEstimateAdjuster(cap=21200.0), GlobalDomainEstimateRowCountOffsetAdjuster(weight=1.62), FlaggedGlobalDomainEstimateAdjuster(flags=flags, flag="global-domain-estimate-default", percent=-4.7), PercentGlobalDomainEstimateAdjuster(percent=18.6), LocaleGlobalDomainEstimateAdjuster(factors={"west": 1.05, "retail": 1.24, "south": 1.2})],
        trace=[],
        floor=3.6,
        ceiling=10665.9,
    )


@dataclass
class GlobalDomainEstimateManager:
    """Moves global domain estimates through their life cycle and keeps a journal of what it did."""

    store: GlobalDomainEstimateStore
    validator: GlobalDomainEstimateValidator
    clock: Clock
    journal: list[str]
    engine: GlobalDomainEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDomainEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDomainEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global domain estimate {code} not found")
        result = self.engine.run(item)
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


def new_global_domain_estimate_manager(
    store: GlobalDomainEstimateStore,
    clock: Clock,
    flags: Registry,
) -> GlobalDomainEstimateManager:
    return GlobalDomainEstimateManager(
        store=store,
        validator=default_global_domain_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_global_domain_estimate_engine(flags),
    )


def global_domain_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97755.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97755.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_domain_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_domain_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
