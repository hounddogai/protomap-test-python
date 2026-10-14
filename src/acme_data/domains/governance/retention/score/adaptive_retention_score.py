"""Adaptive retention scores: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.assignment.access_request_exception import AccessRequestException
from acme_data.domains.governance.access_request.assignment.access_request_rollup import (
    classify_access_request_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveRetentionScoreStatus(StrEnum):
    """Where a adaptive retention score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveRetentionScore:
    """A adaptive retention score as the retention team keeps it."""

    code: str
    title: str
    model_id: str
    minimum: float
    category: str
    attributes: dict[str, str]
    ratio: float
    status: AdaptiveRetentionScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRetentionScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRetentionScoreStatus) -> bool:
        match self.status:
            case AdaptiveRetentionScoreStatus.CREATED:
                return next_ == AdaptiveRetentionScoreStatus.PUBLISHED
            case AdaptiveRetentionScoreStatus.VALIDATED:
                return next_ == AdaptiveRetentionScoreStatus.PUBLISHED
            case AdaptiveRetentionScoreStatus.PUBLISHED:
                match next_:
                    case AdaptiveRetentionScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRetentionScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive retention score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.minimum + self.ratio, 2)

    def copy(self) -> AdaptiveRetentionScore:
        return AdaptiveRetentionScore(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            minimum=self.minimum,
            category=self.category,
            attributes=self.attributes,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_retention_score(code: str, title: str) -> AdaptiveRetentionScore:
    """Starts a adaptive retention score in status created."""
    return AdaptiveRetentionScore(
        code=code,
        title=title,
        model_id="",
        minimum=0.0,
        category="",
        attributes={},
        ratio=0.0,
        status=AdaptiveRetentionScoreStatus.CREATED,
    )


class AdaptiveRetentionScoreRule(Protocol):
    """A rule a adaptive retention score must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRetentionScore) -> list[str]: ...


@dataclass
class AdaptiveRetentionScoreCategoryLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionScore) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveRetentionScore) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveRetentionScoreTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionScoreCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveRetentionScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveRetentionScoreRequiredModelIdRule:
    message: str

    def check(self, item: AdaptiveRetentionScore) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRetentionScoreRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveRetentionScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRetentionScoreValidator:
    """Runs every rule of a adaptive retention score."""

    rules: list[AdaptiveRetentionScoreRule]

    def validate(self, item: AdaptiveRetentionScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveRetentionScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRetentionScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_retention_score_validator() -> AdaptiveRetentionScoreValidator:
    return AdaptiveRetentionScoreValidator(
        rules=[AdaptiveRetentionScoreCategoryLengthRule(max_length=255), AdaptiveRetentionScoreRatioRangeRule(min=4.4, max=3167.4), AdaptiveRetentionScoreTitleLengthRule(max_length=16), AdaptiveRetentionScoreCodePrefixRule(prefix="ACM"), AdaptiveRetentionScoreRequiredModelIdRule(message="adaptive retention score needs an entry"), AdaptiveRetentionScoreRequiredCodeRule(message="adaptive retention score needs this field")],
    )


class AdaptiveRetentionScoreStore(Protocol):
    """Keeps adaptive retention scores by code."""

    def find(self, code: str) -> AdaptiveRetentionScore | None: ...

    def save(self, item: AdaptiveRetentionScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRetentionScore]: ...


@dataclass
class MemoryAdaptiveRetentionScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRetentionScore]
    order: list[str]

    def find(self, code: str) -> AdaptiveRetentionScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRetentionScore) -> None:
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

    def list(self) -> list[AdaptiveRetentionScore]:
        out: list[AdaptiveRetentionScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_retention_score_store() -> AdaptiveRetentionScoreStore:
    return MemoryAdaptiveRetentionScoreStore(items={}, order=[])


@dataclass
class CachedAdaptiveRetentionScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRetentionScoreStore
    entries: dict[str, AdaptiveRetentionScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRetentionScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRetentionScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRetentionScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRetentionScore]:
        return self.inner.list()


def new_cached_adaptive_retention_score_store(
    inner: MemoryAdaptiveRetentionScoreStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRetentionScoreStore:
    return CachedAdaptiveRetentionScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRetentionScoreQuery:
    """Selects adaptive retention scores. Empty fields match all."""

    category: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRetentionScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRetentionScore]) -> list[AdaptiveRetentionScore]:
        matched: list[AdaptiveRetentionScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_retention_scores(
    store: AdaptiveRetentionScoreStore,
    query: AdaptiveRetentionScoreQuery,
) -> list[AdaptiveRetentionScore]:
    return query.apply(store.list())


@dataclass
class AdaptiveRetentionScoreWorkflow:
    """Moves adaptive retention scores through their life cycle and keeps a journal of what it did."""

    store: AdaptiveRetentionScoreStore
    validator: AdaptiveRetentionScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention score {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveRetentionScoreStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveRetentionScoreStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_adaptive_retention_score_workflow(
    store: AdaptiveRetentionScoreStore,
    clock: Clock,
) -> AdaptiveRetentionScoreWorkflow:
    return AdaptiveRetentionScoreWorkflow(
        store=store,
        validator=default_adaptive_retention_score_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_retention_score_code(code: str) -> str:
    """Puts a adaptive retention score code in its canonical ARS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARS-"):
        return clean
    return f"ARS-{clean.replace(' ', '-')}"


def adaptive_retention_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_retention_score(score: float) -> str:
    """Names the band a adaptive retention score score falls in."""
    if score < 8.1:
        return "low"
    if score < 46.1:
        return "medium"
    if score < 79.7:
        return "elevated"
    if score < 90.5:
        return "ok"
    return "critical"


def probe_adaptive_retention_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-retention-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_access_request_exceptions_for_score(items: list[AccessRequestException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_adaptive_retention_scores_from_exception(
    items: list[AccessRequestException],
) -> list[AdaptiveRetentionScore]:
    out: list[AdaptiveRetentionScore] = []
    for item in items:
        derived = new_adaptive_retention_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_adaptive_retention_score(item: AdaptiveRetentionScore) -> str:
    return classify_access_request_rollup(item.effective_exposure())
