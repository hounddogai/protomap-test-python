"""Legacy masking rule agreements: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LegacyMaskingRuleAgreementStatus(StrEnum):
    """Where a legacy masking rule agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyMaskingRuleAgreement:
    """A legacy masking rule agreement. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    updated_at: int
    quantity: int
    floor_value: float
    ceiling: float
    status: LegacyMaskingRuleAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMaskingRuleAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyMaskingRuleAgreementStatus) -> bool:
        match self.status:
            case LegacyMaskingRuleAgreementStatus.PROPOSED:
                return next_ == LegacyMaskingRuleAgreementStatus.APPROVED or next_ == LegacyMaskingRuleAgreementStatus.WITHDRAWN
            case LegacyMaskingRuleAgreementStatus.APPROVED:
                return next_ == LegacyMaskingRuleAgreementStatus.REJECTED or next_ == LegacyMaskingRuleAgreementStatus.WITHDRAWN
            case LegacyMaskingRuleAgreementStatus.REJECTED:
                match next_:
                    case LegacyMaskingRuleAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMaskingRuleAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy masking rule agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'legacy masking rule agreement'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.starts_at) * float(self.updated_at), 2)

    def copy(self) -> LegacyMaskingRuleAgreement:
        return LegacyMaskingRuleAgreement(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            updated_at=self.updated_at,
            quantity=self.quantity,
            floor_value=self.floor_value,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_masking_rule_agreement(code: str, label: str) -> LegacyMaskingRuleAgreement:
    """Starts a legacy masking rule agreement in status proposed."""
    return LegacyMaskingRuleAgreement(
        code=code,
        label=label,
        starts_at=0,
        updated_at=0,
        quantity=0,
        floor_value=0.0,
        ceiling=0.0,
        status=LegacyMaskingRuleAgreementStatus.PROPOSED,
    )


class LegacyMaskingRuleAgreementRule(Protocol):
    """A rule a legacy masking rule agreement must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMaskingRuleAgreement) -> list[str]: ...


@dataclass
class LegacyMaskingRuleAgreementFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LegacyMaskingRuleAgreement) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyMaskingRuleAgreementCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleAgreementUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMaskingRuleAgreement) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyMaskingRuleAgreementStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMaskingRuleAgreement) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LegacyMaskingRuleAgreementRequiredLabelRule:
    message: str

    def check(self, item: LegacyMaskingRuleAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMaskingRuleAgreementValidator:
    """Runs every rule of a legacy masking rule agreement."""

    rules: list[LegacyMaskingRuleAgreementRule]

    def validate(self, item: LegacyMaskingRuleAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyMaskingRuleAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMaskingRuleAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_masking_rule_agreement_validator() -> LegacyMaskingRuleAgreementValidator:
    return LegacyMaskingRuleAgreementValidator(
        rules=[LegacyMaskingRuleAgreementFloorValueRangeRule(min=7.0, max=3628.3), LegacyMaskingRuleAgreementCodeLengthRule(max_length=64), LegacyMaskingRuleAgreementUpdatedAtRangeRule(min=16, max=86400), LegacyMaskingRuleAgreementStartsAtRangeRule(min=32, max=255), LegacyMaskingRuleAgreementRequiredLabelRule(message="legacy masking rule agreement needs this field")],
    )


class LegacyMaskingRuleAgreementStore(Protocol):
    """Keeps legacy masking rule agreements by code."""

    def find(self, code: str) -> LegacyMaskingRuleAgreement | None: ...

    def save(self, item: LegacyMaskingRuleAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMaskingRuleAgreement]: ...


@dataclass
class MemoryLegacyMaskingRuleAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMaskingRuleAgreement]
    order: list[str]

    def find(self, code: str) -> LegacyMaskingRuleAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMaskingRuleAgreement) -> None:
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

    def list(self) -> list[LegacyMaskingRuleAgreement]:
        out: list[LegacyMaskingRuleAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_masking_rule_agreement_store() -> LegacyMaskingRuleAgreementStore:
    return MemoryLegacyMaskingRuleAgreementStore(items={}, order=[])


@dataclass
class CachedLegacyMaskingRuleAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMaskingRuleAgreementStore
    entries: dict[str, LegacyMaskingRuleAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMaskingRuleAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMaskingRuleAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMaskingRuleAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMaskingRuleAgreement]:
        return self.inner.list()


def new_cached_legacy_masking_rule_agreement_store(
    inner: MemoryLegacyMaskingRuleAgreementStore,
    ttl: int,
    clock: Clock,
) -> LegacyMaskingRuleAgreementStore:
    return CachedLegacyMaskingRuleAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMaskingRuleAgreementQuery:
    """Selects legacy masking rule agreements. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMaskingRuleAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMaskingRuleAgreement]) -> list[LegacyMaskingRuleAgreement]:
        matched: list[LegacyMaskingRuleAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_masking_rule_agreements(
    store: LegacyMaskingRuleAgreementStore,
    query: LegacyMaskingRuleAgreementQuery,
) -> list[LegacyMaskingRuleAgreement]:
    return query.apply(store.list())


@dataclass
class LegacyMaskingRuleAgreementView:
    """How screens and exports show a legacy masking rule agreement."""

    code_text: str
    label: str
    starts_at_text: str
    updated_at_text: str
    quantity_text: str
    floor_value: str
    ceiling: str
    status_label: str


def to_legacy_masking_rule_agreement_view(item: LegacyMaskingRuleAgreement) -> LegacyMaskingRuleAgreementView:
    return LegacyMaskingRuleAgreementView(
        code_text=item.code,
        label=truncate(item.label, 40),
        starts_at_text=str(item.starts_at),
        updated_at_text=str(item.updated_at),
        quantity_text=str(item.quantity),
        floor_value=format(item.floor_value, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_masking_rule_agreement_views(
    items: list[LegacyMaskingRuleAgreement],
) -> list[LegacyMaskingRuleAgreementView]:
    views: list[LegacyMaskingRuleAgreementView] = []
    for item in items:
        views.append(to_legacy_masking_rule_agreement_view(item))
    return views


def sum_legacy_masking_rule_agreement_view(view: LegacyMaskingRuleAgreementView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_updated_at = int(view.updated_at_text)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_starts_at) + float(parsed_updated_at) + float(parsed_quantity)


@dataclass
class LegacyMaskingRuleAgreementManager:
    """Moves legacy masking rule agreements through their life cycle and keeps a journal of what it did."""

    store: LegacyMaskingRuleAgreementStore
    validator: LegacyMaskingRuleAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMaskingRuleAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMaskingRuleAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_legacy_masking_rule_agreement_manager(
    store: LegacyMaskingRuleAgreementStore,
    clock: Clock,
) -> LegacyMaskingRuleAgreementManager:
    return LegacyMaskingRuleAgreementManager(
        store=store,
        validator=default_legacy_masking_rule_agreement_validator(),
        clock=clock,
        journal=[],
    )


def legacy_masking_rule_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20704.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20704.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_masking_rule_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_masking_rule_agreement_code(code: str) -> str:
    """Puts a legacy masking rule agreement code in its canonical LMRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMRA-"):
        return clean
    return f"LMRA-{clean.replace(' ', '-')}"


def legacy_masking_rule_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
