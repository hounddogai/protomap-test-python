"""Scheduled certification agreements: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledCertificationAgreementStatus(StrEnum):
    """Where a scheduled certification agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledCertificationAgreement:
    """One scheduled certification agreement, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    maximum: float
    checksum: str
    owner_id: str
    status: ScheduledCertificationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCertificationAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCertificationAgreementStatus) -> bool:
        match self.status:
            case ScheduledCertificationAgreementStatus.DRAFT:
                match next_:
                    case ScheduledCertificationAgreementStatus.CLOSED:
                        return True
                return False
            case ScheduledCertificationAgreementStatus.PENDING:
                match next_:
                    case ScheduledCertificationAgreementStatus.ACTIVE | ScheduledCertificationAgreementStatus.CLOSED:
                        return True
                return False
            case ScheduledCertificationAgreementStatus.ACTIVE:
                match next_:
                    case ScheduledCertificationAgreementStatus.SUSPENDED | ScheduledCertificationAgreementStatus.CLOSED:
                        return True
                return False
            case ScheduledCertificationAgreementStatus.SUSPENDED:
                return next_ == ScheduledCertificationAgreementStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledCertificationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled certification agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> ScheduledCertificationAgreement:
        return ScheduledCertificationAgreement(
            code=self.code,
            label=self.label,
            unit=self.unit,
            maximum=self.maximum,
            checksum=self.checksum,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_certification_agreement(code: str, label: str) -> ScheduledCertificationAgreement:
    """Starts a scheduled certification agreement in status draft."""
    return ScheduledCertificationAgreement(
        code=code,
        label=label,
        unit="",
        maximum=0.0,
        checksum="",
        owner_id="",
        status=ScheduledCertificationAgreementStatus.DRAFT,
    )


class ScheduledCertificationAgreementRule(Protocol):
    """A rule a scheduled certification agreement must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCertificationAgreement) -> list[str]: ...


@dataclass
class ScheduledCertificationAgreementRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledCertificationAgreement) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCertificationAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCertificationAgreementRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCertificationAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledCertificationAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ScheduledCertificationAgreementValidator:
    """Runs every rule of a scheduled certification agreement."""

    rules: list[ScheduledCertificationAgreementRule]

    def validate(self, item: ScheduledCertificationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCertificationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCertificationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_certification_agreement_validator() -> ScheduledCertificationAgreementValidator:
    return ScheduledCertificationAgreementValidator(
        rules=[ScheduledCertificationAgreementRequiredChecksumRule(message="scheduled certification agreement needs an entry"), ScheduledCertificationAgreementCodeLengthRule(max_length=120), ScheduledCertificationAgreementRequiredCodeRule(message="scheduled certification agreement needs this field"), ScheduledCertificationAgreementAllowedCodeRule(allowed=[])],
    )


class ScheduledCertificationAgreementStore(Protocol):
    """Keeps scheduled certification agreements by code."""

    def find(self, code: str) -> ScheduledCertificationAgreement | None: ...

    def save(self, item: ScheduledCertificationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCertificationAgreement]: ...


@dataclass
class MemoryScheduledCertificationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCertificationAgreement]
    order: list[str]

    def find(self, code: str) -> ScheduledCertificationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCertificationAgreement) -> None:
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

    def list(self) -> list[ScheduledCertificationAgreement]:
        out: list[ScheduledCertificationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_certification_agreement_store() -> ScheduledCertificationAgreementStore:
    return MemoryScheduledCertificationAgreementStore(items={}, order=[])


@dataclass
class CachedScheduledCertificationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCertificationAgreementStore
    entries: dict[str, ScheduledCertificationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCertificationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCertificationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCertificationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCertificationAgreement]:
        return self.inner.list()


def new_cached_scheduled_certification_agreement_store(
    inner: MemoryScheduledCertificationAgreementStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCertificationAgreementStore:
    return CachedScheduledCertificationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCertificationAgreementQuery:
    """Selects scheduled certification agreements. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCertificationAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCertificationAgreement]) -> list[ScheduledCertificationAgreement]:
        matched: list[ScheduledCertificationAgreement] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_certification_agreements(
    store: ScheduledCertificationAgreementStore,
    query: ScheduledCertificationAgreementQuery,
) -> list[ScheduledCertificationAgreement]:
    return query.apply(store.list())


class ScheduledCertificationAgreementFactor(Protocol):
    """One step of the scheduled certification agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCertificationAgreement, value: float) -> float: ...


@dataclass
class MinimumScheduledCertificationAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCertificationAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledCertificationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCertificationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledCertificationAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCertificationAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitScheduledCertificationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduledCertificationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledCertificationAgreementEngine:
    """Runs the scheduled certification agreement steps in order and keeps a trace of each."""

    steps: list[ScheduledCertificationAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledCertificationAgreement) -> float:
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

    def evaluate_all(self, items: list[ScheduledCertificationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_certification_agreement_engine(flags: Registry) -> ScheduledCertificationAgreementEngine:
    return ScheduledCertificationAgreementEngine(
        steps=[MinimumScheduledCertificationAgreementAdjuster(minimum=43.2), FlaggedScheduledCertificationAgreementAdjuster(flags=flags, flag="scheduled-certification-agreement-tiered", percent=1.5), RoundingScheduledCertificationAgreementAdjuster(step=5.0), UnitScheduledCertificationAgreementAdjuster(factors={"south": 0.91, "retail": 0.99, "east": 0.9})],
        trace=[],
        floor=3.9,
        ceiling=66335.9,
    )


def scheduled_certification_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_certification_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_scheduled_certification_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_scheduled_certification_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-certification-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
