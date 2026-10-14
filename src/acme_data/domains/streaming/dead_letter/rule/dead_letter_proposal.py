"""Dead letter proposals: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.forecast.partition_plan_audit import (
    PartitionPlanAudit,
    partition_plan_audit_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterProposalStatus(StrEnum):
    """Where a dead letter proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeadLetterProposal:
    """One dead letter proposal, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    notes: str
    weight: float
    status: DeadLetterProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterProposalStatus) -> bool:
        match self.status:
            case DeadLetterProposalStatus.REQUESTED:
                match next_:
                    case DeadLetterProposalStatus.GRANTED | DeadLetterProposalStatus.REVOKED:
                        return True
                return False
            case DeadLetterProposalStatus.GRANTED:
                match next_:
                    case DeadLetterProposalStatus.REVOKED | DeadLetterProposalStatus.EXPIRED:
                        return True
                return False
            case DeadLetterProposalStatus.REVOKED:
                return next_ == DeadLetterProposalStatus.EXPIRED
        return False

    def move_to(self, next_: DeadLetterProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dead letter proposal'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> DeadLetterProposal:
        return DeadLetterProposal(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            notes=self.notes,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_proposal(code: str, title: str) -> DeadLetterProposal:
    """Starts a dead letter proposal in status requested."""
    return DeadLetterProposal(
        code=code,
        title=title,
        job_id="",
        notes="",
        weight=0.0,
        status=DeadLetterProposalStatus.REQUESTED,
    )


class DeadLetterProposalRule(Protocol):
    """A rule a dead letter proposal must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterProposal) -> list[str]: ...


@dataclass
class DeadLetterProposalCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterProposalRequiredNotesRule:
    message: str

    def check(self, item: DeadLetterProposal) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterProposalRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DeadLetterProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class DeadLetterProposalNotesLengthRule:
    max_length: int

    def check(self, item: DeadLetterProposal) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterProposalWeightRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterProposal) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterProposalValidator:
    """Runs every rule of a dead letter proposal."""

    rules: list[DeadLetterProposalRule]

    def validate(self, item: DeadLetterProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_proposal_validator() -> DeadLetterProposalValidator:
    return DeadLetterProposalValidator(
        rules=[DeadLetterProposalCodePrefixRule(prefix="X"), DeadLetterProposalRequiredNotesRule(message="dead letter proposal needs an entry"), DeadLetterProposalRequiredCodeRule(message="dead letter proposal needs this field"), DeadLetterProposalAllowedTitleRule(allowed=["seasonal", "scheduled"]), DeadLetterProposalNotesLengthRule(max_length=86400), DeadLetterProposalWeightRangeRule(min=5.3, max=513.1)],
    )


class DeadLetterProposalStore(Protocol):
    """Keeps dead letter proposals by code."""

    def find(self, code: str) -> DeadLetterProposal | None: ...

    def save(self, item: DeadLetterProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterProposal]: ...


@dataclass
class MemoryDeadLetterProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterProposal]
    order: list[str]

    def find(self, code: str) -> DeadLetterProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterProposal) -> None:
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

    def list(self) -> list[DeadLetterProposal]:
        out: list[DeadLetterProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_proposal_store() -> DeadLetterProposalStore:
    return MemoryDeadLetterProposalStore(items={}, order=[])


@dataclass
class CachedDeadLetterProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterProposalStore
    entries: dict[str, DeadLetterProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterProposal]:
        return self.inner.list()


def new_cached_dead_letter_proposal_store(
    inner: MemoryDeadLetterProposalStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterProposalStore:
    return CachedDeadLetterProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterProposalQuery:
    """Selects dead letter proposals. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterProposal]) -> list[DeadLetterProposal]:
        matched: list[DeadLetterProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_proposals(
    store: DeadLetterProposalStore,
    query: DeadLetterProposalQuery,
) -> list[DeadLetterProposal]:
    return query.apply(store.list())


class DeadLetterProposalFactor(Protocol):
    """One step of the dead letter proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterProposal, value: float) -> float: ...


@dataclass
class MinimumDeadLetterProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleDeadLetterProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeadLetterProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDeadLetterProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDeadLetterProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeadLetterProposalWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: DeadLetterProposal, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class FlaggedDeadLetterProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterProposalEngine:
    """Runs the dead letter proposal steps in order and keeps a trace of each."""

    steps: list[DeadLetterProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_proposal_engine(flags: Registry) -> DeadLetterProposalEngine:
    return DeadLetterProposalEngine(
        steps=[MinimumDeadLetterProposalAdjuster(minimum=4.0), TitleDeadLetterProposalAdjuster(factors={"central": 1.24, "online": 0.85, "west": 1.31}), CapDeadLetterProposalAdjuster(cap=41134.0), TieredDeadLetterProposalAdjuster(bounds=[4226.0, 5883.0, 7027.0, 7075.0], rates=[1.11, 1.06, 0.89, 1.01]), DeadLetterProposalWeightOffsetAdjuster(weight=0.39), FlaggedDeadLetterProposalAdjuster(flags=flags, flag="dead-letter-proposal-default", percent=9.6)],
        trace=[],
        floor=1.1,
        ceiling=97073.0,
    )


@dataclass
class DeadLetterProposalView:
    """How screens and exports show a dead letter proposal."""

    code: str
    title: str
    job_id_text: str
    notes: str
    weight: str
    status_label: str


def to_dead_letter_proposal_view(item: DeadLetterProposal) -> DeadLetterProposalView:
    return DeadLetterProposalView(
        code=item.code,
        title=item.title,
        job_id_text=item.job_id,
        notes=item.notes,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_proposal_views(items: list[DeadLetterProposal]) -> list[DeadLetterProposalView]:
    views: list[DeadLetterProposalView] = []
    for item in items:
        views.append(to_dead_letter_proposal_view(item))
    return views


def sum_dead_letter_proposal_view(view: DeadLetterProposalView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class DeadLetterProposalReport:
    """Totals of dead letter proposals by title."""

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


def build_dead_letter_proposal_report(
    title: str,
    items: list[DeadLetterProposal],
    clock: Clock,
) -> DeadLetterProposalReport:
    groups: dict[str, list[DeadLetterProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DeadLetterProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterProposalManager:
    """Moves dead letter proposals through their life cycle and keeps a journal of what it did."""

    store: DeadLetterProposalStore
    validator: DeadLetterProposalValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter proposal {code} not found")
        result = self.engine.run(item)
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


def new_dead_letter_proposal_manager(
    store: DeadLetterProposalStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterProposalManager:
    return DeadLetterProposalManager(
        store=store,
        validator=default_dead_letter_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_proposal_engine(flags),
    )


def normalize_dead_letter_proposal_code(code: str) -> str:
    """Puts a dead letter proposal code in its canonical DLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLP-"):
        return clean
    return f"DLP-{clean.replace(' ', '-')}"


def merge_dead_letter_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_partition_plan_audits_for_proposal(items: list[PartitionPlanAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_dead_letter_proposals_from_audit(items: list[PartitionPlanAudit]) -> list[DeadLetterProposal]:
    out: list[DeadLetterProposal] = []
    for item in items:
        derived = new_dead_letter_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_dead_letter_proposal(item: DeadLetterProposal) -> str:
    return partition_plan_audit_bucket(item.measured_value())
