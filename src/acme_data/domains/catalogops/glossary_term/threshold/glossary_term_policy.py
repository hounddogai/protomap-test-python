"""Glossary term policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlossaryTermPolicyStatus(StrEnum):
    """Where a glossary term policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlossaryTermPolicy:
    """A glossary term policy. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    column: str
    attributes: dict[str, str]
    owner_id: str
    source: str
    floor_value: float
    locale: str
    region: str
    status: GlossaryTermPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermPolicyStatus) -> bool:
        match self.status:
            case GlossaryTermPolicyStatus.PLANNED:
                match next_:
                    case GlossaryTermPolicyStatus.IN_PROGRESS:
                        return True
                return False
            case GlossaryTermPolicyStatus.SCHEDULED:
                match next_:
                    case GlossaryTermPolicyStatus.IN_PROGRESS | GlossaryTermPolicyStatus.CANCELLED:
                        return True
                return False
            case GlossaryTermPolicyStatus.IN_PROGRESS:
                match next_:
                    case GlossaryTermPolicyStatus.CANCELLED:
                        return True
                return False
            case GlossaryTermPolicyStatus.COMPLETED:
                return next_ == GlossaryTermPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: GlossaryTermPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'glossary term policy'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.null_ratio * self.floor_value, 2)

    def copy(self) -> GlossaryTermPolicy:
        return GlossaryTermPolicy(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            column=self.column,
            attributes=self.attributes,
            owner_id=self.owner_id,
            source=self.source,
            floor_value=self.floor_value,
            locale=self.locale,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_glossary_term_policy(code: str, title: str) -> GlossaryTermPolicy:
    """Starts a glossary term policy in status planned."""
    return GlossaryTermPolicy(
        code=code,
        title=title,
        null_ratio=0.0,
        column="",
        attributes={},
        owner_id="",
        source="",
        floor_value=0.0,
        locale="",
        region="",
        status=GlossaryTermPolicyStatus.PLANNED,
    )


class GlossaryTermPolicyRule(Protocol):
    """A rule a glossary term policy must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermPolicy) -> list[str]: ...


@dataclass
class GlossaryTermPolicyTitleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermPolicyRequiredOwnerIdRule:
    message: str

    def check(self, item: GlossaryTermPolicy) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermPolicyCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermPolicyValidator:
    """Runs every rule of a glossary term policy."""

    rules: list[GlossaryTermPolicyRule]

    def validate(self, item: GlossaryTermPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_policy_validator() -> GlossaryTermPolicyValidator:
    return GlossaryTermPolicyValidator(
        rules=[GlossaryTermPolicyTitleLengthRule(max_length=120), GlossaryTermPolicyRequiredOwnerIdRule(message="glossary term policy needs an entry"), GlossaryTermPolicyCodePrefixRule(prefix="ACM")],
    )


class GlossaryTermPolicyStore(Protocol):
    """Keeps glossary term policies by code."""

    def find(self, code: str) -> GlossaryTermPolicy | None: ...

    def save(self, item: GlossaryTermPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermPolicy]: ...


@dataclass
class MemoryGlossaryTermPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermPolicy]
    order: list[str]

    def find(self, code: str) -> GlossaryTermPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermPolicy) -> None:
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

    def list(self) -> list[GlossaryTermPolicy]:
        out: list[GlossaryTermPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_policy_store() -> GlossaryTermPolicyStore:
    return MemoryGlossaryTermPolicyStore(items={}, order=[])


@dataclass
class CachedGlossaryTermPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermPolicyStore
    entries: dict[str, GlossaryTermPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermPolicy]:
        return self.inner.list()


def new_cached_glossary_term_policy_store(
    inner: MemoryGlossaryTermPolicyStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermPolicyStore:
    return CachedGlossaryTermPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermPolicyQuery:
    """Selects glossary term policies. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermPolicy) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermPolicy]) -> list[GlossaryTermPolicy]:
        matched: list[GlossaryTermPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_policies(
    store: GlossaryTermPolicyStore,
    query: GlossaryTermPolicyQuery,
) -> list[GlossaryTermPolicy]:
    return query.apply(store.list())


class GlossaryTermPolicyFactor(Protocol):
    """One step of the glossary term policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermPolicy, value: float) -> float: ...


@dataclass
class TieredGlossaryTermPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermPolicyFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: GlossaryTermPolicy, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class SourceGlossaryTermPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: GlossaryTermPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlossaryTermPolicyEngine:
    """Runs the glossary term policy steps in order and keeps a trace of each."""

    steps: list[GlossaryTermPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermPolicy) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_policy_engine() -> GlossaryTermPolicyEngine:
    return GlossaryTermPolicyEngine(
        steps=[TieredGlossaryTermPolicyAdjuster(bounds=[6384.0, 8444.0, 8599.0, 8747.0], rates=[1.16, 1.17, 1.16, 0.92]), GlossaryTermPolicyFloorValueOffsetAdjuster(weight=1.52), SourceGlossaryTermPolicyAdjuster(factors={"south": 0.87, "retail": 1.22, "central": 1.21})],
        trace=[],
        floor=1.9,
        ceiling=40115.0,
    )


@dataclass
class GlossaryTermPolicyWorkflow:
    """Moves glossary term policies through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermPolicyStore
    validator: GlossaryTermPolicyValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term policy {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_glossary_term_policy_workflow(store: GlossaryTermPolicyStore, clock: Clock) -> GlossaryTermPolicyWorkflow:
    return GlossaryTermPolicyWorkflow(
        store=store,
        validator=default_glossary_term_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_policy_engine(),
    )


def glossary_term_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_glossary_term_policy_code(code: str) -> str:
    """Puts a glossary term policy code in its canonical GTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTP-"):
        return clean
    return f"GTP-{clean.replace(' ', '-')}"


def probe_glossary_term_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
