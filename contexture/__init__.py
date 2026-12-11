"""Contexture — one Controller framework for agent and human Views.

An application declares its roles, skills and tools once against this object
model. Contexture can publish that declaration through a native MCP server for
agents and explicit REST routes for human-facing dashboards.

It does not run an agent loop, choose tools, or talk to a model. Those belong
to the runtime that connects.

The package is layered, and the layering is the architecture:

    contexture.core.model          the kernel: what a capability is, where it
                                   hangs, and the five calls an agent makes
    contexture.core.mcp_interface  what each MCP primitive carries; still no SDK
    contexture.application         lazy declarations; explicit managed owner module
    contexture.core.graph          pure managed graph values and transactions
    contexture.server              compilation and the native MCP Host adapter
    contexture.web                 the explicit REST/ASGI Host adapter

Each layer may import the ones below it and never the reverse. This facade
exports what a business developer *declares* with, and nothing the framework
*runs* with: importing it loads neither the forest, nor the five entry points,
nor `contexture.server`, nor the SDK, so a project that only models context
pays for only that.
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .application import Contexture as Contexture

if TYPE_CHECKING:
    from .core import (
        Channels as Channels,
        ContextureError as ContextureError,
        DeclarationError as DeclarationError,
        DuplicateNameError as DuplicateNameError,
        ExplicitSchemaTool as ExplicitSchemaTool,
        GatewayPresentation as GatewayPresentation,
        ModelValidationError as ModelValidationError,
        NodeNotFoundError as NodeNotFoundError,
        NodePresentation as NodePresentation,
        OutcomePresentation as OutcomePresentation,
        Principal as Principal,
        Presentation as Presentation,
        PresentationCatalog as PresentationCatalog,
        PostProcess as PostProcess,
        PreProcess as PreProcess,
        Role as Role,
        Skill as Skill,
        Tool as Tool,
        binding_instruction as binding_instruction,
        current_graph as current_graph,
        current_principal as current_principal,
        current_telemetry as current_telemetry,
    )
from .core.constants import PACKAGE_VERSION as __version__

# The two planes a declaration writes on arrive through one import, because
# which of them a thing belongs to is a modelling decision and not a question
# about this package's directories. `Prompt` and `Resource` are *constructed*
# where the three above are *subclassed*; that difference is stated in their
# own docstrings and enforced when a subclass is attempted, not spelled out in
# an import path a reader has to decode.
#
# It costs nothing to put them here: `core.mcp_interface` stands only on the
# shared ground, so importing this facade still loads no disclosure layer and
# no SDK.
if TYPE_CHECKING:
    from .core.mcp_interface import Prompt as Prompt, Resource as Resource


def __getattr__(name: str) -> object:
    """Resolve declarations without loading unrelated layers on package import."""

    if name == "Contexture":
        module = ".application"
    elif name in {"Prompt", "Resource"}:
        module = ".core.mcp_interface"
    elif name in __all__ and name != "__version__":
        module = ".core"
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(__all__)

__all__ = [
    "Channels",
    "Contexture",
    "ContextureError",
    "DeclarationError",
    "DuplicateNameError",
    "ExplicitSchemaTool",
    "GatewayPresentation",
    "ModelValidationError",
    "NodeNotFoundError",
    "NodePresentation",
    "OutcomePresentation",
    "Principal",
    "Presentation",
    "PresentationCatalog",
    "Prompt",
    "PostProcess",
    "PreProcess",
    "Resource",
    "Role",
    "Skill",
    "Tool",
    "__version__",
    "binding_instruction",
    "current_graph",
    "current_principal",
    "current_telemetry",
]
