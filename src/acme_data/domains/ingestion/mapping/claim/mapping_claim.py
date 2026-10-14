"""Mapping claims: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingClaimStatus(StrEnum):
    """Where a mapping claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingClaim:
    """One mapping claim, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    visible: bool
    quantity: int
    version: int
    status: MappingClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingClaimStatus) -> bool:
        match self.status:
            case MappingClaimStatus.DRAFT:
                return next_ == MappingClaimStatus.PENDING
            case MappingClaimStatus.PENDING:
                match next_:
                    case MappingClaimStatus.CLOSED:
                        return True
                return False
            case MappingClaimStatus.ACTIVE:
                match next_:
                    case MappingClaimStatus.CLOSED:
                        return True
                return False
            case MappingClaimStatus.SUSPENDED:
                return next_ == MappingClaimStatus.CLOSED
        return False

    def move_to(self, next_: MappingClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'mapping claim'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.quantity) + float(self.version), 2)

    def copy(self) -> MappingClaim:
        return MappingClaim(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            visible=self.visible,
            quantity=self.quantity,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_mapping_claim(code: str, title: str) -> MappingClaim:
    """Starts a mapping claim in status draft."""
    return MappingClaim(
        code=code,
        title=title,
        owner_team="",
        visible=False,
        quantity=0,
        version=0,
        status=MappingClaimStatus.DRAFT,
    )


class MappingClaimRule(Protocol):
    """A rule a mapping claim must pass. Check returns its problems, or none."""

    def check(self, item: MappingClaim) -> list[str]: ...


@dataclass
class MappingClaimOwnerTeamLengthRule:
    max_length: int

    def check(self, item: MappingClaim) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingClaimTitleLengthRule:
    max_length: int

    def check(self, item: MappingClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingClaimRequiredCodeRule:
    message: str

    def check(self, item: MappingClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingClaimRequiredOwnerTeamRule:
    message: str

    def check(self, item: MappingClaim) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingClaimQuantityRangeRule:
    min: int
    max: int

    def check(self, item: MappingClaim) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingClaimCodePrefixRule:
    prefix: str

    def check(self, item: MappingClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingClaimValidator:
    """Runs every rule of a mapping claim."""

    rules: list[MappingClaimRule]

    def validate(self, item: MappingClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_claim_validator() -> MappingClaimValidator:
    return MappingClaimValidator(
        rules=[MappingClaimOwnerTeamLengthRule(max_length=255), MappingClaimTitleLengthRule(max_length=120), MappingClaimRequiredCodeRule(message="mapping claim needs a value"), MappingClaimRequiredOwnerTeamRule(message="mapping claim needs an entry"), MappingClaimQuantityRangeRule(min=80, max=255), MappingClaimCodePrefixRule(prefix="REF")],
    )


class MappingClaimStore(Protocol):
    """Keeps mapping claims by code."""

    def find(self, code: str) -> MappingClaim | None: ...

    def save(self, item: MappingClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingClaim]: ...


@dataclass
class MemoryMappingClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingClaim]
    order: list[str]

    def find(self, code: str) -> MappingClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingClaim) -> None:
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

    def list(self) -> list[MappingClaim]:
        out: list[MappingClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_claim_store() -> MappingClaimStore:
    return MemoryMappingClaimStore(items={}, order=[])


@dataclass
class CachedMappingClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingClaimStore
    entries: dict[str, MappingClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingClaim]:
        return self.inner.list()


def new_cached_mapping_claim_store(inner: MemoryMappingClaimStore, ttl: int, clock: Clock) -> MappingClaimStore:
    return CachedMappingClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingClaimQuery:
    """Selects mapping claims. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingClaim]) -> list[MappingClaim]:
        matched: list[MappingClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_claims(store: MappingClaimStore, query: MappingClaimQuery) -> list[MappingClaim]:
    return query.apply(store.list())


@dataclass
class MappingClaimReport:
    """Totals of mapping claims by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_mapping_claim_report(title: str, items: list[MappingClaim], clock: Clock) -> MappingClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return MappingClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingClaimDesk:
    """Moves mapping claims through their life cycle and keeps a journal of what it did."""

    store: MappingClaimStore
    validator: MappingClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_mapping_claim_desk(store: MappingClaimStore, clock: Clock) -> MappingClaimDesk:
    return MappingClaimDesk(store=store, validator=default_mapping_claim_validator(), clock=clock, journal=[])


def merge_mapping_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def mapping_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92136.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92136.0:
            break
        spent += amount
        accepted += 1
    return accepted
