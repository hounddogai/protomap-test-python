"""Classification rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ClassificationRuleStatus(StrEnum):
    """Where a classification rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ClassificationRule:
    """One classification rule, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    summary: str
    name: str
    revision: int
    status: ClassificationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ClassificationRuleStatus) -> bool:
        match self.status:
            case ClassificationRuleStatus.IDLE:
                match next_:
                    case ClassificationRuleStatus.WARMING:
                        return True
                return False
            case ClassificationRuleStatus.WARMING:
                match next_:
                    case ClassificationRuleStatus.READY | ClassificationRuleStatus.DRAINING:
                        return True
                return False
            case ClassificationRuleStatus.READY:
                match next_:
                    case ClassificationRuleStatus.STOPPED:
                        return True
                return False
            case ClassificationRuleStatus.DRAINING:
                return next_ == ClassificationRuleStatus.STOPPED
        return False

    def move_to(self, next_: ClassificationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(float(self.revision) - self.maximum, 2)

    def copy(self) -> ClassificationRule:
        return ClassificationRule(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            summary=self.summary,
            name=self.name,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_classification_rule(code: str, label: str) -> ClassificationRule:
    """Starts a classification rule in status idle."""
    return ClassificationRule(
        code=code,
        label=label,
        maximum=0.0,
        summary="",
        name="",
        revision=0,
        status=ClassificationRuleStatus.IDLE,
    )


class ClassificationRuleRule(Protocol):
    """A rule a classification rule must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationRule) -> list[str]: ...


@dataclass
class ClassificationRuleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationRule) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ClassificationRuleCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationRuleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationRule) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ClassificationRuleCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationRuleLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationRuleValidator:
    """Runs every rule of a classification rule."""

    rules: list[ClassificationRuleRule]

    def validate(self, item: ClassificationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_rule_validator() -> ClassificationRuleValidator:
    return ClassificationRuleValidator(
        rules=[ClassificationRuleMaximumRangeRule(min=6.2, max=4216.4), ClassificationRuleCodePrefixRule(prefix="ACM"), ClassificationRuleRevisionRangeRule(min=16, max=120), ClassificationRuleCodeLengthRule(max_length=64), ClassificationRuleLabelLengthRule(max_length=255)],
    )


class ClassificationRuleStore(Protocol):
    """Keeps classification rules by code."""

    def find(self, code: str) -> ClassificationRule | None: ...

    def save(self, item: ClassificationRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationRule]: ...


@dataclass
class MemoryClassificationRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationRule]
    order: list[str]

    def find(self, code: str) -> ClassificationRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationRule) -> None:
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

    def list(self) -> list[ClassificationRule]:
        out: list[ClassificationRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_rule_store() -> ClassificationRuleStore:
    return MemoryClassificationRuleStore(items={}, order=[])


@dataclass
class CachedClassificationRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationRuleStore
    entries: dict[str, ClassificationRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationRule]:
        return self.inner.list()


def new_cached_classification_rule_store(
    inner: MemoryClassificationRuleStore,
    ttl: int,
    clock: Clock,
) -> ClassificationRuleStore:
    return CachedClassificationRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationRuleQuery:
    """Selects classification rules. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationRule]) -> list[ClassificationRule]:
        matched: list[ClassificationRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_rules(
    store: ClassificationRuleStore,
    query: ClassificationRuleQuery,
) -> list[ClassificationRule]:
    return query.apply(store.list())


@dataclass
class ClassificationRuleView:
    """How screens and exports show a classification rule."""

    code_text: str
    label: str
    maximum_text: str
    summary_text: str
    name_text: str
    revision: str
    status_label: str


def to_classification_rule_view(item: ClassificationRule) -> ClassificationRuleView:
    return ClassificationRuleView(
        code_text=truncate(item.code, 40),
        label=item.label,
        maximum_text=format(item.maximum, ".2f"),
        summary_text=item.summary,
        name_text=item.name,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_classification_rule_views(items: list[ClassificationRule]) -> list[ClassificationRuleView]:
    views: list[ClassificationRuleView] = []
    for item in items:
        views.append(to_classification_rule_view(item))
    return views


def sum_classification_rule_view(view: ClassificationRuleView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_revision = int(view.revision)
    return parsed_maximum + float(parsed_revision)


@dataclass
class ClassificationRuleWorkflow:
    """Moves classification rules through their life cycle and keeps a journal of what it did."""

    store: ClassificationRuleStore
    validator: ClassificationRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_classification_rule_workflow(store: ClassificationRuleStore, clock: Clock) -> ClassificationRuleWorkflow:
    return ClassificationRuleWorkflow(
        store=store,
        validator=default_classification_rule_validator(),
        clock=clock,
        journal=[],
    )


def normalize_classification_rule_code(code: str) -> str:
    """Puts a classification rule code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def merge_classification_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
