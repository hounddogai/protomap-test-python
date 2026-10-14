"""Global rule set thresholds: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.proposal.legacy_quarantine_proposal import (
    LegacyQuarantineProposal,
    classify_legacy_quarantine_proposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalRuleSetThresholdStatus(StrEnum):
    """Where a global rule set threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalRuleSetThreshold:
    """A global rule set threshold. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    row_count: int
    duration_minutes: int
    archived: bool
    ratio: float
    summary: str
    margin: float
    currency: str
    discount: float
    status: GlobalRuleSetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetThresholdStatus) -> bool:
        match self.status:
            case GlobalRuleSetThresholdStatus.REQUESTED:
                return next_ == GlobalRuleSetThresholdStatus.GRANTED or next_ == GlobalRuleSetThresholdStatus.REVOKED
            case GlobalRuleSetThresholdStatus.GRANTED:
                match next_:
                    case GlobalRuleSetThresholdStatus.REVOKED | GlobalRuleSetThresholdStatus.EXPIRED:
                        return True
                return False
            case GlobalRuleSetThresholdStatus.REVOKED:
                return next_ == GlobalRuleSetThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalRuleSetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(self.ratio * float(self.duration_minutes), 2)

    def copy(self) -> GlobalRuleSetThreshold:
        return GlobalRuleSetThreshold(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            archived=self.archived,
            ratio=self.ratio,
            summary=self.summary,
            margin=self.margin,
            currency=self.currency,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_rule_set_threshold(code: str, title: str) -> GlobalRuleSetThreshold:
    """Starts a global rule set threshold in status requested."""
    return GlobalRuleSetThreshold(
        code=code,
        title=title,
        checksum="",
        row_count=0,
        duration_minutes=0,
        archived=False,
        ratio=0.0,
        summary="",
        margin=0.0,
        currency="",
        discount=0.0,
        status=GlobalRuleSetThresholdStatus.REQUESTED,
    )


class GlobalRuleSetThresholdRule(Protocol):
    """A rule a global rule set threshold must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetThreshold) -> list[str]: ...


@dataclass
class GlobalRuleSetThresholdDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRuleSetThreshold) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GlobalRuleSetThresholdArchivedGuardRule:
    limit: int

    def check(self, item: GlobalRuleSetThreshold) -> list[str]:
        if item.archived and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalRuleSetThresholdRequiredChecksumRule:
    message: str

    def check(self, item: GlobalRuleSetThreshold) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetThresholdValidator:
    """Runs every rule of a global rule set threshold."""

    rules: list[GlobalRuleSetThresholdRule]

    def validate(self, item: GlobalRuleSetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRuleSetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_threshold_validator() -> GlobalRuleSetThresholdValidator:
    return GlobalRuleSetThresholdValidator(
        rules=[GlobalRuleSetThresholdDurationMinutesRangeRule(min=64, max=255), GlobalRuleSetThresholdArchivedGuardRule(limit=86400), GlobalRuleSetThresholdRequiredChecksumRule(message="global rule set threshold needs an entry")],
    )


class GlobalRuleSetThresholdStore(Protocol):
    """Keeps global rule set thresholds by code."""

    def find(self, code: str) -> GlobalRuleSetThreshold | None: ...

    def save(self, item: GlobalRuleSetThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRuleSetThreshold]: ...


@dataclass
class MemoryGlobalRuleSetThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRuleSetThreshold]
    order: list[str]

    def find(self, code: str) -> GlobalRuleSetThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRuleSetThreshold) -> None:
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

    def list(self) -> list[GlobalRuleSetThreshold]:
        out: list[GlobalRuleSetThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_rule_set_threshold_store() -> GlobalRuleSetThresholdStore:
    return MemoryGlobalRuleSetThresholdStore(items={}, order=[])


@dataclass
class CachedGlobalRuleSetThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRuleSetThresholdStore
    entries: dict[str, GlobalRuleSetThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRuleSetThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRuleSetThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRuleSetThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRuleSetThreshold]:
        return self.inner.list()


def new_cached_global_rule_set_threshold_store(
    inner: MemoryGlobalRuleSetThresholdStore,
    ttl: int,
    clock: Clock,
) -> GlobalRuleSetThresholdStore:
    return CachedGlobalRuleSetThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRuleSetThresholdQuery:
    """Selects global rule set thresholds. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRuleSetThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRuleSetThreshold]) -> list[GlobalRuleSetThreshold]:
        matched: list[GlobalRuleSetThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_rule_set_thresholds(
    store: GlobalRuleSetThresholdStore,
    query: GlobalRuleSetThresholdQuery,
) -> list[GlobalRuleSetThreshold]:
    return query.apply(store.list())


class GlobalRuleSetThresholdModifier(Protocol):
    """One step of the global rule set threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRuleSetThreshold, value: float) -> float: ...


@dataclass
class CapGlobalRuleSetThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalRuleSetThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalRuleSetThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalRuleSetThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalRuleSetThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRuleSetThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalRuleSetThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalRuleSetThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalRuleSetThresholdDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: GlobalRuleSetThreshold, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class GlobalRuleSetThresholdEngine:
    """Runs the global rule set threshold steps in order and keeps a trace of each."""

    steps: list[GlobalRuleSetThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalRuleSetThreshold) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRuleSetThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_rule_set_threshold_engine() -> GlobalRuleSetThresholdEngine:
    return GlobalRuleSetThresholdEngine(
        steps=[CapGlobalRuleSetThresholdAdjuster(cap=39282.0), MinimumGlobalRuleSetThresholdAdjuster(minimum=36.8), RoundingGlobalRuleSetThresholdAdjuster(step=1.0), PercentGlobalRuleSetThresholdAdjuster(percent=-14.2), GlobalRuleSetThresholdDurationMinutesOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=3.1,
        ceiling=89405.9,
    )


@dataclass
class GlobalRuleSetThresholdReport:
    """Totals of global rule set thresholds by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_global_rule_set_threshold_report(
    title: str,
    items: list[GlobalRuleSetThreshold],
    clock: Clock,
) -> GlobalRuleSetThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalRuleSetThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalRuleSetThresholdService:
    """Moves global rule set thresholds through their life cycle and keeps a journal of what it did."""

    store: GlobalRuleSetThresholdStore
    validator: GlobalRuleSetThresholdValidator
    clock: Clock
    journal: list[str]
    engine: GlobalRuleSetThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRuleSetThresholdStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRuleSetThresholdStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global rule set threshold {code} not found")
        result = self.engine.run(item)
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


def new_global_rule_set_threshold_service(
    store: GlobalRuleSetThresholdStore,
    clock: Clock,
) -> GlobalRuleSetThresholdService:
    return GlobalRuleSetThresholdService(
        store=store,
        validator=default_global_rule_set_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_global_rule_set_threshold_engine(),
    )


def global_rule_set_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96111.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96111.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_rule_set_threshold_code(code: str) -> str:
    """Puts a global rule set threshold code in its canonical GRST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRST-"):
        return clean
    return f"GRST-{clean.replace(' ', '-')}"


def summarize_legacy_quarantine_proposals_for_threshold(items: list[LegacyQuarantineProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_rule_set_thresholds_from_proposal(
    items: list[LegacyQuarantineProposal],
) -> list[GlobalRuleSetThreshold]:
    out: list[GlobalRuleSetThreshold] = []
    for item in items:
        derived = new_global_rule_set_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_global_rule_set_threshold(item: GlobalRuleSetThreshold) -> str:
    return classify_legacy_quarantine_proposal(item.projected_value())
