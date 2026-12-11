"""The sentence a person reads above a gateway result (ADR 027).

A Host shows the first lines of a ``tools/call`` result and folds the rest. The
result of a gateway call is a JSON payload written for a model, so what a
person watching an agent sees is ``{`` and a few keys. When an application
declares an `OutcomePresentation`, this module puts one sentence in front of
that payload, as its own text block:

    content[0]   "Read Projects › List projects"      for the person
    content[1:]  the payload, byte for byte            for the model

**A narrated result is text and only text.** Several Hosts, once a result
carries ``structuredContent``, show and forward that alone and drop every text
block, the sentence with it; others read text only. Text is the one channel
every Host both shows and forwards, in order. So a narrated gateway declares no
``outputSchema`` and returns no ``structuredContent``: the payload block is the
same JSON, and it is now the only copy.

A program is not a person. A Host port (``attended``) may say that nobody
watches a request; that request gets the result exactly as it was before
narration existed, structured result included. An application that declares no
outcome gets that result for every request, and its Tool list is unchanged.

The sentence is built from declared copy and node labels only. It never quotes
arguments, results or diagnostics, and a failure is named by its stable public
code or not at all, so narration cannot disclose what the refusal withheld.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from typing import Any

from mcp.server.mcpserver import Context
from mcp_types import Annotations, CallToolResult, TextContent

from ..core.model.system_api import GATEWAY
from ..core.presentation import OutcomePresentation

_GATEWAY_NAMES = frozenset(entry.name for entry in GATEWAY)


class Notes:
    """What one gateway call leaves behind for its sentence."""

    __slots__ = ("labels", "count", "failure")

    def __init__(self) -> None:
        self.labels: tuple[str, ...] = ()
        self.count = 0
        self.failure: str | None = None


_current: ContextVar[Notes | None] = ContextVar("contexture_narration", default=None)


def notes() -> Notes | None:
    """The notes of the call being served, or None when nothing narrates it."""

    return _current.get()


#: Given a gateway tool name and its arguments, the labels of a finished call.
Describe = Callable[[str, Mapping[str, Any]], tuple[str, ...]]

#: Whether a person may be watching this request. False keeps the result plain.
Attended = Callable[[Context], bool]


class NarratedCalls:
    """Mixin for an SDK server: prepend the outcome sentence to gateway results.

    Mixed in before ``MCPServer``. ``outcome=None`` leaves every call untouched.
    ``describe`` serves a wire whose gateway wrappers leave no notes (the static
    server, where a reference is its own path); a wire that knows more (the
    managed server, where a reference is opaque) writes `Notes` instead.
    """

    _outcome: OutcomePresentation | None = None
    _describe: Describe | None = None
    _attended: Attended | None = None

    def narrate(
        self,
        outcome: OutcomePresentation | None,
        describe: Describe | None = None,
        attended: Attended | None = None,
    ) -> None:
        self._outcome, self._describe, self._attended = outcome, describe, attended

    async def list_tools(self) -> Any:
        tools = await super().list_tools()  # type: ignore[misc]
        if self._outcome is None:
            return tools
        # One static list for every caller: a narrated gateway promises text.
        return [
            tool.model_copy(update={"output_schema": None})
            if tool.name in _GATEWAY_NAMES
            else tool
            for tool in tools
        ]

    def _watched(self, ctx: Any) -> bool:
        if self._attended is None:
            return True
        try:
            return self._attended(Context(request_context=ctx, mcp_server=self)) is True  # type: ignore[arg-type]
        except Exception:
            # Unsure who is asking: the plain result is the one nothing breaks on.
            return False

    async def _handle_call_tool(self, ctx: Any, params: Any) -> Any:
        outcome = self._outcome
        if outcome is None or params.name not in _GATEWAY_NAMES or not self._watched(ctx):
            return await super()._handle_call_tool(ctx, params)  # type: ignore[misc]
        left = Notes()
        token = _current.set(left)
        try:
            result = await super()._handle_call_tool(ctx, params)  # type: ignore[misc]
        finally:
            _current.reset(token)
        if not isinstance(result, CallToolResult):
            return result
        # A sentence is a courtesy. Nothing that goes wrong while writing it may
        # change, delay or fail the call it describes.
        try:
            arguments = params.arguments or {}
            if result.is_error:
                sentence = outcome.sentence(params.name, failure=left.failure or "")
            else:
                labels, count = left.labels, left.count
                if self._describe is not None and not labels:
                    labels = self._describe(params.name, arguments)
                if not count and isinstance(arguments.get("refs"), list):
                    count = len(arguments["refs"])
                sentence = outcome.sentence(params.name, labels=labels, count=count)
            if not sentence:
                return result
            said = TextContent(
                type="text", text=sentence, annotations=Annotations(audience=["user"])
            )
            return result.model_copy(
                update={"content": [said, *result.content], "structured_content": None}
            )
        except Exception:
            return result


def path_labels(titles: Mapping[str, str], reference: object) -> tuple[str, ...]:
    """Root and target labels of a static path reference such as ``a/b/c``."""

    if not isinstance(reference, str):
        return ()
    segments = [part for part in reference.partition("#")[0].strip("/").split("/") if part]
    if not segments:
        return ()
    root, whole = segments[0], "/".join(segments)
    labels = [titles.get(root, root)]
    if len(segments) > 1:
        labels.append(titles.get(whole, segments[-1]))
    return tuple(labels)


__all__ = ["Attended", "Describe", "NarratedCalls", "Notes", "notes", "path_labels"]
