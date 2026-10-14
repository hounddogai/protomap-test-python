"""Capped mapping notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedMappingNoticeStatus(StrEnum):
    """Where a capped mapping notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedMappingNotice:
    """A capped mapping notice as the mapping team keeps it."""

    code: str
    name: str
    floor_value: float
    ratio: float
    priority: int
    schema_version: int
    currency: str
    created_at: int
    owner_team: str
    timezone: str
    status: CappedMappingNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMappingNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedMappingNoticeStatus) -> bool:
        match self.status:
            case CappedMappingNoticeStatus.NEW:
                match next_:
                    case CappedMappingNoticeStatus.QUEUED:
                        return True
                return False
            case CappedMappingNoticeStatus.QUEUED:
                match next_:
                    case CappedMappingNoticeStatus.DONE:
                        return True
                return False
            case CappedMappingNoticeStatus.RUNNING:
                match next_:
                    case CappedMappingNoticeStatus.DONE:
                        return True
                return False
            case CappedMappingNoticeStatus.DONE:
                match next_:
                    case CappedMappingNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedMappingNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped mapping notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.floor_value * float(self.created_at), 2)

    def copy(self) -> CappedMappingNotice:
        return CappedMappingNotice(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            ratio=self.ratio,
            priority=self.priority,
            schema_version=self.schema_version,
            currency=self.currency,
            created_at=self.created_at,
            owner_team=self.owner_team,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_mapping_notice(code: str, name: str) -> CappedMappingNotice:
    """Starts a capped mapping notice in status new."""
    return CappedMappingNotice(
        code=code,
        name=name,
        floor_value=0.0,
        ratio=0.0,
        priority=0,
        schema_version=0,
        currency="",
        created_at=0,
        owner_team="",
        timezone="",
        status=CappedMappingNoticeStatus.NEW,
    )


class CappedMappingNoticeRule(Protocol):
    """A rule a capped mapping notice must pass. Check returns its problems, or none."""

    def check(self, item: CappedMappingNotice) -> list[str]: ...


@dataclass
class CappedMappingNoticeRequiredOwnerTeamRule:
    message: str

    def check(self, item: CappedMappingNotice) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingNoticeRequiredCodeRule:
    message: str

    def check(self, item: CappedMappingNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingNoticeOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CappedMappingNotice) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMappingNoticeRequiredCurrencyRule:
    message: str

    def check(self, item: CappedMappingNotice) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMappingNoticeCodePrefixRule:
    prefix: str

    def check(self, item: CappedMappingNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedMappingNoticeValidator:
    """Runs every rule of a capped mapping notice."""

    rules: list[CappedMappingNoticeRule]

    def validate(self, item: CappedMappingNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedMappingNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMappingNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_mapping_notice_validator() -> CappedMappingNoticeValidator:
    return CappedMappingNoticeValidator(
        rules=[CappedMappingNoticeRequiredOwnerTeamRule(message="capped mapping notice needs an entry"), CappedMappingNoticeRequiredCodeRule(message="capped mapping notice needs an entry"), CappedMappingNoticeOwnerTeamLengthRule(max_length=3600), CappedMappingNoticeRequiredCurrencyRule(message="capped mapping notice needs an entry"), CappedMappingNoticeCodePrefixRule(prefix="X")],
    )


class CappedMappingNoticeStore(Protocol):
    """Keeps capped mapping notices by code."""

    def find(self, code: str) -> CappedMappingNotice | None: ...

    def save(self, item: CappedMappingNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMappingNotice]: ...


@dataclass
class MemoryCappedMappingNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMappingNotice]
    order: list[str]

    def find(self, code: str) -> CappedMappingNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMappingNotice) -> None:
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

    def list(self) -> list[CappedMappingNotice]:
        out: list[CappedMappingNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_mapping_notice_store() -> CappedMappingNoticeStore:
    return MemoryCappedMappingNoticeStore(items={}, order=[])


@dataclass
class CachedCappedMappingNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMappingNoticeStore
    entries: dict[str, CappedMappingNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMappingNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMappingNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMappingNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMappingNotice]:
        return self.inner.list()


def new_cached_capped_mapping_notice_store(
    inner: MemoryCappedMappingNoticeStore,
    ttl: int,
    clock: Clock,
) -> CappedMappingNoticeStore:
    return CachedCappedMappingNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMappingNoticeQuery:
    """Selects capped mapping notices. Empty fields match all."""

    owner_team: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMappingNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMappingNotice]) -> list[CappedMappingNotice]:
        matched: list[CappedMappingNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_mapping_notices(
    store: CappedMappingNoticeStore,
    query: CappedMappingNoticeQuery,
) -> list[CappedMappingNotice]:
    return query.apply(store.list())


@dataclass
class CappedMappingNoticeReport:
    """Totals of capped mapping notices by owner team."""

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


def build_capped_mapping_notice_report(
    title: str,
    items: list[CappedMappingNotice],
    clock: Clock,
) -> CappedMappingNoticeReport:
    groups: dict[str, list[CappedMappingNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedMappingNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return CappedMappingNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedMappingNoticeDesk:
    """Moves capped mapping notices through their life cycle and keeps a journal of what it did."""

    store: CappedMappingNoticeStore
    validator: CappedMappingNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped mapping notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedMappingNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped mapping notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedMappingNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_mapping_notice_desk(store: CappedMappingNoticeStore, clock: Clock) -> CappedMappingNoticeDesk:
    return CappedMappingNoticeDesk(
        store=store,
        validator=default_capped_mapping_notice_validator(),
        clock=clock,
        journal=[],
    )


def merge_capped_mapping_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_mapping_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_capped_mapping_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-mapping-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
