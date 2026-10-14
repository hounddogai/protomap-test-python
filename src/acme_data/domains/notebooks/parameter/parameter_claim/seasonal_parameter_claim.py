"""Seasonal parameter claims: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalParameterClaimStatus(StrEnum):
    """Where a seasonal parameter claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalParameterClaim:
    """A seasonal parameter claim as the parameter team keeps it."""

    code: str
    name: str
    starts_at: int
    quantity: int
    unit: str
    revision: int
    row_count: int
    currency: str
    owner_id: str
    contact_email: str
    status: SeasonalParameterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalParameterClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalParameterClaimStatus) -> bool:
        match self.status:
            case SeasonalParameterClaimStatus.NEW:
                return next_ == SeasonalParameterClaimStatus.QUEUED or next_ == SeasonalParameterClaimStatus.DONE
            case SeasonalParameterClaimStatus.QUEUED:
                match next_:
                    case SeasonalParameterClaimStatus.RUNNING | SeasonalParameterClaimStatus.DONE:
                        return True
                return False
            case SeasonalParameterClaimStatus.RUNNING:
                return next_ == SeasonalParameterClaimStatus.DONE or next_ == SeasonalParameterClaimStatus.FAILED
            case SeasonalParameterClaimStatus.DONE:
                match next_:
                    case SeasonalParameterClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalParameterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal parameter claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.row_count) - float(self.quantity), 2)

    def copy(self) -> SeasonalParameterClaim:
        return SeasonalParameterClaim(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            quantity=self.quantity,
            unit=self.unit,
            revision=self.revision,
            row_count=self.row_count,
            currency=self.currency,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_parameter_claim(code: str, name: str) -> SeasonalParameterClaim:
    """Starts a seasonal parameter claim in status new."""
    return SeasonalParameterClaim(
        code=code,
        name=name,
        starts_at=0,
        quantity=0,
        unit="",
        revision=0,
        row_count=0,
        currency="",
        owner_id="",
        contact_email="",
        status=SeasonalParameterClaimStatus.NEW,
    )


class SeasonalParameterClaimRule(Protocol):
    """A rule a seasonal parameter claim must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalParameterClaim) -> list[str]: ...


@dataclass
class SeasonalParameterClaimRequiredNameRule:
    message: str

    def check(self, item: SeasonalParameterClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalParameterClaimCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalParameterClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalParameterClaimRequiredCodeRule:
    message: str

    def check(self, item: SeasonalParameterClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalParameterClaimNameLengthRule:
    max_length: int

    def check(self, item: SeasonalParameterClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalParameterClaimRequiredUnitRule:
    message: str

    def check(self, item: SeasonalParameterClaim) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalParameterClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalParameterClaim) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class SeasonalParameterClaimValidator:
    """Runs every rule of a seasonal parameter claim."""

    rules: list[SeasonalParameterClaimRule]

    def validate(self, item: SeasonalParameterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalParameterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalParameterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_parameter_claim_validator() -> SeasonalParameterClaimValidator:
    return SeasonalParameterClaimValidator(
        rules=[SeasonalParameterClaimRequiredNameRule(message="seasonal parameter claim needs an entry"), SeasonalParameterClaimCodePrefixRule(prefix="Q"), SeasonalParameterClaimRequiredCodeRule(message="seasonal parameter claim needs an entry"), SeasonalParameterClaimNameLengthRule(max_length=1000), SeasonalParameterClaimRequiredUnitRule(message="seasonal parameter claim needs an entry"), SeasonalParameterClaimRowCountRangeRule(min=64, max=80)],
    )


class SeasonalParameterClaimStore(Protocol):
    """Keeps seasonal parameter claims by code."""

    def find(self, code: str) -> SeasonalParameterClaim | None: ...

    def save(self, item: SeasonalParameterClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalParameterClaim]: ...


@dataclass
class MemorySeasonalParameterClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalParameterClaim]
    order: list[str]

    def find(self, code: str) -> SeasonalParameterClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalParameterClaim) -> None:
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

    def list(self) -> list[SeasonalParameterClaim]:
        out: list[SeasonalParameterClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_parameter_claim_store() -> SeasonalParameterClaimStore:
    return MemorySeasonalParameterClaimStore(items={}, order=[])


@dataclass
class CachedSeasonalParameterClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalParameterClaimStore
    entries: dict[str, SeasonalParameterClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalParameterClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalParameterClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalParameterClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalParameterClaim]:
        return self.inner.list()


def new_cached_seasonal_parameter_claim_store(
    inner: MemorySeasonalParameterClaimStore,
    ttl: int,
    clock: Clock,
) -> SeasonalParameterClaimStore:
    return CachedSeasonalParameterClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalParameterClaimQuery:
    """Selects seasonal parameter claims. Empty fields match all."""

    unit: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalParameterClaim) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalParameterClaim]) -> list[SeasonalParameterClaim]:
        matched: list[SeasonalParameterClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_parameter_claims(
    store: SeasonalParameterClaimStore,
    query: SeasonalParameterClaimQuery,
) -> list[SeasonalParameterClaim]:
    return query.apply(store.list())


class SeasonalParameterClaimFactor(Protocol):
    """One step of the seasonal parameter claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalParameterClaim, value: float) -> float: ...


@dataclass
class RoundingSeasonalParameterClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalParameterClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalParameterClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalParameterClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalParameterClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalParameterClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalParameterClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalParameterClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalParameterClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalParameterClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalParameterClaimEngine:
    """Runs the seasonal parameter claim steps in order and keeps a trace of each."""

    steps: list[SeasonalParameterClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalParameterClaim) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalParameterClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_parameter_claim_engine(flags: Registry) -> SeasonalParameterClaimEngine:
    return SeasonalParameterClaimEngine(
        steps=[RoundingSeasonalParameterClaimAdjuster(step=0.05), MinimumSeasonalParameterClaimAdjuster(minimum=44.2), TieredSeasonalParameterClaimAdjuster(bounds=[388.0, 1129.0], rates=[1.17, 0.95]), PercentSeasonalParameterClaimAdjuster(percent=5.5), FlaggedSeasonalParameterClaimAdjuster(flags=flags, flag="seasonal-parameter-claim-default", percent=7.0)],
        trace=[],
        floor=1.8,
        ceiling=74312.8,
    )


@dataclass
class SeasonalParameterClaimView:
    """How screens and exports show a seasonal parameter claim."""

    code: str
    name: str
    starts_at_text: str
    quantity: str
    unit: str
    revision_text: str
    row_count: str
    currency: str
    owner_id_text: str
    contact_email_text: str
    status_label: str


def to_seasonal_parameter_claim_view(item: SeasonalParameterClaim) -> SeasonalParameterClaimView:
    return SeasonalParameterClaimView(
        code=item.code,
        name=item.name,
        starts_at_text=str(item.starts_at),
        quantity=str(item.quantity),
        unit=item.unit,
        revision_text=str(item.revision),
        row_count=str(item.row_count),
        currency=item.currency,
        owner_id_text=item.owner_id,
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_parameter_claim_views(items: list[SeasonalParameterClaim]) -> list[SeasonalParameterClaimView]:
    views: list[SeasonalParameterClaimView] = []
    for item in items:
        views.append(to_seasonal_parameter_claim_view(item))
    return views


def sum_seasonal_parameter_claim_view(view: SeasonalParameterClaimView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_quantity = int(view.quantity)
    parsed_revision = int(view.revision_text)
    return float(parsed_starts_at) + float(parsed_quantity) + float(parsed_revision)


@dataclass
class SeasonalParameterClaimCoordinator:
    """Moves seasonal parameter claims through their life cycle and keeps a journal of what it did."""

    store: SeasonalParameterClaimStore
    validator: SeasonalParameterClaimValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalParameterClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalParameterClaimStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalParameterClaimStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter claim {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_parameter_claim_coordinator(
    store: SeasonalParameterClaimStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalParameterClaimCoordinator:
    return SeasonalParameterClaimCoordinator(
        store=store,
        validator=default_seasonal_parameter_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_parameter_claim_engine(flags),
    )


def merge_seasonal_parameter_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_parameter_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41426.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41426.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_parameter_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
