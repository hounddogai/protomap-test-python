"""Seasonal parameter rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class SeasonalParameterRuleStatus(StrEnum):
    """Where a seasonal parameter rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalParameterRule:
    """A seasonal parameter rule as the parameter team keeps it."""

    code: str
    label: str
    sequence: int
    active: bool
    dataset_id: str
    status: SeasonalParameterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalParameterRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalParameterRuleStatus) -> bool:
        match self.status:
            case SeasonalParameterRuleStatus.PROPOSED:
                match next_:
                    case SeasonalParameterRuleStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalParameterRuleStatus.APPROVED:
                match next_:
                    case SeasonalParameterRuleStatus.REJECTED | SeasonalParameterRuleStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalParameterRuleStatus.REJECTED:
                match next_:
                    case SeasonalParameterRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalParameterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal parameter rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> SeasonalParameterRule:
        return SeasonalParameterRule(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            active=self.active,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_parameter_rule(code: str, label: str) -> SeasonalParameterRule:
    """Starts a seasonal parameter rule in status proposed."""
    return SeasonalParameterRule(
        code=code,
        label=label,
        sequence=0,
        active=False,
        dataset_id="",
        status=SeasonalParameterRuleStatus.PROPOSED,
    )


class SeasonalParameterRuleRule(Protocol):
    """A rule a seasonal parameter rule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalParameterRule) -> list[str]: ...


@dataclass
class SeasonalParameterRuleLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalParameterRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalParameterRuleDatasetIdLengthRule:
    max_length: int

    def check(self, item: SeasonalParameterRule) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalParameterRuleActiveGuardRule:
    limit: int

    def check(self, item: SeasonalParameterRule) -> list[str]:
        if item.active and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalParameterRuleValidator:
    """Runs every rule of a seasonal parameter rule."""

    rules: list[SeasonalParameterRuleRule]

    def validate(self, item: SeasonalParameterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalParameterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalParameterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_parameter_rule_validator() -> SeasonalParameterRuleValidator:
    return SeasonalParameterRuleValidator(
        rules=[SeasonalParameterRuleLabelLengthRule(max_length=32), SeasonalParameterRuleDatasetIdLengthRule(max_length=16), SeasonalParameterRuleActiveGuardRule(limit=86400)],
    )


class SeasonalParameterRuleStore(Protocol):
    """Keeps seasonal parameter rules by code."""

    def find(self, code: str) -> SeasonalParameterRule | None: ...

    def save(self, item: SeasonalParameterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalParameterRule]: ...


@dataclass
class MemorySeasonalParameterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalParameterRule]
    order: list[str]

    def find(self, code: str) -> SeasonalParameterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalParameterRule) -> None:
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

    def list(self) -> list[SeasonalParameterRule]:
        out: list[SeasonalParameterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_parameter_rule_store() -> SeasonalParameterRuleStore:
    return MemorySeasonalParameterRuleStore(items={}, order=[])


@dataclass
class CachedSeasonalParameterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalParameterRuleStore
    entries: dict[str, SeasonalParameterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalParameterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalParameterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalParameterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalParameterRule]:
        return self.inner.list()


def new_cached_seasonal_parameter_rule_store(
    inner: MemorySeasonalParameterRuleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalParameterRuleStore:
    return CachedSeasonalParameterRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalParameterRuleQuery:
    """Selects seasonal parameter rules. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalParameterRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalParameterRule]) -> list[SeasonalParameterRule]:
        matched: list[SeasonalParameterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_parameter_rules(
    store: SeasonalParameterRuleStore,
    query: SeasonalParameterRuleQuery,
) -> list[SeasonalParameterRule]:
    return query.apply(store.list())


@dataclass
class SeasonalParameterRuleView:
    """How screens and exports show a seasonal parameter rule."""

    code: str
    label: str
    sequence_text: str
    active: str
    dataset_id: str
    status_label: str


def to_seasonal_parameter_rule_view(item: SeasonalParameterRule) -> SeasonalParameterRuleView:
    return SeasonalParameterRuleView(
        code=item.code,
        label=truncate(item.label, 80),
        sequence_text=str(item.sequence),
        active=f"{item.active}",
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_parameter_rule_views(items: list[SeasonalParameterRule]) -> list[SeasonalParameterRuleView]:
    views: list[SeasonalParameterRuleView] = []
    for item in items:
        views.append(to_seasonal_parameter_rule_view(item))
    return views


def sum_seasonal_parameter_rule_view(view: SeasonalParameterRuleView) -> float:
    parsed_sequence = int(view.sequence_text)
    return float(parsed_sequence)


@dataclass
class SeasonalParameterRuleDesk:
    """Moves seasonal parameter rules through their life cycle and keeps a journal of what it did."""

    store: SeasonalParameterRuleStore
    validator: SeasonalParameterRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalParameterRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal parameter rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalParameterRuleStatus.WITHDRAWN)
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


def new_seasonal_parameter_rule_desk(store: SeasonalParameterRuleStore, clock: Clock) -> SeasonalParameterRuleDesk:
    return SeasonalParameterRuleDesk(
        store=store,
        validator=default_seasonal_parameter_rule_validator(),
        clock=clock,
        journal=[],
    )


def normalize_seasonal_parameter_rule_code(code: str) -> str:
    """Puts a seasonal parameter rule code in its canonical SPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPR-"):
        return clean
    return f"SPR-{clean.replace(' ', '-')}"


def classify_seasonal_parameter_rule(score: float) -> str:
    """Names the band a seasonal parameter rule score falls in."""
    if score < 2.1:
        return "medium"
    if score < 24.1:
        return "critical"
    if score < 67.8:
        return "elevated"
    if score < 88.3:
        return "ok"
    return "watch"


def merge_seasonal_parameter_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
