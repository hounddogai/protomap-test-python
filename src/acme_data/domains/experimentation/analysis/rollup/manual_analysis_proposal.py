"""Manual analysis proposals: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_digest.lenient_experiment_summary import (
    LenientExperimentSummary,
)
from acme_data.domains.experimentation.experiment.experiment_digest.primary_experiment_checkpoint import (
    primary_experiment_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualAnalysisProposalStatus(StrEnum):
    """Where a manual analysis proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualAnalysisProposal:
    """One manual analysis proposal, with what the planners need to act on it."""

    code: str
    name: str
    reviewer: str
    ceiling: float
    model_id: str
    status: ManualAnalysisProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisProposalStatus) -> bool:
        match self.status:
            case ManualAnalysisProposalStatus.REQUESTED:
                match next_:
                    case ManualAnalysisProposalStatus.GRANTED:
                        return True
                return False
            case ManualAnalysisProposalStatus.GRANTED:
                return next_ == ManualAnalysisProposalStatus.REVOKED or next_ == ManualAnalysisProposalStatus.EXPIRED
            case ManualAnalysisProposalStatus.REVOKED:
                match next_:
                    case ManualAnalysisProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAnalysisProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual analysis proposal'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> ManualAnalysisProposal:
        return ManualAnalysisProposal(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            ceiling=self.ceiling,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_analysis_proposal(code: str, name: str) -> ManualAnalysisProposal:
    """Starts a manual analysis proposal in status requested."""
    return ManualAnalysisProposal(
        code=code,
        name=name,
        reviewer="",
        ceiling=0.0,
        model_id="",
        status=ManualAnalysisProposalStatus.REQUESTED,
    )


class ManualAnalysisProposalRule(Protocol):
    """A rule a manual analysis proposal must pass. Check returns its problems, or none."""

    def check(self, item: ManualAnalysisProposal) -> list[str]: ...


@dataclass
class ManualAnalysisProposalRequiredCodeRule:
    message: str

    def check(self, item: ManualAnalysisProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAnalysisProposalCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualAnalysisProposal) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualAnalysisProposalRequiredNameRule:
    message: str

    def check(self, item: ManualAnalysisProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAnalysisProposalModelIdLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisProposal) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisProposalNameLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisProposalValidator:
    """Runs every rule of a manual analysis proposal."""

    rules: list[ManualAnalysisProposalRule]

    def validate(self, item: ManualAnalysisProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAnalysisProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAnalysisProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_analysis_proposal_validator() -> ManualAnalysisProposalValidator:
    return ManualAnalysisProposalValidator(
        rules=[ManualAnalysisProposalRequiredCodeRule(message="manual analysis proposal needs an entry"), ManualAnalysisProposalCeilingRangeRule(min=1.2, max=881.8), ManualAnalysisProposalRequiredNameRule(message="manual analysis proposal needs a value"), ManualAnalysisProposalModelIdLengthRule(max_length=32), ManualAnalysisProposalNameLengthRule(max_length=16)],
    )


class ManualAnalysisProposalStore(Protocol):
    """Keeps manual analysis proposals by code."""

    def find(self, code: str) -> ManualAnalysisProposal | None: ...

    def save(self, item: ManualAnalysisProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAnalysisProposal]: ...


@dataclass
class MemoryManualAnalysisProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAnalysisProposal]
    order: list[str]

    def find(self, code: str) -> ManualAnalysisProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAnalysisProposal) -> None:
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

    def list(self) -> list[ManualAnalysisProposal]:
        out: list[ManualAnalysisProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_analysis_proposal_store() -> ManualAnalysisProposalStore:
    return MemoryManualAnalysisProposalStore(items={}, order=[])


@dataclass
class CachedManualAnalysisProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAnalysisProposalStore
    entries: dict[str, ManualAnalysisProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAnalysisProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAnalysisProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAnalysisProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAnalysisProposal]:
        return self.inner.list()


def new_cached_manual_analysis_proposal_store(
    inner: MemoryManualAnalysisProposalStore,
    ttl: int,
    clock: Clock,
) -> ManualAnalysisProposalStore:
    return CachedManualAnalysisProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAnalysisProposalQuery:
    """Selects manual analysis proposals. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAnalysisProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAnalysisProposal]) -> list[ManualAnalysisProposal]:
        matched: list[ManualAnalysisProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_analysis_proposals(
    store: ManualAnalysisProposalStore,
    query: ManualAnalysisProposalQuery,
) -> list[ManualAnalysisProposal]:
    return query.apply(store.list())


@dataclass
class ManualAnalysisProposalReport:
    """Totals of manual analysis proposals by name."""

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


def build_manual_analysis_proposal_report(
    title: str,
    items: list[ManualAnalysisProposal],
    clock: Clock,
) -> ManualAnalysisProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualAnalysisProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualAnalysisProposalWorkflow:
    """Moves manual analysis proposals through their life cycle and keeps a journal of what it did."""

    store: ManualAnalysisProposalStore
    validator: ManualAnalysisProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAnalysisProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAnalysisProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_manual_analysis_proposal_workflow(
    store: ManualAnalysisProposalStore,
    clock: Clock,
) -> ManualAnalysisProposalWorkflow:
    return ManualAnalysisProposalWorkflow(
        store=store,
        validator=default_manual_analysis_proposal_validator(),
        clock=clock,
        journal=[],
    )


def normalize_manual_analysis_proposal_code(code: str) -> str:
    """Puts a manual analysis proposal code in its canonical MAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MAP-"):
        return clean
    return f"MAP-{clean.replace(' ', '-')}"


def manual_analysis_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_lenient_experiment_summaries_for_proposal(items: list[LenientExperimentSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_manual_analysis_proposals_from_summary(
    items: list[LenientExperimentSummary],
) -> list[ManualAnalysisProposal]:
    out: list[ManualAnalysisProposal] = []
    for item in items:
        derived = new_manual_analysis_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_manual_analysis_proposal(item: ManualAnalysisProposal) -> str:
    return primary_experiment_checkpoint_bucket(item.measured_value())
