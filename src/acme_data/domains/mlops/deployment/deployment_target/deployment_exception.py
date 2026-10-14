"""Deployment exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentExceptionStatus(StrEnum):
    """Where a deployment exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentException:
    """A deployment exception as the deployment team keeps it."""

    code: str
    name: str
    dataset_id: str
    country: str
    visible: bool
    contact_email: str
    segment: str
    quantity: int
    status: DeploymentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentExceptionStatus) -> bool:
        match self.status:
            case DeploymentExceptionStatus.PLANNED:
                return next_ == DeploymentExceptionStatus.COMPLETED
            case DeploymentExceptionStatus.SCHEDULED:
                return next_ == DeploymentExceptionStatus.IN_PROGRESS or next_ == DeploymentExceptionStatus.COMPLETED
            case DeploymentExceptionStatus.IN_PROGRESS:
                match next_:
                    case DeploymentExceptionStatus.COMPLETED | DeploymentExceptionStatus.CANCELLED:
                        return True
                return False
            case DeploymentExceptionStatus.COMPLETED:
                return next_ == DeploymentExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DeploymentException:
        return DeploymentException(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            country=self.country,
            visible=self.visible,
            contact_email=self.contact_email,
            segment=self.segment,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_deployment_exception(code: str, name: str) -> DeploymentException:
    """Starts a deployment exception in status planned."""
    return DeploymentException(
        code=code,
        name=name,
        dataset_id="",
        country="",
        visible=False,
        contact_email="",
        segment="",
        quantity=0,
        status=DeploymentExceptionStatus.PLANNED,
    )


class DeploymentExceptionRule(Protocol):
    """A rule a deployment exception must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentException) -> list[str]: ...


@dataclass
class DeploymentExceptionVisibleGuardRule:
    limit: int

    def check(self, item: DeploymentException) -> list[str]:
        if item.visible and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while visible"]
        return []


@dataclass
class DeploymentExceptionQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentException) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class DeploymentExceptionCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentExceptionRequiredDatasetIdRule:
    message: str

    def check(self, item: DeploymentException) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentExceptionValidator:
    """Runs every rule of a deployment exception."""

    rules: list[DeploymentExceptionRule]

    def validate(self, item: DeploymentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_exception_validator() -> DeploymentExceptionValidator:
    return DeploymentExceptionValidator(
        rules=[DeploymentExceptionVisibleGuardRule(limit=120), DeploymentExceptionQuantityRangeRule(min=16, max=1000), DeploymentExceptionCodeLengthRule(max_length=1000), DeploymentExceptionRequiredDatasetIdRule(message="deployment exception needs this field")],
    )


class DeploymentExceptionStore(Protocol):
    """Keeps deployment exceptions by code."""

    def find(self, code: str) -> DeploymentException | None: ...

    def save(self, item: DeploymentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentException]: ...


@dataclass
class MemoryDeploymentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentException]
    order: list[str]

    def find(self, code: str) -> DeploymentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentException) -> None:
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

    def list(self) -> list[DeploymentException]:
        out: list[DeploymentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_exception_store() -> DeploymentExceptionStore:
    return MemoryDeploymentExceptionStore(items={}, order=[])


@dataclass
class CachedDeploymentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentExceptionStore
    entries: dict[str, DeploymentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentException]:
        return self.inner.list()


def new_cached_deployment_exception_store(
    inner: MemoryDeploymentExceptionStore,
    ttl: int,
    clock: Clock,
) -> DeploymentExceptionStore:
    return CachedDeploymentExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentExceptionQuery:
    """Selects deployment exceptions. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentException]) -> list[DeploymentException]:
        matched: list[DeploymentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_exceptions(
    store: DeploymentExceptionStore,
    query: DeploymentExceptionQuery,
) -> list[DeploymentException]:
    return query.apply(store.list())


class DeploymentExceptionAdjuster(Protocol):
    """One step of the deployment exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentException, value: float) -> float: ...


@dataclass
class FlaggedDeploymentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentExceptionQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: DeploymentException, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentDeploymentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeploymentExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentExceptionEngine:
    """Runs the deployment exception steps in order and keeps a trace of each."""

    steps: list[DeploymentExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentException) -> float:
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

    def evaluate_all(self, items: list[DeploymentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_exception_engine(flags: Registry) -> DeploymentExceptionEngine:
    return DeploymentExceptionEngine(
        steps=[FlaggedDeploymentExceptionAdjuster(flags=flags, flag="deployment-exception-weighted", percent=-1.1), DeploymentExceptionQuantityOffsetAdjuster(weight=0.53), PercentDeploymentExceptionAdjuster(percent=-19.5), TieredDeploymentExceptionAdjuster(bounds=[3598.0, 8763.0], rates=[1.05, 0.85]), CapDeploymentExceptionAdjuster(cap=42445.0)],
        trace=[],
        floor=4.0,
        ceiling=12255.7,
    )


@dataclass
class DeploymentExceptionDesk:
    """Moves deployment exceptions through their life cycle and keeps a journal of what it did."""

    store: DeploymentExceptionStore
    validator: DeploymentExceptionValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment exception {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_deployment_exception_desk(
    store: DeploymentExceptionStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentExceptionDesk:
    return DeploymentExceptionDesk(
        store=store,
        validator=default_deployment_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_exception_engine(flags),
    )


def normalize_deployment_exception_code(code: str) -> str:
    """Puts a deployment exception code in its canonical DE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DE-"):
        return clean
    return f"DE-{clean.replace(' ', '-')}"


def merge_deployment_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
