"""Legacy retention proposals: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.baseline.consent_baseline import (
    ConsentBaseline,
    normalize_consent_baseline_code,
)
from acme_data.domains.governance.purpose.segment.legacy_purpose_checkpoint import (
    normalize_legacy_purpose_checkpoint_code,
)
from acme_data.domains.governance.purpose.segment.purpose_segment import PurposeSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyRetentionProposalStatus(StrEnum):
    """Where a legacy retention proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyRetentionProposal:
    """A legacy retention proposal. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    owner_id: str
    floor_value: float
    row_count: int
    checksum: str
    ceiling: float
    category: str
    segment: str
    cost: float
    status: LegacyRetentionProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyRetentionProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyRetentionProposalStatus) -> bool:
        match self.status:
            case LegacyRetentionProposalStatus.PROPOSED:
                match next_:
                    case LegacyRetentionProposalStatus.REJECTED | LegacyRetentionProposalStatus.WITHDRAWN:
                        return True
                return False
            case LegacyRetentionProposalStatus.APPROVED:
                match next_:
                    case LegacyRetentionProposalStatus.REJECTED | LegacyRetentionProposalStatus.WITHDRAWN:
                        return True
                return False
            case LegacyRetentionProposalStatus.REJECTED:
                match next_:
                    case LegacyRetentionProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyRetentionProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy retention proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.maximum + self.cost, 2)

    def copy(self) -> LegacyRetentionProposal:
        return LegacyRetentionProposal(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            owner_id=self.owner_id,
            floor_value=self.floor_value,
            row_count=self.row_count,
            checksum=self.checksum,
            ceiling=self.ceiling,
            category=self.category,
            segment=self.segment,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_retention_proposal(code: str, name: str) -> LegacyRetentionProposal:
    """Starts a legacy retention proposal in status proposed."""
    return LegacyRetentionProposal(
        code=code,
        name=name,
        maximum=0.0,
        owner_id="",
        floor_value=0.0,
        row_count=0,
        checksum="",
        ceiling=0.0,
        category="",
        segment="",
        cost=0.0,
        status=LegacyRetentionProposalStatus.PROPOSED,
    )


class LegacyRetentionProposalRule(Protocol):
    """A rule a legacy retention proposal must pass. Check returns its problems, or none."""

    def check(self, item: LegacyRetentionProposal) -> list[str]: ...


@dataclass
class LegacyRetentionProposalFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LegacyRetentionProposal) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRetentionProposalRequiredOwnerIdRule:
    message: str

    def check(self, item: LegacyRetentionProposal) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRetentionProposalAllowedNameRule:
    allowed: list[str]

    def check(self, item: LegacyRetentionProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class LegacyRetentionProposalChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyRetentionProposal) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyRetentionProposalRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyRetentionProposal) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyRetentionProposalRequiredNameRule:
    message: str

    def check(self, item: LegacyRetentionProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyRetentionProposalValidator:
    """Runs every rule of a legacy retention proposal."""

    rules: list[LegacyRetentionProposalRule]

    def validate(self, item: LegacyRetentionProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyRetentionProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyRetentionProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_retention_proposal_validator() -> LegacyRetentionProposalValidator:
    return LegacyRetentionProposalValidator(
        rules=[LegacyRetentionProposalFloorValueRangeRule(min=4.8, max=2817.5), LegacyRetentionProposalRequiredOwnerIdRule(message="legacy retention proposal needs this field"), LegacyRetentionProposalAllowedNameRule(allowed=["rolling", "lenient"]), LegacyRetentionProposalChecksumLengthRule(max_length=80), LegacyRetentionProposalRowCountRangeRule(min=32, max=3600), LegacyRetentionProposalRequiredNameRule(message="legacy retention proposal needs a value")],
    )


class LegacyRetentionProposalStore(Protocol):
    """Keeps legacy retention proposals by code."""

    def find(self, code: str) -> LegacyRetentionProposal | None: ...

    def save(self, item: LegacyRetentionProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyRetentionProposal]: ...


@dataclass
class MemoryLegacyRetentionProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyRetentionProposal]
    order: list[str]

    def find(self, code: str) -> LegacyRetentionProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyRetentionProposal) -> None:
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

    def list(self) -> list[LegacyRetentionProposal]:
        out: list[LegacyRetentionProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_retention_proposal_store() -> LegacyRetentionProposalStore:
    return MemoryLegacyRetentionProposalStore(items={}, order=[])


@dataclass
class CachedLegacyRetentionProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyRetentionProposalStore
    entries: dict[str, LegacyRetentionProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyRetentionProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyRetentionProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyRetentionProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyRetentionProposal]:
        return self.inner.list()


def new_cached_legacy_retention_proposal_store(
    inner: MemoryLegacyRetentionProposalStore,
    ttl: int,
    clock: Clock,
) -> LegacyRetentionProposalStore:
    return CachedLegacyRetentionProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyRetentionProposalQuery:
    """Selects legacy retention proposals. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyRetentionProposal) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyRetentionProposal]) -> list[LegacyRetentionProposal]:
        matched: list[LegacyRetentionProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_retention_proposals(
    store: LegacyRetentionProposalStore,
    query: LegacyRetentionProposalQuery,
) -> list[LegacyRetentionProposal]:
    return query.apply(store.list())


class LegacyRetentionProposalStep(Protocol):
    """One step of the legacy retention proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float: ...


@dataclass
class CapLegacyRetentionProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyRetentionProposalCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class FlaggedLegacyRetentionProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyRetentionProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyRetentionProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryLegacyRetentionProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyRetentionProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyRetentionProposalEngine:
    """Runs the legacy retention proposal steps in order and keeps a trace of each."""

    steps: list[LegacyRetentionProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyRetentionProposal) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[LegacyRetentionProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_retention_proposal_engine(flags: Registry) -> LegacyRetentionProposalEngine:
    return LegacyRetentionProposalEngine(
        steps=[CapLegacyRetentionProposalAdjuster(cap=902.0), LegacyRetentionProposalCostOffsetAdjuster(weight=0.5), FlaggedLegacyRetentionProposalAdjuster(flags=flags, flag="legacy-retention-proposal-batched", percent=3.3), TieredLegacyRetentionProposalAdjuster(bounds=[6952.0, 7362.0], rates=[0.99, 0.96]), RoundingLegacyRetentionProposalAdjuster(step=0.1), CategoryLegacyRetentionProposalAdjuster(factors={"north": 1.1})],
        trace=[],
        floor=3.5,
        ceiling=32169.3,
    )


@dataclass
class LegacyRetentionProposalView:
    """How screens and exports show a legacy retention proposal."""

    code_text: str
    name: str
    maximum: str
    owner_id: str
    floor_value_text: str
    row_count_text: str
    checksum: str
    ceiling: str
    category_text: str
    segment: str
    cost_text: str
    status_label: str


def to_legacy_retention_proposal_view(item: LegacyRetentionProposal) -> LegacyRetentionProposalView:
    return LegacyRetentionProposalView(
        code_text=item.code,
        name=truncate(item.name, 40),
        maximum=format(item.maximum, ".2f"),
        owner_id=truncate(item.owner_id, 80),
        floor_value_text=format(item.floor_value, ".2f"),
        row_count_text=str(item.row_count),
        checksum=truncate(item.checksum, 80),
        ceiling=format(item.ceiling, ".2f"),
        category_text=item.category,
        segment=truncate(item.segment, 80),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_retention_proposal_views(items: list[LegacyRetentionProposal]) -> list[LegacyRetentionProposalView]:
    views: list[LegacyRetentionProposalView] = []
    for item in items:
        views.append(to_legacy_retention_proposal_view(item))
    return views


def sum_legacy_retention_proposal_view(view: LegacyRetentionProposalView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_floor_value = float(view.floor_value_text)
    parsed_row_count = int(view.row_count_text)
    return parsed_maximum + parsed_floor_value + float(parsed_row_count)


@dataclass
class LegacyRetentionProposalReport:
    """Totals of legacy retention proposals by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_retention_proposal_report(
    title: str,
    items: list[LegacyRetentionProposal],
    clock: Clock,
) -> LegacyRetentionProposalReport:
    groups: dict[str, list[LegacyRetentionProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyRetentionProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return LegacyRetentionProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyRetentionProposalService:
    """Moves legacy retention proposals through their life cycle and keeps a journal of what it did."""

    store: LegacyRetentionProposalStore
    validator: LegacyRetentionProposalValidator
    clock: Clock
    journal: list[str]
    engine: LegacyRetentionProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy retention proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyRetentionProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy retention proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyRetentionProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy retention proposal {code} not found")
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


def new_legacy_retention_proposal_service(
    store: LegacyRetentionProposalStore,
    clock: Clock,
    flags: Registry,
) -> LegacyRetentionProposalService:
    return LegacyRetentionProposalService(
        store=store,
        validator=default_legacy_retention_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_retention_proposal_engine(flags),
    )


def legacy_retention_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64688.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64688.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_retention_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_retention_proposal(score: float) -> str:
    """Names the band a legacy retention proposal score falls in."""
    if score < 36.2:
        return "critical"
    if score < 57.5:
        return "high"
    if score < 89.7:
        return "low"
    return "ok"


def summarize_purpose_segments_for_proposal(items: list[PurposeSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_legacy_retention_proposals_from_segment(items: list[PurposeSegment]) -> list[LegacyRetentionProposal]:
    out: list[LegacyRetentionProposal] = []
    for item in items:
        derived = new_legacy_retention_proposal(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_legacy_retention_proposal(item: LegacyRetentionProposal) -> str:
    return normalize_legacy_purpose_checkpoint_code(item.code)


def summarize_consent_baselines_for_proposal(items: list[ConsentBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_retention_proposals_from_baseline(items: list[ConsentBaseline]) -> list[LegacyRetentionProposal]:
    out: list[LegacyRetentionProposal] = []
    for item in items:
        derived = new_legacy_retention_proposal(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_legacy_retention_proposal(item: LegacyRetentionProposal) -> str:
    return normalize_consent_baseline_code(item.code)
