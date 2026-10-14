"""Classification policies: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ClassificationPolicyStatus(StrEnum):
    """Where a classification policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationPolicy:
    """The record of a classification policy and its current status."""

    code: str
    title: str
    description: str
    reviewer: str
    schema_version: int
    contact_email: str
    status: ClassificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationPolicyStatus) -> bool:
        match self.status:
            case ClassificationPolicyStatus.REQUESTED:
                match next_:
                    case ClassificationPolicyStatus.GRANTED | ClassificationPolicyStatus.REVOKED:
                        return True
                return False
            case ClassificationPolicyStatus.GRANTED:
                match next_:
                    case ClassificationPolicyStatus.REVOKED | ClassificationPolicyStatus.EXPIRED:
                        return True
                return False
            case ClassificationPolicyStatus.REVOKED:
                match next_:
                    case ClassificationPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'classification policy'} {self.code}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ClassificationPolicy:
        return ClassificationPolicy(
            code=self.code,
            title=self.title,
            description=self.description,
            reviewer=self.reviewer,
            schema_version=self.schema_version,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_policy(code: str, title: str) -> ClassificationPolicy:
    """Starts a classification policy in status requested."""
    return ClassificationPolicy(
        code=code,
        title=title,
        description="",
        reviewer="",
        schema_version=0,
        contact_email="",
        status=ClassificationPolicyStatus.REQUESTED,
    )


class ClassificationPolicyRule(Protocol):
    """A rule a classification policy must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationPolicy) -> list[str]: ...


@dataclass
class ClassificationPolicyDescriptionLengthRule:
    max_length: int

    def check(self, item: ClassificationPolicy) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationPolicyAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ClassificationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class ClassificationPolicyReviewerLengthRule:
    max_length: int

    def check(self, item: ClassificationPolicy) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationPolicyRequiredDescriptionRule:
    message: str

    def check(self, item: ClassificationPolicy) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationPolicyRequiredReviewerRule:
    message: str

    def check(self, item: ClassificationPolicy) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationPolicyValidator:
    """Runs every rule of a classification policy."""

    rules: list[ClassificationPolicyRule]

    def validate(self, item: ClassificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_policy_validator() -> ClassificationPolicyValidator:
    return ClassificationPolicyValidator(
        rules=[ClassificationPolicyDescriptionLengthRule(max_length=120), ClassificationPolicyAllowedTitleRule(allowed=["seasonal"]), ClassificationPolicyReviewerLengthRule(max_length=86400), ClassificationPolicyRequiredDescriptionRule(message="classification policy needs a value"), ClassificationPolicyRequiredReviewerRule(message="classification policy needs a value")],
    )


class ClassificationPolicyStore(Protocol):
    """Keeps classification policies by code."""

    def find(self, code: str) -> ClassificationPolicy | None: ...

    def save(self, item: ClassificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationPolicy]: ...


@dataclass
class MemoryClassificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationPolicy]
    order: list[str]

    def find(self, code: str) -> ClassificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationPolicy) -> None:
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

    def list(self) -> list[ClassificationPolicy]:
        out: list[ClassificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_policy_store() -> ClassificationPolicyStore:
    return MemoryClassificationPolicyStore(items={}, order=[])


@dataclass
class CachedClassificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationPolicyStore
    entries: dict[str, ClassificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationPolicy]:
        return self.inner.list()


def new_cached_classification_policy_store(
    inner: MemoryClassificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> ClassificationPolicyStore:
    return CachedClassificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationPolicyQuery:
    """Selects classification policies. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationPolicy]) -> list[ClassificationPolicy]:
        matched: list[ClassificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_policies(
    store: ClassificationPolicyStore,
    query: ClassificationPolicyQuery,
) -> list[ClassificationPolicy]:
    return query.apply(store.list())


class ClassificationPolicyAdjuster(Protocol):
    """One step of the classification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationPolicy, value: float) -> float: ...


@dataclass
class PercentClassificationPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredClassificationPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumClassificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleClassificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ClassificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ClassificationPolicyEngine:
    """Runs the classification policy steps in order and keeps a trace of each."""

    steps: list[ClassificationPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationPolicy) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_policy_engine() -> ClassificationPolicyEngine:
    return ClassificationPolicyEngine(
        steps=[PercentClassificationPolicyAdjuster(percent=8.8), TieredClassificationPolicyAdjuster(bounds=[31.0, 5575.0], rates=[1.06, 0.81]), MinimumClassificationPolicyAdjuster(minimum=11.6), TitleClassificationPolicyAdjuster(factors={"north": 1.29})],
        trace=[],
        floor=0.8,
        ceiling=42597.2,
    )


@dataclass
class ClassificationPolicyView:
    """How screens and exports show a classification policy."""

    code: str
    title_text: str
    description_text: str
    reviewer: str
    schema_version: str
    contact_email: str
    status_label: str


def to_classification_policy_view(item: ClassificationPolicy) -> ClassificationPolicyView:
    return ClassificationPolicyView(
        code=truncate(item.code, 80),
        title_text=item.title,
        description_text=item.description,
        reviewer=item.reviewer,
        schema_version=str(item.schema_version),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_classification_policy_views(items: list[ClassificationPolicy]) -> list[ClassificationPolicyView]:
    views: list[ClassificationPolicyView] = []
    for item in items:
        views.append(to_classification_policy_view(item))
    return views


def sum_classification_policy_view(view: ClassificationPolicyView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class ClassificationPolicyService:
    """Moves classification policies through their life cycle and keeps a journal of what it did."""

    store: ClassificationPolicyStore
    validator: ClassificationPolicyValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification policy {code} not found")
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


def new_classification_policy_service(
    store: ClassificationPolicyStore,
    clock: Clock,
) -> ClassificationPolicyService:
    return ClassificationPolicyService(
        store=store,
        validator=default_classification_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_policy_engine(),
    )


def probe_classification_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_classification_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
