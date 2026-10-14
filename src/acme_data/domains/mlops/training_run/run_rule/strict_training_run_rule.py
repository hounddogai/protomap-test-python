"""Strict training run rules: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.profile.evaluation_draft import (
    EvaluationDraft,
    normalize_evaluation_draft_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictTrainingRunRuleStatus(StrEnum):
    """Where a strict training run rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictTrainingRunRule:
    """One strict training run rule, with what the planners need to act on it."""

    code: str
    title: str
    name: str
    drift: float
    updated_at: int
    status: StrictTrainingRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictTrainingRunRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictTrainingRunRuleStatus) -> bool:
        match self.status:
            case StrictTrainingRunRuleStatus.IDLE:
                return next_ == StrictTrainingRunRuleStatus.DRAINING or next_ == StrictTrainingRunRuleStatus.STOPPED
            case StrictTrainingRunRuleStatus.WARMING:
                return next_ == StrictTrainingRunRuleStatus.STOPPED
            case StrictTrainingRunRuleStatus.READY:
                return next_ == StrictTrainingRunRuleStatus.STOPPED
            case StrictTrainingRunRuleStatus.DRAINING:
                return next_ == StrictTrainingRunRuleStatus.STOPPED
        return False

    def move_to(self, next_: StrictTrainingRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict training run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.drift - float(self.updated_at), 2)

    def copy(self) -> StrictTrainingRunRule:
        return StrictTrainingRunRule(
            code=self.code,
            title=self.title,
            name=self.name,
            drift=self.drift,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_training_run_rule(code: str, title: str) -> StrictTrainingRunRule:
    """Starts a strict training run rule in status idle."""
    return StrictTrainingRunRule(
        code=code,
        title=title,
        name="",
        drift=0.0,
        updated_at=0,
        status=StrictTrainingRunRuleStatus.IDLE,
    )


class StrictTrainingRunRuleRule(Protocol):
    """A rule a strict training run rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictTrainingRunRule) -> list[str]: ...


@dataclass
class StrictTrainingRunRuleCodeLengthRule:
    max_length: int

    def check(self, item: StrictTrainingRunRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTrainingRunRuleNameLengthRule:
    max_length: int

    def check(self, item: StrictTrainingRunRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTrainingRunRuleRequiredTitleRule:
    message: str

    def check(self, item: StrictTrainingRunRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictTrainingRunRuleTitleLengthRule:
    max_length: int

    def check(self, item: StrictTrainingRunRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTrainingRunRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictTrainingRunRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class StrictTrainingRunRuleValidator:
    """Runs every rule of a strict training run rule."""

    rules: list[StrictTrainingRunRuleRule]

    def validate(self, item: StrictTrainingRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictTrainingRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictTrainingRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_training_run_rule_validator() -> StrictTrainingRunRuleValidator:
    return StrictTrainingRunRuleValidator(
        rules=[StrictTrainingRunRuleCodeLengthRule(max_length=1000), StrictTrainingRunRuleNameLengthRule(max_length=255), StrictTrainingRunRuleRequiredTitleRule(message="strict training run rule needs an entry"), StrictTrainingRunRuleTitleLengthRule(max_length=80), StrictTrainingRunRuleAllowedCodeRule(allowed=[])],
    )


class StrictTrainingRunRuleStore(Protocol):
    """Keeps strict training run rules by code."""

    def find(self, code: str) -> StrictTrainingRunRule | None: ...

    def save(self, item: StrictTrainingRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictTrainingRunRule]: ...


@dataclass
class MemoryStrictTrainingRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictTrainingRunRule]
    order: list[str]

    def find(self, code: str) -> StrictTrainingRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictTrainingRunRule) -> None:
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

    def list(self) -> list[StrictTrainingRunRule]:
        out: list[StrictTrainingRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_training_run_rule_store() -> StrictTrainingRunRuleStore:
    return MemoryStrictTrainingRunRuleStore(items={}, order=[])


@dataclass
class CachedStrictTrainingRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictTrainingRunRuleStore
    entries: dict[str, StrictTrainingRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictTrainingRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictTrainingRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictTrainingRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictTrainingRunRule]:
        return self.inner.list()


def new_cached_strict_training_run_rule_store(
    inner: MemoryStrictTrainingRunRuleStore,
    ttl: int,
    clock: Clock,
) -> StrictTrainingRunRuleStore:
    return CachedStrictTrainingRunRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictTrainingRunRuleQuery:
    """Selects strict training run rules. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictTrainingRunRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictTrainingRunRule]) -> list[StrictTrainingRunRule]:
        matched: list[StrictTrainingRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_training_run_rules(
    store: StrictTrainingRunRuleStore,
    query: StrictTrainingRunRuleQuery,
) -> list[StrictTrainingRunRule]:
    return query.apply(store.list())


@dataclass
class StrictTrainingRunRuleView:
    """How screens and exports show a strict training run rule."""

    code_text: str
    title_text: str
    name: str
    drift_text: str
    updated_at: str
    status_label: str


def to_strict_training_run_rule_view(item: StrictTrainingRunRule) -> StrictTrainingRunRuleView:
    return StrictTrainingRunRuleView(
        code_text=item.code,
        title_text=item.title,
        name=item.name,
        drift_text=format(item.drift, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_training_run_rule_views(items: list[StrictTrainingRunRule]) -> list[StrictTrainingRunRuleView]:
    views: list[StrictTrainingRunRuleView] = []
    for item in items:
        views.append(to_strict_training_run_rule_view(item))
    return views


def sum_strict_training_run_rule_view(view: StrictTrainingRunRuleView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_drift + float(parsed_updated_at)


@dataclass
class StrictTrainingRunRuleReport:
    """Totals of strict training run rules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_training_run_rule_report(
    title: str,
    items: list[StrictTrainingRunRule],
    clock: Clock,
) -> StrictTrainingRunRuleReport:
    groups: dict[str, list[StrictTrainingRunRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictTrainingRunRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return StrictTrainingRunRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictTrainingRunRuleService:
    """Moves strict training run rules through their life cycle and keeps a journal of what it did."""

    store: StrictTrainingRunRuleStore
    validator: StrictTrainingRunRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict training run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictTrainingRunRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict training run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictTrainingRunRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_strict_training_run_rule_service(
    store: StrictTrainingRunRuleStore,
    clock: Clock,
) -> StrictTrainingRunRuleService:
    return StrictTrainingRunRuleService(
        store=store,
        validator=default_strict_training_run_rule_validator(),
        clock=clock,
        journal=[],
    )


def classify_strict_training_run_rule(score: float) -> str:
    """Names the band a strict training run rule score falls in."""
    if score < 9.5:
        return "ok"
    if score < 11.4:
        return "high"
    return "minimal"


def probe_strict_training_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-training-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_evaluation_drafts_for_rule(items: list[EvaluationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_strict_training_run_rules_from_draft(items: list[EvaluationDraft]) -> list[StrictTrainingRunRule]:
    out: list[StrictTrainingRunRule] = []
    for item in items:
        derived = new_strict_training_run_rule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_strict_training_run_rule(item: StrictTrainingRunRule) -> str:
    return normalize_evaluation_draft_code(item.code)
