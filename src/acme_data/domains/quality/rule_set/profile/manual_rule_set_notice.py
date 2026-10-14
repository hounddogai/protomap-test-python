"""Manual rule set notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ManualRuleSetNoticeStatus(StrEnum):
    """Where a manual rule set notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualRuleSetNotice:
    """A manual rule set notice as the rule set team keeps it."""

    code: str
    label: str
    visible: bool
    weight: float
    version: int
    notes: str
    archived: bool
    country: str
    status: ManualRuleSetNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRuleSetNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualRuleSetNoticeStatus) -> bool:
        match self.status:
            case ManualRuleSetNoticeStatus.PROPOSED:
                match next_:
                    case ManualRuleSetNoticeStatus.APPROVED:
                        return True
                return False
            case ManualRuleSetNoticeStatus.APPROVED:
                return next_ == ManualRuleSetNoticeStatus.REJECTED
            case ManualRuleSetNoticeStatus.REJECTED:
                return next_ == ManualRuleSetNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualRuleSetNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rule set notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'manual rule set notice'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.version) - self.weight, 2)

    def copy(self) -> ManualRuleSetNotice:
        return ManualRuleSetNotice(
            code=self.code,
            label=self.label,
            visible=self.visible,
            weight=self.weight,
            version=self.version,
            notes=self.notes,
            archived=self.archived,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_rule_set_notice(code: str, label: str) -> ManualRuleSetNotice:
    """Starts a manual rule set notice in status proposed."""
    return ManualRuleSetNotice(
        code=code,
        label=label,
        visible=False,
        weight=0.0,
        version=0,
        notes="",
        archived=False,
        country="",
        status=ManualRuleSetNoticeStatus.PROPOSED,
    )


class ManualRuleSetNoticeRule(Protocol):
    """A rule a manual rule set notice must pass. Check returns its problems, or none."""

    def check(self, item: ManualRuleSetNotice) -> list[str]: ...


@dataclass
class ManualRuleSetNoticeAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ManualRuleSetNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is expired"]
        return []


@dataclass
class ManualRuleSetNoticeRequiredNotesRule:
    message: str

    def check(self, item: ManualRuleSetNotice) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRuleSetNoticeVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualRuleSetNotice) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ManualRuleSetNoticeRequiredLabelRule:
    message: str

    def check(self, item: ManualRuleSetNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRuleSetNoticeVisibleGuardRule:
    limit: float

    def check(self, item: ManualRuleSetNotice) -> list[str]:
        if item.visible and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while visible"]
        return []


@dataclass
class ManualRuleSetNoticeValidator:
    """Runs every rule of a manual rule set notice."""

    rules: list[ManualRuleSetNoticeRule]

    def validate(self, item: ManualRuleSetNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRuleSetNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRuleSetNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rule_set_notice_validator() -> ManualRuleSetNoticeValidator:
    return ManualRuleSetNoticeValidator(
        rules=[ManualRuleSetNoticeAllowedNotesRule(allowed=[]), ManualRuleSetNoticeRequiredNotesRule(message="manual rule set notice needs an entry"), ManualRuleSetNoticeVersionRangeRule(min=32, max=86400), ManualRuleSetNoticeRequiredLabelRule(message="manual rule set notice needs an entry"), ManualRuleSetNoticeVisibleGuardRule(limit=5.8)],
    )


class ManualRuleSetNoticeStore(Protocol):
    """Keeps manual rule set notices by code."""

    def find(self, code: str) -> ManualRuleSetNotice | None: ...

    def save(self, item: ManualRuleSetNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRuleSetNotice]: ...


@dataclass
class MemoryManualRuleSetNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRuleSetNotice]
    order: list[str]

    def find(self, code: str) -> ManualRuleSetNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRuleSetNotice) -> None:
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

    def list(self) -> list[ManualRuleSetNotice]:
        out: list[ManualRuleSetNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rule_set_notice_store() -> ManualRuleSetNoticeStore:
    return MemoryManualRuleSetNoticeStore(items={}, order=[])


@dataclass
class CachedManualRuleSetNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRuleSetNoticeStore
    entries: dict[str, ManualRuleSetNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRuleSetNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRuleSetNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRuleSetNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRuleSetNotice]:
        return self.inner.list()


def new_cached_manual_rule_set_notice_store(
    inner: MemoryManualRuleSetNoticeStore,
    ttl: int,
    clock: Clock,
) -> ManualRuleSetNoticeStore:
    return CachedManualRuleSetNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRuleSetNoticeQuery:
    """Selects manual rule set notices. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRuleSetNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRuleSetNotice]) -> list[ManualRuleSetNotice]:
        matched: list[ManualRuleSetNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rule_set_notices(
    store: ManualRuleSetNoticeStore,
    query: ManualRuleSetNoticeQuery,
) -> list[ManualRuleSetNotice]:
    return query.apply(store.list())


class ManualRuleSetNoticeAdjuster(Protocol):
    """One step of the manual rule set notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRuleSetNotice, value: float) -> float: ...


@dataclass
class TieredManualRuleSetNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRuleSetNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualRuleSetNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRuleSetNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualRuleSetNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualRuleSetNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualRuleSetNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRuleSetNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualRuleSetNoticeEngine:
    """Runs the manual rule set notice steps in order and keeps a trace of each."""

    steps: list[ManualRuleSetNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualRuleSetNotice) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRuleSetNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_rule_set_notice_engine(flags: Registry) -> ManualRuleSetNoticeEngine:
    return ManualRuleSetNoticeEngine(
        steps=[TieredManualRuleSetNoticeAdjuster(bounds=[5595.0, 5808.0], rates=[0.93, 1.17]), FlaggedManualRuleSetNoticeAdjuster(flags=flags, flag="manual-rule-set-notice-tiered", percent=1.3), PercentManualRuleSetNoticeAdjuster(percent=-19.9), RoundingManualRuleSetNoticeAdjuster(step=5.0)],
        trace=[],
        floor=2.2,
        ceiling=95009.1,
    )


@dataclass
class ManualRuleSetNoticeManager:
    """Moves manual rule set notices through their life cycle and keeps a journal of what it did."""

    store: ManualRuleSetNoticeStore
    validator: ManualRuleSetNoticeValidator
    clock: Clock
    journal: list[str]
    engine: ManualRuleSetNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rule set notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualRuleSetNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rule set notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualRuleSetNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rule set notice {code} not found")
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


def new_manual_rule_set_notice_manager(
    store: ManualRuleSetNoticeStore,
    clock: Clock,
    flags: Registry,
) -> ManualRuleSetNoticeManager:
    return ManualRuleSetNoticeManager(
        store=store,
        validator=default_manual_rule_set_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_rule_set_notice_engine(flags),
    )


def merge_manual_rule_set_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_rule_set_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
