"""Primary consent milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.record_item.lenient_retention_digest import LenientRetentionDigest
from acme_data.domains.governance.retention.record_item.lenient_retention_draft import (
    lenient_retention_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryConsentMilestoneStatus(StrEnum):
    """Where a primary consent milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryConsentMilestone:
    """A primary consent milestone as the consent team keeps it."""

    code: str
    title: str
    priority: int
    maximum: float
    bytes_scanned: int
    checksum: str
    status: PrimaryConsentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsentMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsentMilestoneStatus) -> bool:
        match self.status:
            case PrimaryConsentMilestoneStatus.DRAFT:
                match next_:
                    case PrimaryConsentMilestoneStatus.SUSPENDED:
                        return True
                return False
            case PrimaryConsentMilestoneStatus.PENDING:
                return next_ == PrimaryConsentMilestoneStatus.ACTIVE
            case PrimaryConsentMilestoneStatus.ACTIVE:
                match next_:
                    case PrimaryConsentMilestoneStatus.SUSPENDED | PrimaryConsentMilestoneStatus.CLOSED:
                        return True
                return False
            case PrimaryConsentMilestoneStatus.SUSPENDED:
                return next_ == PrimaryConsentMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryConsentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consent milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(self.maximum - float(self.priority), 2)

    def copy(self) -> PrimaryConsentMilestone:
        return PrimaryConsentMilestone(
            code=self.code,
            title=self.title,
            priority=self.priority,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_consent_milestone(code: str, title: str) -> PrimaryConsentMilestone:
    """Starts a primary consent milestone in status draft."""
    return PrimaryConsentMilestone(
        code=code,
        title=title,
        priority=0,
        maximum=0.0,
        bytes_scanned=0,
        checksum="",
        status=PrimaryConsentMilestoneStatus.DRAFT,
    )


class PrimaryConsentMilestoneRule(Protocol):
    """A rule a primary consent milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsentMilestone) -> list[str]: ...


@dataclass
class PrimaryConsentMilestoneBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryConsentMilestone) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsentMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryConsentMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsentMilestoneRequiredChecksumRule:
    message: str

    def check(self, item: PrimaryConsentMilestone) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsentMilestoneRequiredTitleRule:
    message: str

    def check(self, item: PrimaryConsentMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsentMilestoneMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConsentMilestone) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsentMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryConsentMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsentMilestoneValidator:
    """Runs every rule of a primary consent milestone."""

    rules: list[PrimaryConsentMilestoneRule]

    def validate(self, item: PrimaryConsentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConsentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consent_milestone_validator() -> PrimaryConsentMilestoneValidator:
    return PrimaryConsentMilestoneValidator(
        rules=[PrimaryConsentMilestoneBytesScannedRangeRule(min=32, max=64), PrimaryConsentMilestoneTitleLengthRule(max_length=32), PrimaryConsentMilestoneRequiredChecksumRule(message="primary consent milestone needs a value"), PrimaryConsentMilestoneRequiredTitleRule(message="primary consent milestone needs this field"), PrimaryConsentMilestoneMaximumRangeRule(min=7.9, max=2128.0), PrimaryConsentMilestoneCodeLengthRule(max_length=32)],
    )


class PrimaryConsentMilestoneStore(Protocol):
    """Keeps primary consent milestones by code."""

    def find(self, code: str) -> PrimaryConsentMilestone | None: ...

    def save(self, item: PrimaryConsentMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsentMilestone]: ...


@dataclass
class MemoryPrimaryConsentMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsentMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryConsentMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsentMilestone) -> None:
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

    def list(self) -> list[PrimaryConsentMilestone]:
        out: list[PrimaryConsentMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consent_milestone_store() -> PrimaryConsentMilestoneStore:
    return MemoryPrimaryConsentMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryConsentMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsentMilestoneStore
    entries: dict[str, PrimaryConsentMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsentMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsentMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsentMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsentMilestone]:
        return self.inner.list()


def new_cached_primary_consent_milestone_store(
    inner: MemoryPrimaryConsentMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsentMilestoneStore:
    return CachedPrimaryConsentMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsentMilestoneQuery:
    """Selects primary consent milestones. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsentMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsentMilestone]) -> list[PrimaryConsentMilestone]:
        matched: list[PrimaryConsentMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consent_milestones(
    store: PrimaryConsentMilestoneStore,
    query: PrimaryConsentMilestoneQuery,
) -> list[PrimaryConsentMilestone]:
    return query.apply(store.list())


class PrimaryConsentMilestoneFactor(Protocol):
    """One step of the primary consent milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConsentMilestone, value: float) -> float: ...


@dataclass
class TitlePrimaryConsentMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryConsentMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryConsentMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryConsentMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryConsentMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryConsentMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryConsentMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryConsentMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryConsentMilestoneEngine:
    """Runs the primary consent milestone steps in order and keeps a trace of each."""

    steps: list[PrimaryConsentMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryConsentMilestone) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PrimaryConsentMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_consent_milestone_engine(flags: Registry) -> PrimaryConsentMilestoneEngine:
    return PrimaryConsentMilestoneEngine(
        steps=[TitlePrimaryConsentMilestoneAdjuster(factors={"west": 0.75}), PercentPrimaryConsentMilestoneAdjuster(percent=-8.0), TieredPrimaryConsentMilestoneAdjuster(bounds=[408.0, 1205.0, 9543.0], rates=[1.04, 1.07, 1.14]), FlaggedPrimaryConsentMilestoneAdjuster(flags=flags, flag="primary-consent-milestone-seasonal", percent=-4.5)],
        trace=[],
        floor=3.0,
        ceiling=60330.4,
    )


@dataclass
class PrimaryConsentMilestoneView:
    """How screens and exports show a primary consent milestone."""

    code: str
    title_text: str
    priority: str
    maximum_text: str
    bytes_scanned: str
    checksum_text: str
    status_label: str


def to_primary_consent_milestone_view(item: PrimaryConsentMilestone) -> PrimaryConsentMilestoneView:
    return PrimaryConsentMilestoneView(
        code=item.code,
        title_text=item.title,
        priority=str(item.priority),
        maximum_text=format(item.maximum, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        checksum_text=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_primary_consent_milestone_views(items: list[PrimaryConsentMilestone]) -> list[PrimaryConsentMilestoneView]:
    views: list[PrimaryConsentMilestoneView] = []
    for item in items:
        views.append(to_primary_consent_milestone_view(item))
    return views


def sum_primary_consent_milestone_view(view: PrimaryConsentMilestoneView) -> float:
    parsed_priority = int(view.priority)
    parsed_maximum = float(view.maximum_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_priority) + parsed_maximum + float(parsed_bytes_scanned)


@dataclass
class PrimaryConsentMilestoneReport:
    """Totals of primary consent milestones by title."""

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


def build_primary_consent_milestone_report(
    title: str,
    items: list[PrimaryConsentMilestone],
    clock: Clock,
) -> PrimaryConsentMilestoneReport:
    groups: dict[str, list[PrimaryConsentMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryConsentMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PrimaryConsentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryConsentMilestoneDesk:
    """Moves primary consent milestones through their life cycle and keeps a journal of what it did."""

    store: PrimaryConsentMilestoneStore
    validator: PrimaryConsentMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryConsentMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryConsentMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryConsentMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent milestone {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_consent_milestone_desk(
    store: PrimaryConsentMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryConsentMilestoneDesk:
    return PrimaryConsentMilestoneDesk(
        store=store,
        validator=default_primary_consent_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_consent_milestone_engine(flags),
    )


def normalize_primary_consent_milestone_code(code: str) -> str:
    """Puts a primary consent milestone code in its canonical PCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCM-"):
        return clean
    return f"PCM-{clean.replace(' ', '-')}"


def primary_consent_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def primary_consent_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13322.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13322.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_retention_digests_for_milestone(items: list[LenientRetentionDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_consent_milestones_from_digest(
    items: list[LenientRetentionDigest],
) -> list[PrimaryConsentMilestone]:
    out: list[PrimaryConsentMilestone] = []
    for item in items:
        derived = new_primary_consent_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_primary_consent_milestone(item: PrimaryConsentMilestone) -> float:
    return lenient_retention_draft_weight(6, True)
