"""Glossary term milestones: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.classification_checkpoint.primary_classification_quota import (
    normalize_primary_classification_quota_code,
)
from acme_data.domains.catalogops.classification.classification_checkpoint.seasonal_classification_policy import (
    SeasonalClassificationPolicy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlossaryTermMilestoneStatus(StrEnum):
    """Where a glossary term milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlossaryTermMilestone:
    """One glossary term milestone, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    name: str
    amount: float
    category: str
    status: GlossaryTermMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermMilestoneStatus) -> bool:
        match self.status:
            case GlossaryTermMilestoneStatus.PROPOSED:
                match next_:
                    case GlossaryTermMilestoneStatus.APPROVED | GlossaryTermMilestoneStatus.REJECTED:
                        return True
                return False
            case GlossaryTermMilestoneStatus.APPROVED:
                match next_:
                    case GlossaryTermMilestoneStatus.REJECTED | GlossaryTermMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case GlossaryTermMilestoneStatus.REJECTED:
                match next_:
                    case GlossaryTermMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> GlossaryTermMilestone:
        return GlossaryTermMilestone(
            code=self.code,
            title=self.title,
            channel=self.channel,
            name=self.name,
            amount=self.amount,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_glossary_term_milestone(code: str, title: str) -> GlossaryTermMilestone:
    """Starts a glossary term milestone in status proposed."""
    return GlossaryTermMilestone(
        code=code,
        title=title,
        channel="",
        name="",
        amount=0.0,
        category="",
        status=GlossaryTermMilestoneStatus.PROPOSED,
    )


class GlossaryTermMilestoneRule(Protocol):
    """A rule a glossary term milestone must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermMilestone) -> list[str]: ...


@dataclass
class GlossaryTermMilestoneRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermMilestoneNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermMilestoneRequiredTitleRule:
    message: str

    def check(self, item: GlossaryTermMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermMilestoneRequiredChannelRule:
    message: str

    def check(self, item: GlossaryTermMilestone) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermMilestoneRequiredNameRule:
    message: str

    def check(self, item: GlossaryTermMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermMilestoneValidator:
    """Runs every rule of a glossary term milestone."""

    rules: list[GlossaryTermMilestoneRule]

    def validate(self, item: GlossaryTermMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_milestone_validator() -> GlossaryTermMilestoneValidator:
    return GlossaryTermMilestoneValidator(
        rules=[GlossaryTermMilestoneRequiredCodeRule(message="glossary term milestone needs a value"), GlossaryTermMilestoneNameLengthRule(max_length=3600), GlossaryTermMilestoneRequiredTitleRule(message="glossary term milestone needs an entry"), GlossaryTermMilestoneRequiredChannelRule(message="glossary term milestone needs this field"), GlossaryTermMilestoneCodeLengthRule(max_length=3600), GlossaryTermMilestoneRequiredNameRule(message="glossary term milestone needs this field")],
    )


class GlossaryTermMilestoneStore(Protocol):
    """Keeps glossary term milestones by code."""

    def find(self, code: str) -> GlossaryTermMilestone | None: ...

    def save(self, item: GlossaryTermMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermMilestone]: ...


@dataclass
class MemoryGlossaryTermMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermMilestone]
    order: list[str]

    def find(self, code: str) -> GlossaryTermMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermMilestone) -> None:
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

    def list(self) -> list[GlossaryTermMilestone]:
        out: list[GlossaryTermMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_milestone_store() -> GlossaryTermMilestoneStore:
    return MemoryGlossaryTermMilestoneStore(items={}, order=[])


@dataclass
class CachedGlossaryTermMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermMilestoneStore
    entries: dict[str, GlossaryTermMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermMilestone]:
        return self.inner.list()


def new_cached_glossary_term_milestone_store(
    inner: MemoryGlossaryTermMilestoneStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermMilestoneStore:
    return CachedGlossaryTermMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermMilestoneQuery:
    """Selects glossary term milestones. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermMilestone) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermMilestone]) -> list[GlossaryTermMilestone]:
        matched: list[GlossaryTermMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_milestones(
    store: GlossaryTermMilestoneStore,
    query: GlossaryTermMilestoneQuery,
) -> list[GlossaryTermMilestone]:
    return query.apply(store.list())


@dataclass
class GlossaryTermMilestoneDesk:
    """Moves glossary term milestones through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermMilestoneStore
    validator: GlossaryTermMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_glossary_term_milestone_desk(store: GlossaryTermMilestoneStore, clock: Clock) -> GlossaryTermMilestoneDesk:
    return GlossaryTermMilestoneDesk(
        store=store,
        validator=default_glossary_term_milestone_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_glossary_term_milestone(score: float) -> str:
    """Names the band a glossary term milestone score falls in."""
    if score < 36.6:
        return "ok"
    if score < 57.1:
        return "minimal"
    return "high"


def glossary_term_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27634.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27634.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_glossary_term_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_classification_policies_for_milestone(
    items: list[SeasonalClassificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_glossary_term_milestones_from_policy(
    items: list[SeasonalClassificationPolicy],
) -> list[GlossaryTermMilestone]:
    out: list[GlossaryTermMilestone] = []
    for item in items:
        derived = new_glossary_term_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_glossary_term_milestone(item: GlossaryTermMilestone) -> str:
    return normalize_primary_classification_quota_code(item.code)
