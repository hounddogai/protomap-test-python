"""Masking rule agreements: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.primary_purpose_forecast.pending_purpose_forecast import (
    classify_pending_purpose_forecast,
)
from acme_data.domains.governance.purpose.primary_purpose_forecast.weighted_purpose_adjustment import (
    WeightedPurposeAdjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MaskingRuleAgreementStatus(StrEnum):
    """Where a masking rule agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MaskingRuleAgreement:
    """The record of a masking rule agreement and its current status."""

    code: str
    label: str
    timezone: str
    schema_version: int
    active: bool
    archived: bool
    status: MaskingRuleAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleAgreementStatus) -> bool:
        match self.status:
            case MaskingRuleAgreementStatus.OPEN:
                return next_ == MaskingRuleAgreementStatus.RESOLVED or next_ == MaskingRuleAgreementStatus.REOPENED
            case MaskingRuleAgreementStatus.IN_REVIEW:
                match next_:
                    case MaskingRuleAgreementStatus.RESOLVED | MaskingRuleAgreementStatus.ARCHIVED:
                        return True
                return False
            case MaskingRuleAgreementStatus.RESOLVED:
                return next_ == MaskingRuleAgreementStatus.REOPENED
            case MaskingRuleAgreementStatus.REOPENED:
                return next_ == MaskingRuleAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: MaskingRuleAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> MaskingRuleAgreement:
        return MaskingRuleAgreement(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            schema_version=self.schema_version,
            active=self.active,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_masking_rule_agreement(code: str, label: str) -> MaskingRuleAgreement:
    """Starts a masking rule agreement in status open."""
    return MaskingRuleAgreement(
        code=code,
        label=label,
        timezone="",
        schema_version=0,
        active=False,
        archived=False,
        status=MaskingRuleAgreementStatus.OPEN,
    )


class MaskingRuleAgreementRule(Protocol):
    """A rule a masking rule agreement must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleAgreement) -> list[str]: ...


@dataclass
class MaskingRuleAgreementActiveGuardRule:
    limit: int

    def check(self, item: MaskingRuleAgreement) -> list[str]:
        if item.active and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while active"]
        return []


@dataclass
class MaskingRuleAgreementSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleAgreement) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleAgreementCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleAgreementTimezoneLengthRule:
    max_length: int

    def check(self, item: MaskingRuleAgreement) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleAgreementRequiredLabelRule:
    message: str

    def check(self, item: MaskingRuleAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MaskingRuleAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class MaskingRuleAgreementValidator:
    """Runs every rule of a masking rule agreement."""

    rules: list[MaskingRuleAgreementRule]

    def validate(self, item: MaskingRuleAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_agreement_validator() -> MaskingRuleAgreementValidator:
    return MaskingRuleAgreementValidator(
        rules=[MaskingRuleAgreementActiveGuardRule(limit=80), MaskingRuleAgreementSchemaVersionRangeRule(min=16, max=120), MaskingRuleAgreementCodeLengthRule(max_length=120), MaskingRuleAgreementTimezoneLengthRule(max_length=3600), MaskingRuleAgreementRequiredLabelRule(message="masking rule agreement needs this field"), MaskingRuleAgreementAllowedCodeRule(allowed=[])],
    )


class MaskingRuleAgreementStore(Protocol):
    """Keeps masking rule agreements by code."""

    def find(self, code: str) -> MaskingRuleAgreement | None: ...

    def save(self, item: MaskingRuleAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleAgreement]: ...


@dataclass
class MemoryMaskingRuleAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleAgreement]
    order: list[str]

    def find(self, code: str) -> MaskingRuleAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleAgreement) -> None:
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

    def list(self) -> list[MaskingRuleAgreement]:
        out: list[MaskingRuleAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_agreement_store() -> MaskingRuleAgreementStore:
    return MemoryMaskingRuleAgreementStore(items={}, order=[])


@dataclass
class CachedMaskingRuleAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleAgreementStore
    entries: dict[str, MaskingRuleAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleAgreement]:
        return self.inner.list()


def new_cached_masking_rule_agreement_store(
    inner: MemoryMaskingRuleAgreementStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleAgreementStore:
    return CachedMaskingRuleAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleAgreementQuery:
    """Selects masking rule agreements. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleAgreement]) -> list[MaskingRuleAgreement]:
        matched: list[MaskingRuleAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_agreements(
    store: MaskingRuleAgreementStore,
    query: MaskingRuleAgreementQuery,
) -> list[MaskingRuleAgreement]:
    return query.apply(store.list())


class MaskingRuleAgreementStep(Protocol):
    """One step of the masking rule agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleAgreement, value: float) -> float: ...


@dataclass
class LabelMaskingRuleAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: MaskingRuleAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleAgreementSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: MaskingRuleAgreement, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumMaskingRuleAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMaskingRuleAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMaskingRuleAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRuleAgreementEngine:
    """Runs the masking rule agreement steps in order and keeps a trace of each."""

    steps: list[MaskingRuleAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleAgreement) -> float:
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

    def evaluate_all(self, items: list[MaskingRuleAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_agreement_engine(flags: Registry) -> MaskingRuleAgreementEngine:
    return MaskingRuleAgreementEngine(
        steps=[LabelMaskingRuleAgreementAdjuster(factors={"south": 0.81, "north": 1.06, "east": 1.13}), MaskingRuleAgreementSchemaVersionOffsetAdjuster(weight=1.63), MinimumMaskingRuleAgreementAdjuster(minimum=16.6), FlaggedMaskingRuleAgreementAdjuster(flags=flags, flag="masking-rule-agreement-primary", percent=9.6), RoundingMaskingRuleAgreementAdjuster(step=5.0)],
        trace=[],
        floor=4.2,
        ceiling=21824.3,
    )


@dataclass
class MaskingRuleAgreementCoordinator:
    """Moves masking rule agreements through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleAgreementStore
    validator: MaskingRuleAgreementValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule agreement {code} not found")
        result = self.engine.compute(item)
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


def new_masking_rule_agreement_coordinator(
    store: MaskingRuleAgreementStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRuleAgreementCoordinator:
    return MaskingRuleAgreementCoordinator(
        store=store,
        validator=default_masking_rule_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_agreement_engine(flags),
    )


def masking_rule_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_masking_rule_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_purpose_adjustments_for_agreement(
    items: list[WeightedPurposeAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_masking_rule_agreements_from_adjustment(
    items: list[WeightedPurposeAdjustment],
) -> list[MaskingRuleAgreement]:
    out: list[MaskingRuleAgreement] = []
    for item in items:
        derived = new_masking_rule_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_masking_rule_agreement(item: MaskingRuleAgreement) -> str:
    return classify_pending_purpose_forecast(item.measured_value())
