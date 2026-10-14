"""Deployment agreements: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DeploymentAgreementStatus(StrEnum):
    """Where a deployment agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeploymentAgreement:
    """A deployment agreement. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    currency: str
    weight: float
    approved: bool
    channel: str
    status: DeploymentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentAgreementStatus) -> bool:
        match self.status:
            case DeploymentAgreementStatus.REQUESTED:
                match next_:
                    case DeploymentAgreementStatus.REVOKED:
                        return True
                return False
            case DeploymentAgreementStatus.GRANTED:
                match next_:
                    case DeploymentAgreementStatus.REVOKED:
                        return True
                return False
            case DeploymentAgreementStatus.REVOKED:
                return next_ == DeploymentAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: DeploymentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> DeploymentAgreement:
        return DeploymentAgreement(
            code=self.code,
            name=self.name,
            unit=self.unit,
            currency=self.currency,
            weight=self.weight,
            approved=self.approved,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_deployment_agreement(code: str, name: str) -> DeploymentAgreement:
    """Starts a deployment agreement in status requested."""
    return DeploymentAgreement(
        code=code,
        name=name,
        unit="",
        currency="",
        weight=0.0,
        approved=False,
        channel="",
        status=DeploymentAgreementStatus.REQUESTED,
    )


class DeploymentAgreementRule(Protocol):
    """A rule a deployment agreement must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentAgreement) -> list[str]: ...


@dataclass
class DeploymentAgreementCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentAgreementAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DeploymentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is inconsistent"]
        return []


@dataclass
class DeploymentAgreementUnitLengthRule:
    max_length: int

    def check(self, item: DeploymentAgreement) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentAgreementRequiredNameRule:
    message: str

    def check(self, item: DeploymentAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentAgreementWeightRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentAgreement) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentAgreementValidator:
    """Runs every rule of a deployment agreement."""

    rules: list[DeploymentAgreementRule]

    def validate(self, item: DeploymentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_agreement_validator() -> DeploymentAgreementValidator:
    return DeploymentAgreementValidator(
        rules=[DeploymentAgreementCodePrefixRule(prefix="Q"), DeploymentAgreementAllowedUnitRule(allowed=["weighted", "rolling", "default"]), DeploymentAgreementUnitLengthRule(max_length=86400), DeploymentAgreementRequiredNameRule(message="deployment agreement needs this field"), DeploymentAgreementWeightRangeRule(min=5.7, max=398.4)],
    )


class DeploymentAgreementStore(Protocol):
    """Keeps deployment agreements by code."""

    def find(self, code: str) -> DeploymentAgreement | None: ...

    def save(self, item: DeploymentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentAgreement]: ...


@dataclass
class MemoryDeploymentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentAgreement]
    order: list[str]

    def find(self, code: str) -> DeploymentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentAgreement) -> None:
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

    def list(self) -> list[DeploymentAgreement]:
        out: list[DeploymentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_agreement_store() -> DeploymentAgreementStore:
    return MemoryDeploymentAgreementStore(items={}, order=[])


@dataclass
class CachedDeploymentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentAgreementStore
    entries: dict[str, DeploymentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentAgreement]:
        return self.inner.list()


def new_cached_deployment_agreement_store(
    inner: MemoryDeploymentAgreementStore,
    ttl: int,
    clock: Clock,
) -> DeploymentAgreementStore:
    return CachedDeploymentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentAgreementQuery:
    """Selects deployment agreements. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentAgreement]) -> list[DeploymentAgreement]:
        matched: list[DeploymentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_agreements(
    store: DeploymentAgreementStore,
    query: DeploymentAgreementQuery,
) -> list[DeploymentAgreement]:
    return query.apply(store.list())


class DeploymentAgreementFactor(Protocol):
    """One step of the deployment agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentAgreement, value: float) -> float: ...


@dataclass
class DeploymentAgreementWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: DeploymentAgreement, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingDeploymentAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDeploymentAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitDeploymentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: DeploymentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeploymentAgreementEngine:
    """Runs the deployment agreement steps in order and keeps a trace of each."""

    steps: list[DeploymentAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_agreement_engine() -> DeploymentAgreementEngine:
    return DeploymentAgreementEngine(
        steps=[DeploymentAgreementWeightOffsetAdjuster(weight=0.45), RoundingDeploymentAgreementAdjuster(step=1.0), PercentDeploymentAgreementAdjuster(percent=15.8), UnitDeploymentAgreementAdjuster(factors={"central": 1.22, "north": 0.9, "retail": 0.8})],
        trace=[],
        floor=4.8,
        ceiling=26879.6,
    )


@dataclass
class DeploymentAgreementView:
    """How screens and exports show a deployment agreement."""

    code: str
    name_text: str
    unit: str
    currency: str
    weight: str
    approved: str
    channel: str
    status_label: str


def to_deployment_agreement_view(item: DeploymentAgreement) -> DeploymentAgreementView:
    return DeploymentAgreementView(
        code=item.code,
        name_text=truncate(item.name, 40),
        unit=truncate(item.unit, 80),
        currency=item.currency,
        weight=format(item.weight, ".2f"),
        approved=f"{item.approved}",
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_agreement_views(items: list[DeploymentAgreement]) -> list[DeploymentAgreementView]:
    views: list[DeploymentAgreementView] = []
    for item in items:
        views.append(to_deployment_agreement_view(item))
    return views


def sum_deployment_agreement_view(view: DeploymentAgreementView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


def merge_deployment_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_deployment_agreement_code(code: str) -> str:
    """Puts a deployment agreement code in its canonical DA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DA-"):
        return clean
    return f"DA-{clean.replace(' ', '-')}"


def deployment_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_deployment_agreement(score: float) -> str:
    """Names the band a deployment agreement score falls in."""
    if score < 68.8:
        return "minimal"
    if score < 85.5:
        return "ok"
    if score < 92.0:
        return "medium"
    return "high"
