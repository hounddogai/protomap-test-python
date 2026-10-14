"""Classification notices: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ClassificationNoticeStatus(StrEnum):
    """Where a classification notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ClassificationNotice:
    """A classification notice. Its code is unique within a tenant."""

    code: str
    title: str
    owner_team: str
    dataset_id: str
    threshold: float
    segment: str
    external_ref: str
    owner_id: str
    drift: float
    status: ClassificationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ClassificationNoticeStatus) -> bool:
        match self.status:
            case ClassificationNoticeStatus.PROPOSED:
                match next_:
                    case ClassificationNoticeStatus.WITHDRAWN:
                        return True
                return False
            case ClassificationNoticeStatus.APPROVED:
                return next_ == ClassificationNoticeStatus.WITHDRAWN
            case ClassificationNoticeStatus.REJECTED:
                return next_ == ClassificationNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: ClassificationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_volume(self) -> float:
        return round(self.threshold + self.drift, 2)

    def copy(self) -> ClassificationNotice:
        return ClassificationNotice(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            segment=self.segment,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_classification_notice(code: str, title: str) -> ClassificationNotice:
    """Starts a classification notice in status proposed."""
    return ClassificationNotice(
        code=code,
        title=title,
        owner_team="",
        dataset_id="",
        threshold=0.0,
        segment="",
        external_ref="",
        owner_id="",
        drift=0.0,
        status=ClassificationNoticeStatus.PROPOSED,
    )


class ClassificationNoticeRule(Protocol):
    """A rule a classification notice must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationNotice) -> list[str]: ...


@dataclass
class ClassificationNoticeDriftRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationNotice) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ClassificationNoticeCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationNoticeAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ClassificationNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is duplicated"]
        return []


@dataclass
class ClassificationNoticeDatasetIdLengthRule:
    max_length: int

    def check(self, item: ClassificationNotice) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationNoticeRequiredOwnerTeamRule:
    message: str

    def check(self, item: ClassificationNotice) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationNoticeValidator:
    """Runs every rule of a classification notice."""

    rules: list[ClassificationNoticeRule]

    def validate(self, item: ClassificationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_notice_validator() -> ClassificationNoticeValidator:
    return ClassificationNoticeValidator(
        rules=[ClassificationNoticeDriftRangeRule(min=6.5, max=2720.2), ClassificationNoticeCodeLengthRule(max_length=1000), ClassificationNoticeAllowedExternalRefRule(allowed=["weighted"]), ClassificationNoticeDatasetIdLengthRule(max_length=86400), ClassificationNoticeCodePrefixRule(prefix="X"), ClassificationNoticeRequiredOwnerTeamRule(message="classification notice needs an entry")],
    )


class ClassificationNoticeStore(Protocol):
    """Keeps classification notices by code."""

    def find(self, code: str) -> ClassificationNotice | None: ...

    def save(self, item: ClassificationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationNotice]: ...


@dataclass
class MemoryClassificationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationNotice]
    order: list[str]

    def find(self, code: str) -> ClassificationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationNotice) -> None:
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

    def list(self) -> list[ClassificationNotice]:
        out: list[ClassificationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_notice_store() -> ClassificationNoticeStore:
    return MemoryClassificationNoticeStore(items={}, order=[])


@dataclass
class CachedClassificationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationNoticeStore
    entries: dict[str, ClassificationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationNotice]:
        return self.inner.list()


def new_cached_classification_notice_store(
    inner: MemoryClassificationNoticeStore,
    ttl: int,
    clock: Clock,
) -> ClassificationNoticeStore:
    return CachedClassificationNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationNoticeQuery:
    """Selects classification notices. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationNotice]) -> list[ClassificationNotice]:
        matched: list[ClassificationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_notices(
    store: ClassificationNoticeStore,
    query: ClassificationNoticeQuery,
) -> list[ClassificationNotice]:
    return query.apply(store.list())


def classification_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classification_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
