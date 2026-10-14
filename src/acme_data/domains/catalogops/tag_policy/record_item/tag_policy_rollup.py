"""Tag policy rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_summary.glossary_term_proposal import GlossaryTermProposal
from acme_data.domains.catalogops.glossary_term.term_summary.regional_glossary_term_entry import (
    normalize_regional_glossary_term_entry_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TagPolicyRollupStatus(StrEnum):
    """Where a tag policy rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyRollup:
    """One tag policy rollup, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    attempts: int
    approved: bool
    capacity: int
    model_id: str
    phone: str
    grace_days: int
    threshold: float
    status: TagPolicyRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyRollupStatus) -> bool:
        match self.status:
            case TagPolicyRollupStatus.IDLE:
                match next_:
                    case TagPolicyRollupStatus.DRAINING | TagPolicyRollupStatus.STOPPED:
                        return True
                return False
            case TagPolicyRollupStatus.WARMING:
                return next_ == TagPolicyRollupStatus.DRAINING
            case TagPolicyRollupStatus.READY:
                match next_:
                    case TagPolicyRollupStatus.DRAINING:
                        return True
                return False
            case TagPolicyRollupStatus.DRAINING:
                return next_ == TagPolicyRollupStatus.STOPPED
        return False

    def move_to(self, next_: TagPolicyRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.threshold - float(self.attempts), 2)

    def copy(self) -> TagPolicyRollup:
        return TagPolicyRollup(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            attempts=self.attempts,
            approved=self.approved,
            capacity=self.capacity,
            model_id=self.model_id,
            phone=self.phone,
            grace_days=self.grace_days,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_rollup(code: str, label: str) -> TagPolicyRollup:
    """Starts a tag policy rollup in status idle."""
    return TagPolicyRollup(
        code=code,
        label=label,
        attributes={},
        attempts=0,
        approved=False,
        capacity=0,
        model_id="",
        phone="",
        grace_days=0,
        threshold=0.0,
        status=TagPolicyRollupStatus.IDLE,
    )


class TagPolicyRollupRule(Protocol):
    """A rule a tag policy rollup must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyRollup) -> list[str]: ...


@dataclass
class TagPolicyRollupCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyRollupApprovedGuardRule:
    limit: int

    def check(self, item: TagPolicyRollup) -> list[str]:
        if item.approved and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while approved"]
        return []


@dataclass
class TagPolicyRollupLabelLengthRule:
    max_length: int

    def check(self, item: TagPolicyRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyRollupRequiredPhoneRule:
    message: str

    def check(self, item: TagPolicyRollup) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyRollupCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyRollup) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyRollupValidator:
    """Runs every rule of a tag policy rollup."""

    rules: list[TagPolicyRollupRule]

    def validate(self, item: TagPolicyRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_rollup_validator() -> TagPolicyRollupValidator:
    return TagPolicyRollupValidator(
        rules=[TagPolicyRollupCodePrefixRule(prefix="OPS"), TagPolicyRollupApprovedGuardRule(limit=80), TagPolicyRollupLabelLengthRule(max_length=64), TagPolicyRollupRequiredPhoneRule(message="tag policy rollup needs this field"), TagPolicyRollupCapacityRangeRule(min=1000, max=3600)],
    )


class TagPolicyRollupStore(Protocol):
    """Keeps tag policy rollups by code."""

    def find(self, code: str) -> TagPolicyRollup | None: ...

    def save(self, item: TagPolicyRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyRollup]: ...


@dataclass
class MemoryTagPolicyRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyRollup]
    order: list[str]

    def find(self, code: str) -> TagPolicyRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyRollup) -> None:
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

    def list(self) -> list[TagPolicyRollup]:
        out: list[TagPolicyRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_rollup_store() -> TagPolicyRollupStore:
    return MemoryTagPolicyRollupStore(items={}, order=[])


@dataclass
class CachedTagPolicyRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyRollupStore
    entries: dict[str, TagPolicyRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyRollup]:
        return self.inner.list()


def new_cached_tag_policy_rollup_store(
    inner: MemoryTagPolicyRollupStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyRollupStore:
    return CachedTagPolicyRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyRollupQuery:
    """Selects tag policy rollups. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyRollup]) -> list[TagPolicyRollup]:
        matched: list[TagPolicyRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_rollups(store: TagPolicyRollupStore, query: TagPolicyRollupQuery) -> list[TagPolicyRollup]:
    return query.apply(store.list())


class TagPolicyRollupModifier(Protocol):
    """One step of the tag policy rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyRollup, value: float) -> float: ...


@dataclass
class CapTagPolicyRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTagPolicyRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTagPolicyRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTagPolicyRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TagPolicyRollupGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: TagPolicyRollup, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TieredTagPolicyRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TagPolicyRollupEngine:
    """Runs the tag policy rollup steps in order and keeps a trace of each."""

    steps: list[TagPolicyRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TagPolicyRollup) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[TagPolicyRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tag_policy_rollup_engine(flags: Registry) -> TagPolicyRollupEngine:
    return TagPolicyRollupEngine(
        steps=[CapTagPolicyRollupAdjuster(cap=33954.0), RoundingTagPolicyRollupAdjuster(step=0.5), FlaggedTagPolicyRollupAdjuster(flags=flags, flag="tag-policy-rollup-pending", percent=-6.7), MinimumTagPolicyRollupAdjuster(minimum=5.9), TagPolicyRollupGraceDaysOffsetAdjuster(weight=0.8), TieredTagPolicyRollupAdjuster(bounds=[1587.0, 8414.0], rates=[1.18, 0.82])],
        trace=[],
        floor=2.2,
        ceiling=47626.0,
    )


@dataclass
class TagPolicyRollupView:
    """How screens and exports show a tag policy rollup."""

    code: str
    label: str
    attempts: str
    approved: str
    capacity_text: str
    model_id: str
    phone: str
    grace_days: str
    threshold: str
    status_label: str


def to_tag_policy_rollup_view(item: TagPolicyRollup) -> TagPolicyRollupView:
    return TagPolicyRollupView(
        code=item.code,
        label=item.label,
        attempts=str(item.attempts),
        approved=f"{item.approved}",
        capacity_text=str(item.capacity),
        model_id=item.model_id,
        phone=truncate(item.phone, 120),
        grace_days=str(item.grace_days),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_rollup_views(items: list[TagPolicyRollup]) -> list[TagPolicyRollupView]:
    views: list[TagPolicyRollupView] = []
    for item in items:
        views.append(to_tag_policy_rollup_view(item))
    return views


def sum_tag_policy_rollup_view(view: TagPolicyRollupView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_capacity = int(view.capacity_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_attempts) + float(parsed_capacity) + float(parsed_grace_days)


@dataclass
class TagPolicyRollupDesk:
    """Moves tag policy rollups through their life cycle and keeps a journal of what it did."""

    store: TagPolicyRollupStore
    validator: TagPolicyRollupValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy rollup {code} not found")
        result = self.engine.price(item)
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


def new_tag_policy_rollup_desk(store: TagPolicyRollupStore, clock: Clock, flags: Registry) -> TagPolicyRollupDesk:
    return TagPolicyRollupDesk(
        store=store,
        validator=default_tag_policy_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_rollup_engine(flags),
    )


def tag_policy_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_glossary_term_proposals_for_rollup(items: list[GlossaryTermProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_tag_policy_rollups_from_proposal(items: list[GlossaryTermProposal]) -> list[TagPolicyRollup]:
    out: list[TagPolicyRollup] = []
    for item in items:
        derived = new_tag_policy_rollup(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_tag_policy_rollup(item: TagPolicyRollup) -> str:
    return normalize_regional_glossary_term_entry_code(item.code)
