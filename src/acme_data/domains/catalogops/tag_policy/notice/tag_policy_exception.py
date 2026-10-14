"""Tag policy exceptions: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyExceptionStatus(StrEnum):
    """Where a tag policy exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TagPolicyException:
    """One tag policy exception, with what the planners need to act on it."""

    code: str
    label: str
    ends_at: int
    retries: int
    visible: bool
    rate: float
    quantity: int
    status: TagPolicyExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyExceptionStatus) -> bool:
        match self.status:
            case TagPolicyExceptionStatus.CREATED:
                return next_ == TagPolicyExceptionStatus.VALIDATED or next_ == TagPolicyExceptionStatus.PUBLISHED
            case TagPolicyExceptionStatus.VALIDATED:
                return next_ == TagPolicyExceptionStatus.PUBLISHED
            case TagPolicyExceptionStatus.PUBLISHED:
                match next_:
                    case TagPolicyExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tag policy exception'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.rate * float(self.retries), 2)

    def copy(self) -> TagPolicyException:
        return TagPolicyException(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            retries=self.retries,
            visible=self.visible,
            rate=self.rate,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_exception(code: str, label: str) -> TagPolicyException:
    """Starts a tag policy exception in status created."""
    return TagPolicyException(
        code=code,
        label=label,
        ends_at=0,
        retries=0,
        visible=False,
        rate=0.0,
        quantity=0,
        status=TagPolicyExceptionStatus.CREATED,
    )


class TagPolicyExceptionRule(Protocol):
    """A rule a tag policy exception must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyException) -> list[str]: ...


@dataclass
class TagPolicyExceptionCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyExceptionEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyException) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyExceptionAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class TagPolicyExceptionVisibleGuardRule:
    limit: int

    def check(self, item: TagPolicyException) -> list[str]:
        if item.visible and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class TagPolicyExceptionValidator:
    """Runs every rule of a tag policy exception."""

    rules: list[TagPolicyExceptionRule]

    def validate(self, item: TagPolicyException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_exception_validator() -> TagPolicyExceptionValidator:
    return TagPolicyExceptionValidator(
        rules=[TagPolicyExceptionCodeLengthRule(max_length=255), TagPolicyExceptionEndsAtRangeRule(min=80, max=120), TagPolicyExceptionAllowedCodeRule(allowed=["adaptive", "global"]), TagPolicyExceptionVisibleGuardRule(limit=3600)],
    )


class TagPolicyExceptionStore(Protocol):
    """Keeps tag policy exceptions by code."""

    def find(self, code: str) -> TagPolicyException | None: ...

    def save(self, item: TagPolicyException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyException]: ...


@dataclass
class MemoryTagPolicyExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyException]
    order: list[str]

    def find(self, code: str) -> TagPolicyException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyException) -> None:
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

    def list(self) -> list[TagPolicyException]:
        out: list[TagPolicyException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_exception_store() -> TagPolicyExceptionStore:
    return MemoryTagPolicyExceptionStore(items={}, order=[])


@dataclass
class CachedTagPolicyExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyExceptionStore
    entries: dict[str, TagPolicyException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyException]:
        return self.inner.list()


def new_cached_tag_policy_exception_store(
    inner: MemoryTagPolicyExceptionStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyExceptionStore:
    return CachedTagPolicyExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyExceptionQuery:
    """Selects tag policy exceptions. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyException]) -> list[TagPolicyException]:
        matched: list[TagPolicyException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_exceptions(
    store: TagPolicyExceptionStore,
    query: TagPolicyExceptionQuery,
) -> list[TagPolicyException]:
    return query.apply(store.list())


@dataclass
class TagPolicyExceptionView:
    """How screens and exports show a tag policy exception."""

    code: str
    label: str
    ends_at_text: str
    retries: str
    visible_text: str
    rate: str
    quantity_text: str
    status_label: str


def to_tag_policy_exception_view(item: TagPolicyException) -> TagPolicyExceptionView:
    return TagPolicyExceptionView(
        code=truncate(item.code, 64),
        label=item.label,
        ends_at_text=str(item.ends_at),
        retries=str(item.retries),
        visible_text=f"{item.visible}",
        rate=format(item.rate, ".2f"),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_exception_views(items: list[TagPolicyException]) -> list[TagPolicyExceptionView]:
    views: list[TagPolicyExceptionView] = []
    for item in items:
        views.append(to_tag_policy_exception_view(item))
    return views


def sum_tag_policy_exception_view(view: TagPolicyExceptionView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_retries = int(view.retries)
    parsed_rate = float(view.rate)
    return float(parsed_ends_at) + float(parsed_retries) + parsed_rate


@dataclass
class TagPolicyExceptionReport:
    """Totals of tag policy exceptions by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_tag_policy_exception_report(
    title: str,
    items: list[TagPolicyException],
    clock: Clock,
) -> TagPolicyExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyExceptionWorkflow:
    """Moves tag policy exceptions through their life cycle and keeps a journal of what it did."""

    store: TagPolicyExceptionStore
    validator: TagPolicyExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tag_policy_exception_workflow(store: TagPolicyExceptionStore, clock: Clock) -> TagPolicyExceptionWorkflow:
    return TagPolicyExceptionWorkflow(
        store=store,
        validator=default_tag_policy_exception_validator(),
        clock=clock,
        journal=[],
    )


def tag_policy_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88793.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88793.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tag_policy_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tag_policy_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
