"""Glossary term proposals: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlossaryTermProposalStatus(StrEnum):
    """Where a glossary term proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlossaryTermProposal:
    """One glossary term proposal, with what the planners need to act on it."""

    code: str
    label: str
    checksum: str
    active: bool
    amount: float
    updated_at: int
    job_id: str
    region: str
    score: float
    status: GlossaryTermProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermProposalStatus) -> bool:
        match self.status:
            case GlossaryTermProposalStatus.REQUESTED:
                return next_ == GlossaryTermProposalStatus.GRANTED
            case GlossaryTermProposalStatus.GRANTED:
                return next_ == GlossaryTermProposalStatus.REVOKED or next_ == GlossaryTermProposalStatus.EXPIRED
            case GlossaryTermProposalStatus.REVOKED:
                return next_ == GlossaryTermProposalStatus.EXPIRED
        return False

    def move_to(self, next_: GlossaryTermProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.amount * float(self.updated_at), 2)

    def copy(self) -> GlossaryTermProposal:
        return GlossaryTermProposal(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            active=self.active,
            amount=self.amount,
            updated_at=self.updated_at,
            job_id=self.job_id,
            region=self.region,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_proposal(code: str, label: str) -> GlossaryTermProposal:
    """Starts a glossary term proposal in status requested."""
    return GlossaryTermProposal(
        code=code,
        label=label,
        checksum="",
        active=False,
        amount=0.0,
        updated_at=0,
        job_id="",
        region="",
        score=0.0,
        status=GlossaryTermProposalStatus.REQUESTED,
    )


class GlossaryTermProposalRule(Protocol):
    """A rule a glossary term proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermProposal) -> list[str]: ...


@dataclass
class GlossaryTermProposalCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermProposalUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermProposal) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermProposalRequiredLabelRule:
    message: str

    def check(self, item: GlossaryTermProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermProposalLabelLengthRule:
    max_length: int

    def check(self, item: GlossaryTermProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermProposalRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermProposalValidator:
    """Runs every rule of a glossary term proposal."""

    rules: list[GlossaryTermProposalRule]

    def validate(self, item: GlossaryTermProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_proposal_validator() -> GlossaryTermProposalValidator:
    return GlossaryTermProposalValidator(
        rules=[GlossaryTermProposalCodePrefixRule(prefix="X"), GlossaryTermProposalUpdatedAtRangeRule(min=1000, max=3600), GlossaryTermProposalRequiredLabelRule(message="glossary term proposal needs a value"), GlossaryTermProposalLabelLengthRule(max_length=255), GlossaryTermProposalRequiredCodeRule(message="glossary term proposal needs an entry")],
    )


class GlossaryTermProposalStore(Protocol):
    """Keeps glossary term proposals by code."""

    def find(self, code: str) -> GlossaryTermProposal | None: ...

    def save(self, item: GlossaryTermProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermProposal]: ...


@dataclass
class MemoryGlossaryTermProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermProposal]
    order: list[str]

    def find(self, code: str) -> GlossaryTermProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermProposal) -> None:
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

    def list(self) -> list[GlossaryTermProposal]:
        out: list[GlossaryTermProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_proposal_store() -> GlossaryTermProposalStore:
    return MemoryGlossaryTermProposalStore(items={}, order=[])


@dataclass
class CachedGlossaryTermProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermProposalStore
    entries: dict[str, GlossaryTermProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermProposal]:
        return self.inner.list()


def new_cached_glossary_term_proposal_store(
    inner: MemoryGlossaryTermProposalStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermProposalStore:
    return CachedGlossaryTermProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermProposalQuery:
    """Selects glossary term proposals. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermProposal]) -> list[GlossaryTermProposal]:
        matched: list[GlossaryTermProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_proposals(
    store: GlossaryTermProposalStore,
    query: GlossaryTermProposalQuery,
) -> list[GlossaryTermProposal]:
    return query.apply(store.list())


@dataclass
class GlossaryTermProposalView:
    """How screens and exports show a glossary term proposal."""

    code: str
    label: str
    checksum: str
    active: str
    amount_text: str
    updated_at: str
    job_id: str
    region: str
    score_text: str
    status_label: str


def to_glossary_term_proposal_view(item: GlossaryTermProposal) -> GlossaryTermProposalView:
    return GlossaryTermProposalView(
        code=item.code,
        label=truncate(item.label, 64),
        checksum=item.checksum,
        active=f"{item.active}",
        amount_text=format(item.amount, ".2f"),
        updated_at=str(item.updated_at),
        job_id=truncate(item.job_id, 64),
        region=item.region,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_proposal_views(items: list[GlossaryTermProposal]) -> list[GlossaryTermProposalView]:
    views: list[GlossaryTermProposalView] = []
    for item in items:
        views.append(to_glossary_term_proposal_view(item))
    return views


def sum_glossary_term_proposal_view(view: GlossaryTermProposalView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_updated_at = int(view.updated_at)
    parsed_score = float(view.score_text)
    return parsed_amount + float(parsed_updated_at) + parsed_score


@dataclass
class GlossaryTermProposalReport:
    """Totals of glossary term proposals by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_glossary_term_proposal_report(
    title: str,
    items: list[GlossaryTermProposal],
    clock: Clock,
) -> GlossaryTermProposalReport:
    groups: dict[str, list[GlossaryTermProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return GlossaryTermProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermProposalCoordinator:
    """Moves glossary term proposals through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermProposalStore
    validator: GlossaryTermProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_glossary_term_proposal_coordinator(
    store: GlossaryTermProposalStore,
    clock: Clock,
) -> GlossaryTermProposalCoordinator:
    return GlossaryTermProposalCoordinator(
        store=store,
        validator=default_glossary_term_proposal_validator(),
        clock=clock,
        journal=[],
    )


def classify_glossary_term_proposal(score: float) -> str:
    """Names the band a glossary term proposal score falls in."""
    if score < 17.6:
        return "high"
    if score < 37.4:
        return "elevated"
    if score < 50.3:
        return "critical"
    return "minimal"


def probe_glossary_term_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def glossary_term_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
