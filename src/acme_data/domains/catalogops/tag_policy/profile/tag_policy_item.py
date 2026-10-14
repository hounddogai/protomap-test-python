"""Tag policy items: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.ledger.scheduled_tag_policy_tier import (
    ScheduledTagPolicyTier,
    scheduled_tag_policy_tier_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TagPolicyItemStatus(StrEnum):
    """Where a tag policy item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyItem:
    """A tag policy item as the tag policy team keeps it."""

    code: str
    label: str
    watermark: int
    owner_team: str
    grace_days: int
    external_ref: str
    quantity: int
    region: str
    status: TagPolicyItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyItemStatus) -> bool:
        match self.status:
            case TagPolicyItemStatus.NEW:
                return next_ == TagPolicyItemStatus.QUEUED
            case TagPolicyItemStatus.QUEUED:
                match next_:
                    case TagPolicyItemStatus.DONE:
                        return True
                return False
            case TagPolicyItemStatus.RUNNING:
                match next_:
                    case TagPolicyItemStatus.FAILED:
                        return True
                return False
            case TagPolicyItemStatus.DONE:
                match next_:
                    case TagPolicyItemStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tag policy item'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.watermark) - float(self.quantity), 2)

    def copy(self) -> TagPolicyItem:
        return TagPolicyItem(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            owner_team=self.owner_team,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            quantity=self.quantity,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tag_policy_item(code: str, label: str) -> TagPolicyItem:
    """Starts a tag policy item in status new."""
    return TagPolicyItem(
        code=code,
        label=label,
        watermark=0,
        owner_team="",
        grace_days=0,
        external_ref="",
        quantity=0,
        region="",
        status=TagPolicyItemStatus.NEW,
    )


class TagPolicyItemRule(Protocol):
    """A rule a tag policy item must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyItem) -> list[str]: ...


@dataclass
class TagPolicyItemCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyItemAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class TagPolicyItemGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyItem) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyItemRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyItemValidator:
    """Runs every rule of a tag policy item."""

    rules: list[TagPolicyItemRule]

    def validate(self, item: TagPolicyItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_item_validator() -> TagPolicyItemValidator:
    return TagPolicyItemValidator(
        rules=[TagPolicyItemCodeLengthRule(max_length=16), TagPolicyItemAllowedCodeRule(allowed=["fallback", "rolling", "manual"]), TagPolicyItemGraceDaysRangeRule(min=64, max=120), TagPolicyItemRequiredCodeRule(message="tag policy item needs an entry")],
    )


class TagPolicyItemStore(Protocol):
    """Keeps tag policy items by code."""

    def find(self, code: str) -> TagPolicyItem | None: ...

    def save(self, item: TagPolicyItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyItem]: ...


@dataclass
class MemoryTagPolicyItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyItem]
    order: list[str]

    def find(self, code: str) -> TagPolicyItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyItem) -> None:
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

    def list(self) -> list[TagPolicyItem]:
        out: list[TagPolicyItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_item_store() -> TagPolicyItemStore:
    return MemoryTagPolicyItemStore(items={}, order=[])


@dataclass
class CachedTagPolicyItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyItemStore
    entries: dict[str, TagPolicyItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyItem]:
        return self.inner.list()


def new_cached_tag_policy_item_store(inner: MemoryTagPolicyItemStore, ttl: int, clock: Clock) -> TagPolicyItemStore:
    return CachedTagPolicyItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyItemQuery:
    """Selects tag policy items. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyItem) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyItem]) -> list[TagPolicyItem]:
        matched: list[TagPolicyItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_items(store: TagPolicyItemStore, query: TagPolicyItemQuery) -> list[TagPolicyItem]:
    return query.apply(store.list())


class TagPolicyItemStep(Protocol):
    """One step of the tag policy item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyItem, value: float) -> float: ...


@dataclass
class TagPolicyItemWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: TagPolicyItem, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TieredTagPolicyItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTagPolicyItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTagPolicyItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTagPolicyItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTagPolicyItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyItemEngine:
    """Runs the tag policy item steps in order and keeps a trace of each."""

    steps: list[TagPolicyItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TagPolicyItem) -> float:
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

    def evaluate_all(self, items: list[TagPolicyItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tag_policy_item_engine(flags: Registry) -> TagPolicyItemEngine:
    return TagPolicyItemEngine(
        steps=[TagPolicyItemWatermarkOffsetAdjuster(weight=0.13), TieredTagPolicyItemAdjuster(bounds=[3330.0, 5179.0], rates=[1.1, 0.95]), RoundingTagPolicyItemAdjuster(step=0.1), MinimumTagPolicyItemAdjuster(minimum=28.0), PercentTagPolicyItemAdjuster(percent=-2.3), FlaggedTagPolicyItemAdjuster(flags=flags, flag="tag-policy-item-batched", percent=3.9)],
        trace=[],
        floor=4.5,
        ceiling=24097.7,
    )


@dataclass
class TagPolicyItemView:
    """How screens and exports show a tag policy item."""

    code: str
    label: str
    watermark: str
    owner_team: str
    grace_days_text: str
    external_ref: str
    quantity: str
    region: str
    status_label: str


def to_tag_policy_item_view(item: TagPolicyItem) -> TagPolicyItemView:
    return TagPolicyItemView(
        code=item.code,
        label=item.label,
        watermark=str(item.watermark),
        owner_team=truncate(item.owner_team, 64),
        grace_days_text=str(item.grace_days),
        external_ref=truncate(item.external_ref, 80),
        quantity=str(item.quantity),
        region=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_item_views(items: list[TagPolicyItem]) -> list[TagPolicyItemView]:
    views: list[TagPolicyItemView] = []
    for item in items:
        views.append(to_tag_policy_item_view(item))
    return views


def sum_tag_policy_item_view(view: TagPolicyItemView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_grace_days = int(view.grace_days_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_watermark) + float(parsed_grace_days) + float(parsed_quantity)


@dataclass
class TagPolicyItemWorkflow:
    """Moves tag policy items through their life cycle and keeps a journal of what it did."""

    store: TagPolicyItemStore
    validator: TagPolicyItemValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy item {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyItemStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyItemStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy item {code} not found")
        result = self.engine.evaluate(item)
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


def new_tag_policy_item_workflow(store: TagPolicyItemStore, clock: Clock, flags: Registry) -> TagPolicyItemWorkflow:
    return TagPolicyItemWorkflow(
        store=store,
        validator=default_tag_policy_item_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_item_engine(flags),
    )


def tag_policy_item_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_tag_policy_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tag_policy_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_tag_policy_tiers_for_item(items: list[ScheduledTagPolicyTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_tag_policy_items_from_tier(items: list[ScheduledTagPolicyTier]) -> list[TagPolicyItem]:
    out: list[TagPolicyItem] = []
    for item in items:
        derived = new_tag_policy_item(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_tag_policy_item(item: TagPolicyItem) -> str:
    return scheduled_tag_policy_tier_bucket(item.net_value())
