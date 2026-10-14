"""Rolling glossary term proposals: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RollingGlossaryTermProposalStatus(StrEnum):
    """Where a rolling glossary term proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingGlossaryTermProposal:
    """One rolling glossary term proposal, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    retries: int
    score: float
    status: RollingGlossaryTermProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGlossaryTermProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingGlossaryTermProposalStatus) -> bool:
        match self.status:
            case RollingGlossaryTermProposalStatus.REQUESTED:
                match next_:
                    case RollingGlossaryTermProposalStatus.GRANTED | RollingGlossaryTermProposalStatus.EXPIRED:
                        return True
                return False
            case RollingGlossaryTermProposalStatus.GRANTED:
                return next_ == RollingGlossaryTermProposalStatus.REVOKED
            case RollingGlossaryTermProposalStatus.REVOKED:
                match next_:
                    case RollingGlossaryTermProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingGlossaryTermProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling glossary term proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.score + float(self.retries), 2)

    def copy(self) -> RollingGlossaryTermProposal:
        return RollingGlossaryTermProposal(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            retries=self.retries,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_glossary_term_proposal(code: str, title: str) -> RollingGlossaryTermProposal:
    """Starts a rolling glossary term proposal in status requested."""
    return RollingGlossaryTermProposal(
        code=code,
        title=title,
        dataset_id="",
        retries=0,
        score=0.0,
        status=RollingGlossaryTermProposalStatus.REQUESTED,
    )


class RollingGlossaryTermProposalRule(Protocol):
    """A rule a rolling glossary term proposal must pass. Check returns its problems, or none."""

    def check(self, item: RollingGlossaryTermProposal) -> list[str]: ...


@dataclass
class RollingGlossaryTermProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RollingGlossaryTermProposal) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingGlossaryTermProposalDatasetIdLengthRule:
    max_length: int

    def check(self, item: RollingGlossaryTermProposal) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGlossaryTermProposalRequiredDatasetIdRule:
    message: str

    def check(self, item: RollingGlossaryTermProposal) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGlossaryTermProposalCodePrefixRule:
    prefix: str

    def check(self, item: RollingGlossaryTermProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingGlossaryTermProposalRequiredTitleRule:
    message: str

    def check(self, item: RollingGlossaryTermProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGlossaryTermProposalValidator:
    """Runs every rule of a rolling glossary term proposal."""

    rules: list[RollingGlossaryTermProposalRule]

    def validate(self, item: RollingGlossaryTermProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingGlossaryTermProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGlossaryTermProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_glossary_term_proposal_validator() -> RollingGlossaryTermProposalValidator:
    return RollingGlossaryTermProposalValidator(
        rules=[RollingGlossaryTermProposalRetriesRangeRule(min=80, max=3600), RollingGlossaryTermProposalDatasetIdLengthRule(max_length=32), RollingGlossaryTermProposalRequiredDatasetIdRule(message="rolling glossary term proposal needs an entry"), RollingGlossaryTermProposalCodePrefixRule(prefix="REF"), RollingGlossaryTermProposalRequiredTitleRule(message="rolling glossary term proposal needs this field")],
    )


class RollingGlossaryTermProposalStore(Protocol):
    """Keeps rolling glossary term proposals by code."""

    def find(self, code: str) -> RollingGlossaryTermProposal | None: ...

    def save(self, item: RollingGlossaryTermProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingGlossaryTermProposal]: ...


@dataclass
class MemoryRollingGlossaryTermProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingGlossaryTermProposal]
    order: list[str]

    def find(self, code: str) -> RollingGlossaryTermProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingGlossaryTermProposal) -> None:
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

    def list(self) -> list[RollingGlossaryTermProposal]:
        out: list[RollingGlossaryTermProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_glossary_term_proposal_store() -> RollingGlossaryTermProposalStore:
    return MemoryRollingGlossaryTermProposalStore(items={}, order=[])


@dataclass
class CachedRollingGlossaryTermProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingGlossaryTermProposalStore
    entries: dict[str, RollingGlossaryTermProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingGlossaryTermProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingGlossaryTermProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingGlossaryTermProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingGlossaryTermProposal]:
        return self.inner.list()


def new_cached_rolling_glossary_term_proposal_store(
    inner: MemoryRollingGlossaryTermProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingGlossaryTermProposalStore:
    return CachedRollingGlossaryTermProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingGlossaryTermProposalQuery:
    """Selects rolling glossary term proposals. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingGlossaryTermProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingGlossaryTermProposal]) -> list[RollingGlossaryTermProposal]:
        matched: list[RollingGlossaryTermProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_glossary_term_proposals(
    store: RollingGlossaryTermProposalStore,
    query: RollingGlossaryTermProposalQuery,
) -> list[RollingGlossaryTermProposal]:
    return query.apply(store.list())


@dataclass
class RollingGlossaryTermProposalService:
    """Moves rolling glossary term proposals through their life cycle and keeps a journal of what it did."""

    store: RollingGlossaryTermProposalStore
    validator: RollingGlossaryTermProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling glossary term proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingGlossaryTermProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling glossary term proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingGlossaryTermProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_rolling_glossary_term_proposal_service(
    store: RollingGlossaryTermProposalStore,
    clock: Clock,
) -> RollingGlossaryTermProposalService:
    return RollingGlossaryTermProposalService(
        store=store,
        validator=default_rolling_glossary_term_proposal_validator(),
        clock=clock,
        journal=[],
    )


def rolling_glossary_term_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_glossary_term_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28337.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28337.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_glossary_term_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_rolling_glossary_term_proposal_code(code: str) -> str:
    """Puts a rolling glossary term proposal code in its canonical RGTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGTP-"):
        return clean
    return f"RGTP-{clean.replace(' ', '-')}"
