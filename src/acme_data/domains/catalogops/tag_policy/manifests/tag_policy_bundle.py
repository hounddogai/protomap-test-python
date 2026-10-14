"""Tag policy bundles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicyBundleStatus(StrEnum):
    """Where a tag policy bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyBundle:
    """One tag policy bundle, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    title: str
    tags: list[str]
    drift: float
    status: TagPolicyBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyBundleStatus) -> bool:
        match self.status:
            case TagPolicyBundleStatus.NEW:
                match next_:
                    case TagPolicyBundleStatus.QUEUED | TagPolicyBundleStatus.FAILED:
                        return True
                return False
            case TagPolicyBundleStatus.QUEUED:
                match next_:
                    case TagPolicyBundleStatus.RUNNING | TagPolicyBundleStatus.DONE:
                        return True
                return False
            case TagPolicyBundleStatus.RUNNING:
                match next_:
                    case TagPolicyBundleStatus.DONE:
                        return True
                return False
            case TagPolicyBundleStatus.DONE:
                return next_ == TagPolicyBundleStatus.FAILED
        return False

    def move_to(self, next_: TagPolicyBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(self.drift * self.ceiling, 2)

    def copy(self) -> TagPolicyBundle:
        return TagPolicyBundle(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            title=self.title,
            tags=self.tags,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_bundle(code: str, name: str) -> TagPolicyBundle:
    """Starts a tag policy bundle in status new."""
    return TagPolicyBundle(
        code=code,
        name=name,
        ceiling=0.0,
        title="",
        tags=[],
        drift=0.0,
        status=TagPolicyBundleStatus.NEW,
    )


class TagPolicyBundleRule(Protocol):
    """A rule a tag policy bundle must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyBundle) -> list[str]: ...


@dataclass
class TagPolicyBundleNameLengthRule:
    max_length: int

    def check(self, item: TagPolicyBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBundleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TagPolicyBundle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TagPolicyBundleCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBundleTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class TagPolicyBundleDriftRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyBundle) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyBundleValidator:
    """Runs every rule of a tag policy bundle."""

    rules: list[TagPolicyBundleRule]

    def validate(self, item: TagPolicyBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_bundle_validator() -> TagPolicyBundleValidator:
    return TagPolicyBundleValidator(
        rules=[TagPolicyBundleNameLengthRule(max_length=1000), TagPolicyBundleTagsLimitRule(max_count=120, banned=[]), TagPolicyBundleCodeLengthRule(max_length=64), TagPolicyBundleTitleLengthRule(max_length=3600), TagPolicyBundleAllowedCodeRule(allowed=["global"]), TagPolicyBundleDriftRangeRule(min=9.2, max=115.9)],
    )


class TagPolicyBundleStore(Protocol):
    """Keeps tag policy bundles by code."""

    def find(self, code: str) -> TagPolicyBundle | None: ...

    def save(self, item: TagPolicyBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyBundle]: ...


@dataclass
class MemoryTagPolicyBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyBundle]
    order: list[str]

    def find(self, code: str) -> TagPolicyBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyBundle) -> None:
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

    def list(self) -> list[TagPolicyBundle]:
        out: list[TagPolicyBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_bundle_store() -> TagPolicyBundleStore:
    return MemoryTagPolicyBundleStore(items={}, order=[])


@dataclass
class CachedTagPolicyBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyBundleStore
    entries: dict[str, TagPolicyBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyBundle]:
        return self.inner.list()


def new_cached_tag_policy_bundle_store(
    inner: MemoryTagPolicyBundleStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyBundleStore:
    return CachedTagPolicyBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyBundleQuery:
    """Selects tag policy bundles. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyBundle]) -> list[TagPolicyBundle]:
        matched: list[TagPolicyBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_bundles(store: TagPolicyBundleStore, query: TagPolicyBundleQuery) -> list[TagPolicyBundle]:
    return query.apply(store.list())


@dataclass
class TagPolicyBundleReport:
    """Totals of tag policy bundles by name."""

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


def build_tag_policy_bundle_report(title: str, items: list[TagPolicyBundle], clock: Clock) -> TagPolicyBundleReport:
    groups: dict[str, list[TagPolicyBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return TagPolicyBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyBundleDesk:
    """Moves tag policy bundles through their life cycle and keeps a journal of what it did."""

    store: TagPolicyBundleStore
    validator: TagPolicyBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyBundleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyBundleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_tag_policy_bundle_desk(store: TagPolicyBundleStore, clock: Clock) -> TagPolicyBundleDesk:
    return TagPolicyBundleDesk(
        store=store,
        validator=default_tag_policy_bundle_validator(),
        clock=clock,
        journal=[],
    )


def merge_tag_policy_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_tag_policy_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
