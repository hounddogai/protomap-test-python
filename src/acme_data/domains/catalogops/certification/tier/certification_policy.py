"""Certification policies: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.entry.glossary_term_baseline import (
    GlossaryTermBaseline,
    glossary_term_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CertificationPolicyStatus(StrEnum):
    """Where a certification policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CertificationPolicy:
    """A certification policy as the certification team keeps it."""

    code: str
    label: str
    notes: str
    channel: str
    sample_rate: float
    column: str
    name: str
    status: CertificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CertificationPolicyStatus) -> bool:
        match self.status:
            case CertificationPolicyStatus.NEW:
                return next_ == CertificationPolicyStatus.RUNNING
            case CertificationPolicyStatus.QUEUED:
                return next_ == CertificationPolicyStatus.FAILED
            case CertificationPolicyStatus.RUNNING:
                match next_:
                    case CertificationPolicyStatus.FAILED:
                        return True
                return False
            case CertificationPolicyStatus.DONE:
                return next_ == CertificationPolicyStatus.FAILED
        return False

    def move_to(self, next_: CertificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> CertificationPolicy:
        return CertificationPolicy(
            code=self.code,
            label=self.label,
            notes=self.notes,
            channel=self.channel,
            sample_rate=self.sample_rate,
            column=self.column,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_certification_policy(code: str, label: str) -> CertificationPolicy:
    """Starts a certification policy in status new."""
    return CertificationPolicy(
        code=code,
        label=label,
        notes="",
        channel="",
        sample_rate=0.0,
        column="",
        name="",
        status=CertificationPolicyStatus.NEW,
    )


class CertificationPolicyRule(Protocol):
    """A rule a certification policy must pass. Check returns its problems, or none."""

    def check(self, item: CertificationPolicy) -> list[str]: ...


@dataclass
class CertificationPolicyAllowedNameRule:
    allowed: list[str]

    def check(self, item: CertificationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class CertificationPolicyCodeLengthRule:
    max_length: int

    def check(self, item: CertificationPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationPolicyRequiredNotesRule:
    message: str

    def check(self, item: CertificationPolicy) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationPolicyRequiredCodeRule:
    message: str

    def check(self, item: CertificationPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationPolicyLabelLengthRule:
    max_length: int

    def check(self, item: CertificationPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationPolicyValidator:
    """Runs every rule of a certification policy."""

    rules: list[CertificationPolicyRule]

    def validate(self, item: CertificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_policy_validator() -> CertificationPolicyValidator:
    return CertificationPolicyValidator(
        rules=[CertificationPolicyAllowedNameRule(allowed=["default", "default", "lenient"]), CertificationPolicyCodeLengthRule(max_length=86400), CertificationPolicyRequiredNotesRule(message="certification policy needs a value"), CertificationPolicyRequiredCodeRule(message="certification policy needs a value"), CertificationPolicyLabelLengthRule(max_length=80)],
    )


class CertificationPolicyStore(Protocol):
    """Keeps certification policies by code."""

    def find(self, code: str) -> CertificationPolicy | None: ...

    def save(self, item: CertificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationPolicy]: ...


@dataclass
class MemoryCertificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationPolicy]
    order: list[str]

    def find(self, code: str) -> CertificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationPolicy) -> None:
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

    def list(self) -> list[CertificationPolicy]:
        out: list[CertificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_policy_store() -> CertificationPolicyStore:
    return MemoryCertificationPolicyStore(items={}, order=[])


@dataclass
class CachedCertificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationPolicyStore
    entries: dict[str, CertificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationPolicy]:
        return self.inner.list()


def new_cached_certification_policy_store(
    inner: MemoryCertificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> CertificationPolicyStore:
    return CachedCertificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationPolicyQuery:
    """Selects certification policies. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationPolicy) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationPolicy]) -> list[CertificationPolicy]:
        matched: list[CertificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_policies(
    store: CertificationPolicyStore,
    query: CertificationPolicyQuery,
) -> list[CertificationPolicy]:
    return query.apply(store.list())


class CertificationPolicyAdjuster(Protocol):
    """One step of the certification policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationPolicy, value: float) -> float: ...


@dataclass
class ChannelCertificationPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CertificationPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCertificationPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCertificationPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCertificationPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationPolicySampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: CertificationPolicy, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedCertificationPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationPolicyEngine:
    """Runs the certification policy steps in order and keeps a trace of each."""

    steps: list[CertificationPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CertificationPolicy) -> float:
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

    def evaluate_all(self, items: list[CertificationPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_certification_policy_engine(flags: Registry) -> CertificationPolicyEngine:
    return CertificationPolicyEngine(
        steps=[ChannelCertificationPolicyAdjuster(factors={"west": 1.07}), MinimumCertificationPolicyAdjuster(minimum=26.8), RoundingCertificationPolicyAdjuster(step=5.0), PercentCertificationPolicyAdjuster(percent=-4.6), CertificationPolicySampleRateOffsetAdjuster(weight=0.28), FlaggedCertificationPolicyAdjuster(flags=flags, flag="certification-policy-tiered", percent=7.4)],
        trace=[],
        floor=1.9,
        ceiling=44439.7,
    )


@dataclass
class CertificationPolicyCoordinator:
    """Moves certification policies through their life cycle and keeps a journal of what it did."""

    store: CertificationPolicyStore
    validator: CertificationPolicyValidator
    clock: Clock
    journal: list[str]
    engine: CertificationPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationPolicyStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationPolicyStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification policy {code} not found")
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


def new_certification_policy_coordinator(
    store: CertificationPolicyStore,
    clock: Clock,
    flags: Registry,
) -> CertificationPolicyCoordinator:
    return CertificationPolicyCoordinator(
        store=store,
        validator=default_certification_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_policy_engine(flags),
    )


def certification_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def certification_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8922.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8922.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_certification_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def certification_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_glossary_term_baselines_for_policy(items: list[GlossaryTermBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_certification_policies_from_baseline(items: list[GlossaryTermBaseline]) -> list[CertificationPolicy]:
    out: list[CertificationPolicy] = []
    for item in items:
        derived = new_certification_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_certification_policy(item: CertificationPolicy) -> str:
    return glossary_term_baseline_bucket(item.measured_value())
