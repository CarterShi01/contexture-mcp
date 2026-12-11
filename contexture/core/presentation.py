"""Human-facing names for one Contexture application and its fixed gateway.

Machine identity and presentation have different compatibility rules.  The
application ``name`` and the five gateway tool names are stable protocol
identifiers; these values are labels a capable Host may show to a person.
Keeping the two apart lets a product use its own language without changing
the names an agent calls or the schemas it relies on.

This module deliberately has no dependency on the MCP SDK.  A declaration can
therefore choose presentation while remaining as lazy and Host-neutral as the
rest of Contexture's authoring API.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from string import Formatter
from types import MappingProxyType
from typing import Mapping, TypeAlias

from .constants import (
    DISCOVER_TOOL,
    INSPECT_TOOL,
    INVOKE_READ_ONLY_TOOL,
    INVOKE_TOOL,
    OPEN_TOOL,
)
from .errors import ModelValidationError


@dataclass(frozen=True, slots=True, kw_only=True)
class GatewayPresentation:
    """Human-readable titles for the fixed model-controlled gateway.

    The defaults describe intent rather than implementation.  Applications may
    replace them with product language, but cannot change the corresponding
    machine names, descriptions, schemas, or safety annotations.
    """

    discover: str = "Discover capabilities"
    inspect: str = "Inspect capabilities"
    open: str = "Open capability"
    invoke_read_only: str = "Read data"
    invoke: str = "Make a change"

    def __post_init__(self) -> None:
        for declared in fields(self):
            value = getattr(self, declared.name)
            if not isinstance(value, str) or not value.strip():
                raise ModelValidationError(
                    "A gateway presentation title must be a non-empty string; "
                    f"`{declared.name}` was {value!r}."
                )
            object.__setattr__(self, declared.name, value.strip())

    def title_for(self, tool_name: str) -> str:
        """Return the title paired with one fixed gateway machine name."""

        titles = {
            DISCOVER_TOOL: self.discover,
            INSPECT_TOOL: self.inspect,
            OPEN_TOOL: self.open,
            INVOKE_READ_ONLY_TOOL: self.invoke_read_only,
            INVOKE_TOOL: self.invoke,
        }
        try:
            return titles[tool_name]
        except KeyError as error:  # pragma: no cover - framework invariant
            raise ValueError(f"{tool_name!r} is not a Contexture gateway tool.") from error


#: What each sentence of an `OutcomePresentation` may interpolate.
_OUTCOME_FIELDS: Mapping[str, frozenset[str]] = MappingProxyType({
    "discover": frozenset(),
    "inspect": frozenset({"count"}),
    "open": frozenset({"target"}),
    "invoke_read_only": frozenset({"target"}),
    "invoke": frozenset({"target"}),
    "failed": frozenset({"reason"}),
    "separator": frozenset(),
    "unknown_reason": frozenset(),
})

_DEFAULT_REASONS: Mapping[str, str] = MappingProxyType({
    "permission_denied": "it is not permitted",
    "schema_invalid": "the arguments do not fit",
    "stale_reference": "the reference is out of date",
    "wrong_door": "it was asked through the wrong door",
    "too_large": "the result is too large",
    "resource_busy": "it is busy; try again",
    "limit_exceeded": "a limit was reached",
    "revision_conflict": "it changed in the meantime",
    "generation_unavailable": "that version is no longer served",
    "unsupported_context": "it is not available here",
    "binding_contract_invalid": "it is not set up correctly",
    "internal_error": "something went wrong inside",
})


def _placeholders(template: str) -> set[str]:
    try:
        parsed = list(Formatter().parse(template))
    except ValueError as error:
        raise ModelValidationError(
            f"Outcome sentence {template!r} is not a valid template: {error}."
        ) from None
    names: set[str] = set()
    for _, name, spec, conversion in parsed:
        if name is None:
            continue
        if not name.isidentifier() or spec or conversion:
            raise ModelValidationError(
                f"Outcome sentence {template!r} may only use plain `{{name}}` fields."
            )
        names.add(name)
    return names


@dataclass(frozen=True, slots=True, kw_only=True)
class OutcomePresentation:
    """The one sentence a person reads above each gateway result.

    A Host shows the first lines of a result and folds the rest away. Without
    this declaration those lines are the opening braces of a JSON payload; with
    it they are a sentence such as ``Read Projects › List projects``. The
    payload a model reads follows unchanged.

    Five sentences answer the five gateway calls and one answers a refusal.
    ``{target}`` is the localized label of what was opened or invoked (its root
    and itself, joined by ``separator``), ``{count}`` the number of references
    compared, and ``{reason}`` a phrase from ``reasons`` keyed by the stable
    failure code (``unknown_reason`` when the code has none). Declared reasons
    are laid over English defaults. A sentence is copy for people: it never
    carries arguments, results or diagnostics.
    """

    discover: str = "Listed what is available"
    inspect: str = "Compared {count} capabilities"
    open: str = "Opened {target}"
    invoke_read_only: str = "Read {target}"
    invoke: str = "Done: {target}"
    failed: str = "Not completed: {reason}"
    separator: str = " › "
    unknown_reason: str = "the request could not be carried out"
    reasons: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name, allowed in _OUTCOME_FIELDS.items():
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or "\n" in value:
                raise ModelValidationError(
                    "An outcome sentence must be one non-empty line; "
                    f"`{name}` was {value!r}."
                )
            unknown = _placeholders(value) - allowed
            if unknown:
                raise ModelValidationError(
                    f"Outcome sentence `{name}` cannot use {sorted(unknown)}; "
                    f"it may use {sorted(allowed) or 'no fields'}."
                )
            if name != "separator":
                object.__setattr__(self, name, value.strip())
        if not isinstance(self.reasons, Mapping):
            raise ModelValidationError(
                "Outcome `reasons` must map failure codes to phrases."
            )
        reasons = dict(_DEFAULT_REASONS)
        for code, phrase in self.reasons.items():
            if (
                not isinstance(code, str)
                or not code.strip()
                or not isinstance(phrase, str)
                or not phrase.strip()
                or "\n" in phrase
            ):
                raise ModelValidationError(
                    "An outcome reason maps a failure code to one non-empty line."
                )
            reasons[code.strip()] = phrase.strip()
        object.__setattr__(self, "reasons", MappingProxyType(reasons))

    def sentence(
        self,
        tool_name: str,
        *,
        labels: tuple[str, ...] = (),
        count: int = 0,
        failure: str | None = None,
    ) -> str:
        """Return the sentence for one finished gateway call.

        ``failure`` is the stable failure code of a refused call, or any other
        string for a failure without one. Labels are flattened to one line so
        that a title can never forge a second sentence or a payload line.
        """

        if failure is not None:
            reason = self.reasons.get(failure, self.unknown_reason)
            return self.failed.format(reason=reason)
        templates = {
            DISCOVER_TOOL: self.discover,
            INSPECT_TOOL: self.inspect,
            OPEN_TOOL: self.open,
            INVOKE_READ_ONLY_TOOL: self.invoke_read_only,
            INVOKE_TOOL: self.invoke,
        }
        try:
            template = templates[tool_name]
        except KeyError as error:  # pragma: no cover - framework invariant
            raise ValueError(f"{tool_name!r} is not a Contexture gateway tool.") from error
        target = self.separator.join(
            " ".join(label.split()) for label in labels if label and label.strip()
        )
        return " ".join(template.format(target=target, count=count).split())


@dataclass(frozen=True, slots=True, kw_only=True)
class NodePresentation:
    """Human-facing copy for one stable Contexture ref.

    ``title`` is a short display label. ``description`` optionally localizes
    the routing sentence an agent uses to choose a branch. Neither value
    changes the node's machine name, reference, instructions, or behavior.
    """

    title: str
    description: str | None = None

    def __post_init__(self) -> None:
        for name in ("title", "description"):
            value = getattr(self, name)
            if value is None and name == "description":
                continue
            if not isinstance(value, str) or not value.strip():
                raise ModelValidationError(
                    f"Node presentation `{name}` must be a non-empty string."
                )
            object.__setattr__(self, name, value.strip())


@dataclass(frozen=True, slots=True, kw_only=True)
class Presentation:
    """One language's human identity, gateway labels, and node routing copy."""

    title: str | None = None
    description: str | None = None
    gateway: GatewayPresentation | None = None
    outcome: OutcomePresentation | None = None
    nodes: Mapping[str, NodePresentation] = field(default_factory=dict)
    #: This language's name for a node, by stable ref, where it differs from
    #: the label the node declares. A translation table: it never reaches a
    #: routing card, only the places a Host shows a person (ADR 027).
    labels: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("title", "description"):
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ModelValidationError(
                    f"Presentation `{name}` must be None or a non-empty string."
                )
            object.__setattr__(self, name, value.strip())
        if self.gateway is not None and not isinstance(
            self.gateway, GatewayPresentation
        ):
            raise ModelValidationError(
                "Presentation `gateway` must be None or a GatewayPresentation."
            )
        if self.outcome is not None and not isinstance(
            self.outcome, OutcomePresentation
        ):
            raise ModelValidationError(
                "Presentation `outcome` must be None or an OutcomePresentation."
            )

        nodes: dict[str, NodePresentation] = {}
        if not isinstance(self.nodes, Mapping):
            raise ModelValidationError(
                "Presentation `nodes` must map stable refs to NodePresentation values."
            )
        for ref, value in self.nodes.items():
            if not isinstance(ref, str) or not ref.strip():
                raise ModelValidationError(
                    "A presentation node ref must be a non-empty string."
                )
            normalized_ref = ref.strip()
            if normalized_ref in nodes:
                raise ModelValidationError(
                    f"Presentation declares node ref {normalized_ref!r} twice."
                )
            if not isinstance(value, NodePresentation):
                raise ModelValidationError(
                    f"Presentation node {normalized_ref!r} must be a NodePresentation."
                )
            nodes[normalized_ref] = value
        object.__setattr__(self, "nodes", MappingProxyType(nodes))

        labels: dict[str, str] = {}
        if not isinstance(self.labels, Mapping):
            raise ModelValidationError(
                "Presentation `labels` must map stable refs to labels."
            )
        for ref, label in self.labels.items():
            if (
                not isinstance(ref, str)
                or not ref.strip()
                or not isinstance(label, str)
                or not label.strip()
                or "\n" in label
            ):
                raise ModelValidationError(
                    "A presentation label maps a node ref to one non-empty line."
                )
            if ref.strip() in labels:
                raise ModelValidationError(
                    f"Presentation declares a label for {ref.strip()!r} twice."
                )
            labels[ref.strip()] = label.strip()
        object.__setattr__(self, "labels", MappingProxyType(labels))

    def label_of(self, ref: str, declared: str | None = None) -> str | None:
        """This language's label for a node, falling back to the one it declares.

        The translation table wins, then the localized routing title, then the
        label written beside the node. None means nobody named it.
        """

        label = self.labels.get(ref)
        if label is not None:
            return label
        node = self.nodes.get(ref)
        return node.title if node is not None else declared


@dataclass(frozen=True, slots=True, kw_only=True)
class PresentationCatalog:
    """Localized presentations selected by a normalized BCP-47-style tag.

    Resolution tries the exact tag, successively broader parent tags, and the
    declared default. For example, ``zh-Hans-CN`` tries ``zh-Hans-CN``,
    ``zh-Hans``, ``zh``, then the default. The catalog is open to any future
    locale; Contexture gives no special status to English or Chinese.
    """

    default_locale: str
    locales: Mapping[str, Presentation]

    def __post_init__(self) -> None:
        default = normalize_locale(self.default_locale)
        normalized: dict[str, Presentation] = {}
        if not isinstance(self.locales, Mapping) or not self.locales:
            raise ModelValidationError(
                "A PresentationCatalog needs at least one locale."
            )
        for locale, presentation in self.locales.items():
            tag = normalize_locale(locale)
            if tag in normalized:
                raise ModelValidationError(
                    f"PresentationCatalog declares locale {tag!r} twice."
                )
            if not isinstance(presentation, Presentation):
                raise ModelValidationError(
                    f"Presentation locale {tag!r} must contain a Presentation."
                )
            normalized[tag] = presentation
        if default not in normalized:
            raise ModelValidationError(
                f"PresentationCatalog default locale {default!r} is not declared."
            )
        object.__setattr__(self, "default_locale", default)
        object.__setattr__(self, "locales", MappingProxyType(normalized))

    def resolve(self, locale: str | None = None) -> tuple[str, Presentation]:
        """Return the matched locale and immutable presentation."""

        requested = normalize_locale(locale or self.default_locale)
        parts = requested.split("-")
        candidates = ["-".join(parts[:end]) for end in range(len(parts), 0, -1)]
        candidates.append(self.default_locale)
        for candidate in candidates:
            presentation = self.locales.get(candidate)
            if presentation is not None:
                return candidate, presentation
        raise AssertionError("the validated default locale must resolve")


PresentationSource: TypeAlias = Presentation | PresentationCatalog


def normalize_locale(locale: str) -> str:
    """Normalize a practical BCP-47 language tag without fixing a locale set."""

    if not isinstance(locale, str) or not locale.strip():
        raise ModelValidationError("A presentation locale must be a non-empty string.")
    raw_parts = locale.strip().replace("_", "-").split("-")
    if (
        not 2 <= len(raw_parts[0]) <= 8
        or not raw_parts[0].isalpha()
        or any(not part or len(part) > 8 or not part.isalnum() for part in raw_parts[1:])
    ):
        raise ModelValidationError(
            f"Presentation locale {locale!r} is not a valid BCP-47-style tag."
        )
    normalized = [raw_parts[0].lower()]
    for part in raw_parts[1:]:
        if len(part) == 4 and part.isalpha():
            normalized.append(part.title())
        elif (len(part) == 2 and part.isalpha()) or (
            len(part) == 3 and part.isdigit()
        ):
            normalized.append(part.upper())
        else:
            normalized.append(part.lower())
    return "-".join(normalized)


def resolve_presentation(
    source: PresentationSource,
    locale: str | None = None,
) -> tuple[str | None, Presentation]:
    """Resolve either a language-neutral presentation or a localized catalog."""

    if isinstance(source, PresentationCatalog):
        return source.resolve(locale)
    if not isinstance(source, Presentation):
        raise ModelValidationError(
            "Presentation source must be a Presentation or PresentationCatalog."
        )
    return (normalize_locale(locale) if locale is not None else None), source


__all__ = [
    "GatewayPresentation",
    "NodePresentation",
    "OutcomePresentation",
    "Presentation",
    "PresentationCatalog",
    "PresentationSource",
    "normalize_locale",
    "resolve_presentation",
]
