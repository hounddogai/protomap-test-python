"""Primary warehouse credit rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryWarehouseCreditRuleStatus(StrEnum):
    """Where a primary warehouse credit rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryWarehouseCreditRule:
    """A primary warehouse credit rule. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    accuracy: float
    approved: bool
    weight: float
    freshness_hours: int
    category: str
    external_ref: str
    channel: str
    status: PrimaryWarehouseCreditRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryWarehouseCreditRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryWarehouseCreditRuleStatus) -> bool:
        match self.status:
            case PrimaryWarehouseCreditRuleStatus.PROPOSED:
                match next_:
                    case PrimaryWarehouseCreditRuleStatus.REJECTED:
                        return True
                return False
            case PrimaryWarehouseCreditRuleStatus.APPROVED:
                return next_ == PrimaryWarehouseCreditRuleStatus.REJECTED or next_ == PrimaryWarehouseCreditRuleStatus.WITHDRAWN
            case PrimaryWarehouseCreditRuleStatus.REJECTED:
                match next_:
                    case PrimaryWarehouseCreditRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryWarehouseCreditRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary warehouse credit rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.accuracy + self.threshold, 2)

    def copy(self) -> PrimaryWarehouseCreditRule:
        return PrimaryWarehouseCreditRule(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            accuracy=self.accuracy,
            approved=self.approved,
            weight=self.weight,
            freshness_hours=self.freshness_hours,
            category=self.category,
            external_ref=self.external_ref,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_warehouse_credit_rule(code: str, label: str) -> PrimaryWarehouseCreditRule:
    """Starts a primary warehouse credit rule in status proposed."""
    return PrimaryWarehouseCreditRule(
        code=code,
        label=label,
        threshold=0.0,
        accuracy=0.0,
        approved=False,
        weight=0.0,
        freshness_hours=0,
        category="",
        external_ref="",
        channel="",
        status=PrimaryWarehouseCreditRuleStatus.PROPOSED,
    )


class PrimaryWarehouseCreditRuleRule(Protocol):
    """A rule a primary warehouse credit rule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryWarehouseCreditRule) -> list[str]: ...


@dataclass
class PrimaryWarehouseCreditRuleRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditRule) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditRuleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryWarehouseCreditRule) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryWarehouseCreditRuleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryWarehouseCreditRule) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryWarehouseCreditRuleLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditRuleValidator:
    """Runs every rule of a primary warehouse credit rule."""

    rules: list[PrimaryWarehouseCreditRuleRule]

    def validate(self, item: PrimaryWarehouseCreditRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryWarehouseCreditRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryWarehouseCreditRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_warehouse_credit_rule_validator() -> PrimaryWarehouseCreditRuleValidator:
    return PrimaryWarehouseCreditRuleValidator(
        rules=[PrimaryWarehouseCreditRuleRequiredExternalRefRule(message="primary warehouse credit rule needs a value"), PrimaryWarehouseCreditRuleAccuracyRangeRule(min=4.5, max=2652.1), PrimaryWarehouseCreditRuleThresholdRangeRule(min=6.7, max=1161.9), PrimaryWarehouseCreditRuleLabelLengthRule(max_length=32)],
    )


class PrimaryWarehouseCreditRuleStore(Protocol):
    """Keeps primary warehouse credit rules by code."""

    def find(self, code: str) -> PrimaryWarehouseCreditRule | None: ...

    def save(self, item: PrimaryWarehouseCreditRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryWarehouseCreditRule]: ...


@dataclass
class MemoryPrimaryWarehouseCreditRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryWarehouseCreditRule]
    order: list[str]

    def find(self, code: str) -> PrimaryWarehouseCreditRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryWarehouseCreditRule) -> None:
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

    def list(self) -> list[PrimaryWarehouseCreditRule]:
        out: list[PrimaryWarehouseCreditRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_warehouse_credit_rule_store() -> PrimaryWarehouseCreditRuleStore:
    return MemoryPrimaryWarehouseCreditRuleStore(items={}, order=[])


@dataclass
class CachedPrimaryWarehouseCreditRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryWarehouseCreditRuleStore
    entries: dict[str, PrimaryWarehouseCreditRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryWarehouseCreditRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryWarehouseCreditRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryWarehouseCreditRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryWarehouseCreditRule]:
        return self.inner.list()


def new_cached_primary_warehouse_credit_rule_store(
    inner: MemoryPrimaryWarehouseCreditRuleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryWarehouseCreditRuleStore:
    return CachedPrimaryWarehouseCreditRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryWarehouseCreditRuleQuery:
    """Selects primary warehouse credit rules. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryWarehouseCreditRule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryWarehouseCreditRule]) -> list[PrimaryWarehouseCreditRule]:
        matched: list[PrimaryWarehouseCreditRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_warehouse_credit_rules(
    store: PrimaryWarehouseCreditRuleStore,
    query: PrimaryWarehouseCreditRuleQuery,
) -> list[PrimaryWarehouseCreditRule]:
    return query.apply(store.list())


@dataclass
class PrimaryWarehouseCreditRuleView:
    """How screens and exports show a primary warehouse credit rule."""

    code: str
    label: str
    threshold: str
    accuracy_text: str
    approved_text: str
    weight_text: str
    freshness_hours: str
    category: str
    external_ref_text: str
    channel_text: str
    status_label: str


def to_primary_warehouse_credit_rule_view(item: PrimaryWarehouseCreditRule) -> PrimaryWarehouseCreditRuleView:
    return PrimaryWarehouseCreditRuleView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 64),
        threshold=format(item.threshold, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        approved_text=f"{item.approved}",
        weight_text=format(item.weight, ".2f"),
        freshness_hours=str(item.freshness_hours),
        category=item.category,
        external_ref_text=truncate(item.external_ref, 40),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_primary_warehouse_credit_rule_views(
    items: list[PrimaryWarehouseCreditRule],
) -> list[PrimaryWarehouseCreditRuleView]:
    views: list[PrimaryWarehouseCreditRuleView] = []
    for item in items:
        views.append(to_primary_warehouse_credit_rule_view(item))
    return views


def sum_primary_warehouse_credit_rule_view(view: PrimaryWarehouseCreditRuleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_accuracy = float(view.accuracy_text)
    parsed_weight = float(view.weight_text)
    return parsed_threshold + parsed_accuracy + parsed_weight


@dataclass
class PrimaryWarehouseCreditRuleDesk:
    """Moves primary warehouse credit rules through their life cycle and keeps a journal of what it did."""

    store: PrimaryWarehouseCreditRuleStore
    validator: PrimaryWarehouseCreditRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryWarehouseCreditRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryWarehouseCreditRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_primary_warehouse_credit_rule_desk(
    store: PrimaryWarehouseCreditRuleStore,
    clock: Clock,
) -> PrimaryWarehouseCreditRuleDesk:
    return PrimaryWarehouseCreditRuleDesk(
        store=store,
        validator=default_primary_warehouse_credit_rule_validator(),
        clock=clock,
        journal=[],
    )


def primary_warehouse_credit_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_primary_warehouse_credit_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
