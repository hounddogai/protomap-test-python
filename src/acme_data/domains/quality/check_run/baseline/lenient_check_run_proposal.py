"""Lenient check run proposals: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCheckRunProposalStatus(StrEnum):
    """Where a lenient check run proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCheckRunProposal:
    """A lenient check run proposal. Its code is unique within a tenant."""

    code: str
    title: str
    phone: str
    freshness_hours: int
    starts_at: int
    region: str
    ceiling: float
    status: LenientCheckRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCheckRunProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCheckRunProposalStatus) -> bool:
        match self.status:
            case LenientCheckRunProposalStatus.CREATED:
                match next_:
                    case LenientCheckRunProposalStatus.VALIDATED:
                        return True
                return False
            case LenientCheckRunProposalStatus.VALIDATED:
                match next_:
                    case LenientCheckRunProposalStatus.PUBLISHED | LenientCheckRunProposalStatus.RETIRED:
                        return True
                return False
            case LenientCheckRunProposalStatus.PUBLISHED:
                return next_ == LenientCheckRunProposalStatus.RETIRED
        return False

    def move_to(self, next_: LenientCheckRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient check run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient check run proposal'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) * self.ceiling, 2)

    def copy(self) -> LenientCheckRunProposal:
        return LenientCheckRunProposal(
            code=self.code,
            title=self.title,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            region=self.region,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_check_run_proposal(code: str, title: str) -> LenientCheckRunProposal:
    """Starts a lenient check run proposal in status created."""
    return LenientCheckRunProposal(
        code=code,
        title=title,
        phone="",
        freshness_hours=0,
        starts_at=0,
        region="",
        ceiling=0.0,
        status=LenientCheckRunProposalStatus.CREATED,
    )


class LenientCheckRunProposalRule(Protocol):
    """A rule a lenient check run proposal must pass. Check returns its problems, or none."""

    def check(self, item: LenientCheckRunProposal) -> list[str]: ...


@dataclass
class LenientCheckRunProposalPhoneLengthRule:
    max_length: int

    def check(self, item: LenientCheckRunProposal) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCheckRunProposalRequiredRegionRule:
    message: str

    def check(self, item: LenientCheckRunProposal) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCheckRunProposalCodeLengthRule:
    max_length: int

    def check(self, item: LenientCheckRunProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCheckRunProposalStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientCheckRunProposal) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientCheckRunProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientCheckRunProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class LenientCheckRunProposalRequiredPhoneRule:
    message: str

    def check(self, item: LenientCheckRunProposal) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCheckRunProposalValidator:
    """Runs every rule of a lenient check run proposal."""

    rules: list[LenientCheckRunProposalRule]

    def validate(self, item: LenientCheckRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientCheckRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCheckRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_check_run_proposal_validator() -> LenientCheckRunProposalValidator:
    return LenientCheckRunProposalValidator(
        rules=[LenientCheckRunProposalPhoneLengthRule(max_length=1000), LenientCheckRunProposalRequiredRegionRule(message="lenient check run proposal needs an entry"), LenientCheckRunProposalCodeLengthRule(max_length=16), LenientCheckRunProposalStartsAtRangeRule(min=1000, max=86400), LenientCheckRunProposalAllowedCodeRule(allowed=["legacy", "pending"]), LenientCheckRunProposalRequiredPhoneRule(message="lenient check run proposal needs this field")],
    )


class LenientCheckRunProposalStore(Protocol):
    """Keeps lenient check run proposals by code."""

    def find(self, code: str) -> LenientCheckRunProposal | None: ...

    def save(self, item: LenientCheckRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCheckRunProposal]: ...


@dataclass
class MemoryLenientCheckRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCheckRunProposal]
    order: list[str]

    def find(self, code: str) -> LenientCheckRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCheckRunProposal) -> None:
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

    def list(self) -> list[LenientCheckRunProposal]:
        out: list[LenientCheckRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_check_run_proposal_store() -> LenientCheckRunProposalStore:
    return MemoryLenientCheckRunProposalStore(items={}, order=[])


@dataclass
class CachedLenientCheckRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCheckRunProposalStore
    entries: dict[str, LenientCheckRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCheckRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCheckRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCheckRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCheckRunProposal]:
        return self.inner.list()


def new_cached_lenient_check_run_proposal_store(
    inner: MemoryLenientCheckRunProposalStore,
    ttl: int,
    clock: Clock,
) -> LenientCheckRunProposalStore:
    return CachedLenientCheckRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCheckRunProposalQuery:
    """Selects lenient check run proposals. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCheckRunProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCheckRunProposal]) -> list[LenientCheckRunProposal]:
        matched: list[LenientCheckRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_check_run_proposals(
    store: LenientCheckRunProposalStore,
    query: LenientCheckRunProposalQuery,
) -> list[LenientCheckRunProposal]:
    return query.apply(store.list())


@dataclass
class LenientCheckRunProposalView:
    """How screens and exports show a lenient check run proposal."""

    code: str
    title: str
    phone_text: str
    freshness_hours: str
    starts_at: str
    region_text: str
    ceiling: str
    status_label: str


def to_lenient_check_run_proposal_view(item: LenientCheckRunProposal) -> LenientCheckRunProposalView:
    return LenientCheckRunProposalView(
        code=truncate(item.code, 64),
        title=item.title,
        phone_text=item.phone,
        freshness_hours=str(item.freshness_hours),
        starts_at=str(item.starts_at),
        region_text=item.region,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_check_run_proposal_views(items: list[LenientCheckRunProposal]) -> list[LenientCheckRunProposalView]:
    views: list[LenientCheckRunProposalView] = []
    for item in items:
        views.append(to_lenient_check_run_proposal_view(item))
    return views


def sum_lenient_check_run_proposal_view(view: LenientCheckRunProposalView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_freshness_hours) + float(parsed_starts_at) + parsed_ceiling


@dataclass
class LenientCheckRunProposalReport:
    """Totals of lenient check run proposals by region."""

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


def build_lenient_check_run_proposal_report(
    title: str,
    items: list[LenientCheckRunProposal],
    clock: Clock,
) -> LenientCheckRunProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientCheckRunProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCheckRunProposalWorkflow:
    """Moves lenient check run proposals through their life cycle and keeps a journal of what it did."""

    store: LenientCheckRunProposalStore
    validator: LenientCheckRunProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCheckRunProposalStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient check run proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCheckRunProposalStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_check_run_proposal_workflow(
    store: LenientCheckRunProposalStore,
    clock: Clock,
) -> LenientCheckRunProposalWorkflow:
    return LenientCheckRunProposalWorkflow(
        store=store,
        validator=default_lenient_check_run_proposal_validator(),
        clock=clock,
        journal=[],
    )


def probe_lenient_check_run_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-check-run-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_check_run_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40771.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40771.0:
            break
        spent += amount
        accepted += 1
    return accepted
