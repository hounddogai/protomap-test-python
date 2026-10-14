"""Lenient masking rule mappings: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.cycle.masking_rule_cycle import (
    MaskingRuleCycle,
    masking_rule_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientMaskingRuleMappingStatus(StrEnum):
    """Where a lenient masking rule mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientMaskingRuleMapping:
    """A lenient masking rule mapping as the masking rule team keeps it."""

    code: str
    name: str
    sequence: int
    ends_at: int
    margin: float
    status: LenientMaskingRuleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMaskingRuleMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientMaskingRuleMappingStatus) -> bool:
        match self.status:
            case LenientMaskingRuleMappingStatus.REQUESTED:
                match next_:
                    case LenientMaskingRuleMappingStatus.GRANTED | LenientMaskingRuleMappingStatus.REVOKED:
                        return True
                return False
            case LenientMaskingRuleMappingStatus.GRANTED:
                return next_ == LenientMaskingRuleMappingStatus.REVOKED or next_ == LenientMaskingRuleMappingStatus.EXPIRED
            case LenientMaskingRuleMappingStatus.REVOKED:
                match next_:
                    case LenientMaskingRuleMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMaskingRuleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient masking rule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(self.margin + float(self.sequence), 2)

    def copy(self) -> LenientMaskingRuleMapping:
        return LenientMaskingRuleMapping(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            ends_at=self.ends_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_masking_rule_mapping(code: str, name: str) -> LenientMaskingRuleMapping:
    """Starts a lenient masking rule mapping in status requested."""
    return LenientMaskingRuleMapping(
        code=code,
        name=name,
        sequence=0,
        ends_at=0,
        margin=0.0,
        status=LenientMaskingRuleMappingStatus.REQUESTED,
    )


class LenientMaskingRuleMappingRule(Protocol):
    """A rule a lenient masking rule mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientMaskingRuleMapping) -> list[str]: ...


@dataclass
class LenientMaskingRuleMappingRequiredCodeRule:
    message: str

    def check(self, item: LenientMaskingRuleMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMaskingRuleMappingCodePrefixRule:
    prefix: str

    def check(self, item: LenientMaskingRuleMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMaskingRuleMappingEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientMaskingRuleMapping) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LenientMaskingRuleMappingValidator:
    """Runs every rule of a lenient masking rule mapping."""

    rules: list[LenientMaskingRuleMappingRule]

    def validate(self, item: LenientMaskingRuleMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientMaskingRuleMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMaskingRuleMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_masking_rule_mapping_validator() -> LenientMaskingRuleMappingValidator:
    return LenientMaskingRuleMappingValidator(
        rules=[LenientMaskingRuleMappingRequiredCodeRule(message="lenient masking rule mapping needs this field"), LenientMaskingRuleMappingCodePrefixRule(prefix="X"), LenientMaskingRuleMappingEndsAtRangeRule(min=1000, max=86400)],
    )


class LenientMaskingRuleMappingStore(Protocol):
    """Keeps lenient masking rule mappings by code."""

    def find(self, code: str) -> LenientMaskingRuleMapping | None: ...

    def save(self, item: LenientMaskingRuleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMaskingRuleMapping]: ...


@dataclass
class MemoryLenientMaskingRuleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMaskingRuleMapping]
    order: list[str]

    def find(self, code: str) -> LenientMaskingRuleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMaskingRuleMapping) -> None:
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

    def list(self) -> list[LenientMaskingRuleMapping]:
        out: list[LenientMaskingRuleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_masking_rule_mapping_store() -> LenientMaskingRuleMappingStore:
    return MemoryLenientMaskingRuleMappingStore(items={}, order=[])


@dataclass
class CachedLenientMaskingRuleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMaskingRuleMappingStore
    entries: dict[str, LenientMaskingRuleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMaskingRuleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMaskingRuleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMaskingRuleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMaskingRuleMapping]:
        return self.inner.list()


def new_cached_lenient_masking_rule_mapping_store(
    inner: MemoryLenientMaskingRuleMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientMaskingRuleMappingStore:
    return CachedLenientMaskingRuleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMaskingRuleMappingQuery:
    """Selects lenient masking rule mappings. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMaskingRuleMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMaskingRuleMapping]) -> list[LenientMaskingRuleMapping]:
        matched: list[LenientMaskingRuleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_masking_rule_mappings(
    store: LenientMaskingRuleMappingStore,
    query: LenientMaskingRuleMappingQuery,
) -> list[LenientMaskingRuleMapping]:
    return query.apply(store.list())


@dataclass
class LenientMaskingRuleMappingReport:
    """Totals of lenient masking rule mappings by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_lenient_masking_rule_mapping_report(
    title: str,
    items: list[LenientMaskingRuleMapping],
    clock: Clock,
) -> LenientMaskingRuleMappingReport:
    groups: dict[str, list[LenientMaskingRuleMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientMaskingRuleMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return LenientMaskingRuleMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientMaskingRuleMappingCoordinator:
    """Moves lenient masking rule mappings through their life cycle and keeps a journal of what it did."""

    store: LenientMaskingRuleMappingStore
    validator: LenientMaskingRuleMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMaskingRuleMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMaskingRuleMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_masking_rule_mapping_coordinator(
    store: LenientMaskingRuleMappingStore,
    clock: Clock,
) -> LenientMaskingRuleMappingCoordinator:
    return LenientMaskingRuleMappingCoordinator(
        store=store,
        validator=default_lenient_masking_rule_mapping_validator(),
        clock=clock,
        journal=[],
    )


def lenient_masking_rule_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75442.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75442.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_masking_rule_mapping(score: float) -> str:
    """Names the band a lenient masking rule mapping score falls in."""
    if score < 7.3:
        return "minimal"
    if score < 16.1:
        return "critical"
    if score < 18.0:
        return "ok"
    if score < 89.4:
        return "watch"
    return "high"


def normalize_lenient_masking_rule_mapping_code(code: str) -> str:
    """Puts a lenient masking rule mapping code in its canonical LMRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMRM-"):
        return clean
    return f"LMRM-{clean.replace(' ', '-')}"


def summarize_masking_rule_cycles_for_mapping(items: list[MaskingRuleCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_lenient_masking_rule_mappings_from_cycle(
    items: list[MaskingRuleCycle],
) -> list[LenientMaskingRuleMapping]:
    out: list[LenientMaskingRuleMapping] = []
    for item in items:
        derived = new_lenient_masking_rule_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_lenient_masking_rule_mapping(item: LenientMaskingRuleMapping) -> float:
    return masking_rule_cycle_weight(9, True)
