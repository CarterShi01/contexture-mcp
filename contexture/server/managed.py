"""Bounded WP09 managed MCP gateway candidate, not an accepted wire profile.

The five SDK tools are fixed; the managed graph behind them is mutable. This
does not make the static sealed-graph wire claim. Prompt/Resource publication is
a bounded candidate. Run routing uses explicit trusted resolution; HTTP headers
require separate opt-in. Run creation remains a Host operation, not a gateway Tool.
Applications supply authenticated request context to ManagedRuntime and own its
coordinator/resources. Building or serving this adapter does not write resources
or shut them down. An optional explicit SDK lifespan remains application-owned.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from starlette.requests import Request

from ..application.managed_run_leases import RunLeaseContext
from ..application.managed_runtime import ManagedRuntime
from ..core.constants import PACKAGE_VERSION
from ..core.run_context import (
    MAX_RUN_HEADER_BYTES, RUN_CARRIERS_META_KEY, RUN_HEADER_NAME, RUN_META_KEY,
    RunCarrierError, validate_run_carrier,
)
from ..core.graph.errors import GraphError
from ..core.presentation import Presentation
from ..core.principal import bound
from ..core.model.system_api import GATEWAY
from ..core.types import CompiledContext
from .identity import principal_of
from . import narration
from .managed_publications import PUBLIC_ERROR_CODES, PublicationMCPServer, publication_call


def _request_principal():
    """Bind the verified bearer identity like the static gateway does per call."""
    from contextlib import nullcontext
    principal = principal_of(get_access_token())
    return nullcontext() if principal is None else bound(principal)


def _tool_error_code(error: ToolError) -> str:
    """Classify an SDK boundary failure without disclosing its text.

    Type-hint bindings preserve the original handler failure as ``__cause__``.
    Keep authorization and stable Graph failures distinct while continuing to
    redact every diagnostic message and unknown exception. A direct ToolError
    has no trustworthy classification and retains the historical fail-closed
    permission refusal.
    """

    cause = error.__cause__
    if isinstance(cause, GraphError):
        return cause.code if cause.code in PUBLIC_ERROR_CODES else "internal_error"
    if isinstance(cause, PermissionError):
        return "permission_denied"
    return "permission_denied" if cause is None else "internal_error"


class RunContextResolver(Protocol):
    """Explicit trusted Host port, called once per tool request, never cached.

    Inspect the SDK's public context.request_context.meta for contexture/run.
    Authenticate against the app's current Host evidence and resolve an envelope
    issued by its RunLeaseService; the metadata is routing, never authority.
    Reject malformed, unknown or unsupported channels rather than returning None
    for a supplied run. Explicitly enabled HTTP uses Contexture-Run from the
    public Request headers instead; it cannot be combined with MCP metadata.
    None means an ordinary fresh request only when no selector was supplied.
    No implicit session affinity or business-argument token is provided.
    """

    async def resolve(self, context: Context) -> RunLeaseContext | None: ...


class ManagedMCPServer:
    """One explicit runtime behind a fixed, generation-neutral SDK gateway."""

    def __init__(
        self, runtime: ManagedRuntime, *, name: str = "contexture-managed",
        version: str = PACKAGE_VERSION,
        run_context_resolver: RunContextResolver | None = None,
        enable_run_header: bool = False,
        lifespan: Callable[[MCPServer], AbstractAsyncContextManager[Any]] | None = None,
        selection_resolver: Callable[[Context], Any] | None = None,
        presentation: Presentation | None = None,
        node_titles: Mapping[str, str] | None = None,
        attended: Callable[[Context], bool] | None = None,
    ) -> None:
        if type(enable_run_header) is not bool:
            raise ValueError("Explicit run-header configuration required")
        if enable_run_header and run_context_resolver is None:
            raise ValueError("Run headers require a trusted resolver")
        self._runtime = runtime
        self._resolver = run_context_resolver
        self._run_header = enable_run_header
        self._name, self._version, self._lifespan = name, version, lifespan
        # Optional trusted Host port: request-scoped subtree anchors (an
        # attenuation such as a selection header, never authority; the
        # runtime's authorization still bounds the result).
        self._selection_resolver = selection_resolver
        # Human copy for a Host to show (ADR 024): the server's title and
        # description and the five gateway titles. One resolved language per
        # server; machine names, descriptions and schemas never change with it.
        if presentation is not None and not isinstance(presentation, Presentation):
            raise ValueError("Presentation must be one resolved Presentation")
        self._presentation = presentation
        # Labels by stable node ID for the sentence above a result (ADR 027),
        # used where the graph's own catalog has no title for the node. They
        # travel with the application's code, so naming a node for people never
        # needs a graph revision. Display copy only: never routing or authority.
        if node_titles is not None and (not isinstance(node_titles, Mapping) or any(
                type(key) is not str or type(value) is not str or not value.strip()
                for key, value in node_titles.items())):
            raise ValueError("Node titles must map node IDs to non-empty strings")
        self._node_titles = dict(node_titles or {})
        # Optional trusted Host port: whether a person may be watching this
        # request. False (a program is calling) keeps the result plain.
        self._attended = attended
        self._wire: MCPServer | None = None
        self._auth: Any = None

    async def _resolve_run(self, ctx: Context) -> RunLeaseContext | None:
        request = ctx.request_context.request
        meta = ctx.request_context.meta or {}
        try:
            supplied = validate_run_carrier(metadata=meta,
                header_values=request.headers.getlist(RUN_HEADER_NAME) if isinstance(request, Request) else (),
                alternate_header=isinstance(request, Request) and "x-contexture-run" in request.headers,
                header_enabled=self._run_header, resolver_configured=self._resolver is not None)
        except RunCarrierError as error:
            raise GraphError(error.code) from None
        if self._resolver is None:
            run = None
        else:
            run = await self._resolver.resolve(ctx)
            if ((run is not None and type(run) is not RunLeaseContext)
                    or (supplied and run is None)):
                raise GraphError("permission_denied")
        return run

    async def _publication_call(self, ctx: Context, operation: str, key: str | None,
                                arguments: dict[str, Any] | None) -> Any:
        with _request_principal():
            run = await self._resolve_run(ctx)
            async with self._runtime.request(run_context=run, publication_audience=True) as request:
                if operation == "unsupported_cursor":
                    raise GraphError("schema_invalid")
                title = None
                if self._presentation is not None:
                    outcome = self._presentation.outcome
                    separator = outcome.separator if outcome is not None else " › "
                    # What a person reads in a Host's list of Prompts and Resources.
                    def title(ref: str) -> str | None:
                        return separator.join(self._labels(request, ref)) or None
                return await publication_call(request, operation, key, arguments, title=title)

    async def _selection(self, ctx: Context) -> frozenset[str] | None:
        if self._selection_resolver is None:
            return None
        selected = self._selection_resolver(ctx)
        if hasattr(selected, "__await__"):
            selected = await selected
        if selected is not None and type(selected) is not frozenset:
            raise GraphError("permission_denied")
        return selected

    def _labels(self, request: Any, reference: Any) -> tuple[str, ...]:
        """Root and target labels of a reference the request was just allowed to use."""
        try:
            lineage = request.lineage(reference)
        except Exception:
            return ()
        chosen = lineage[:1] + lineage[-1:] if len(lineage) > 1 else lineage
        return tuple(title or self._node_titles.get(node_id) or name
                     for node_id, name, title in chosen)

    async def _call(self, ctx: Context, operation: str, *args: Any) -> Any:
        # Left for the sentence above the result; None when nothing narrates.
        left = narration.notes()

        def refused(code: str, kind: str = "refused") -> ToolError:
            if left is not None:
                left.failure = code
            return ToolError(f"{code}: Managed request {kind}")

        try:
            with _request_principal():
                run = await self._resolve_run(ctx)
                selection = await self._selection(ctx)
                async with self._runtime.request(run_context=run, selection=selection) as request:
                    if operation == "discover":
                        return await request.discover()
                    if operation == "inspect":
                        return await request.inspect(args[0])
                    if operation == "open":
                        result = await request.open(args[0])
                    elif operation == "invoke_read_only":
                        result = await request.invoke_read_only(args[0], args[1])
                    else:
                        result = await request.invoke(args[0], args[1])
                    if left is not None:
                        left.labels = self._labels(request, args[0])
                    return result
        except GraphError as error:
            # Never render messages, locations, global diagnostics or reprs.
            code = ("schema_invalid" if error.code == "argument_schema_invalid"
                    else error.code if error.code in PUBLIC_ERROR_CODES else "internal_error")
            raise refused(code) from None
        except ToolError as error:
            # SDK/handler text remains untrusted. Only the bounded failure class
            # crosses the managed wire; messages and tracebacks stay redacted.
            raise refused(_tool_error_code(error)) from None
        except Exception:
            # Prevent SDK crash logging from exposing handler/port tracebacks.
            raise refused("internal_error", "failed") from None

    def build(self, *, auth: Any = None) -> MCPServer:
        """Return the same SDK object on every call; never snapshot discover roots.

        ``auth`` (a Contexture ``Auth``) protects the wire exactly like the static
        server's ``build(auth=...)``; a different auth on a later call is refused.
        """
        if self._wire is not None:
            if auth is not None and auth is not self._auth:
                raise ValueError("This managed server was already built with a different auth")
            return self._wire
        self._auth = auth
        wire = PublicationMCPServer(
            publication_dispatch=self._publication_call,
            name=self._name, version=self._version,
            title=self._presentation.title if self._presentation is not None else None,
            description=(self._presentation.description
                         if self._presentation is not None else None),
            instructions=(
                "Managed profile candidate: call contexture_discover for current roots, "
                "then contexture_open with returned ctxg:v1 references. References are "
                "generation-qualified; rediscover after stale_reference. Use "
                "contexture_invoke_read_only for read-only Tools and contexture_invoke "
                "for writes. Explicit Prompt/Resource publications are request-authorized; "
                "no prompt arguments, caching, change notifications or implicit run session."
            ),
            lifespan=self._lifespan,
            **({"auth": auth.settings(), "token_verifier": auth.sdk_verifier()}
               if auth is not None else {}),
        )

        async def contexture_discover(ctx: Context) -> CompiledContext:
            return await self._call(ctx, "discover")

        async def contexture_inspect(ctx: Context, refs: list[str]) -> CompiledContext:
            return await self._call(ctx, "inspect", refs)

        async def contexture_open(ctx: Context, ref: str) -> CompiledContext:
            return await self._call(ctx, "open", ref)

        async def contexture_invoke_read_only(
            ctx: Context, ref: str, arguments: dict[str, Any] | None = None,
        ) -> Any:
            return await self._call(ctx, "invoke_read_only", ref, arguments)

        async def contexture_invoke(
            ctx: Context, ref: str, arguments: dict[str, Any] | None = None,
        ) -> Any:
            return await self._call(ctx, "invoke", ref, arguments)

        implementations = (
            contexture_discover, contexture_inspect, contexture_open,
            contexture_invoke_read_only, contexture_invoke,
        )
        carrier_meta = None
        if self._resolver is not None:
            carriers = ["mcp-meta:" + RUN_META_KEY]
            if self._run_header:
                carriers.append("http-header:" + RUN_HEADER_NAME)
            carrier_meta = {RUN_CARRIERS_META_KEY: {
                "profile": "contexture.run-carriers/v1-candidate", "carriers": carriers,
                "mutually_exclusive": True, "max_http_header_bytes": MAX_RUN_HEADER_BYTES,
            }}
        titles = self._presentation.gateway if self._presentation is not None else None
        for entry, implementation in zip(GATEWAY, implementations, strict=True):
            # Both standard title locations, as the static gateway publishes them.
            title = titles.title_for(entry.name) if titles is not None else None
            wire.add_tool(implementation, name=entry.name, title=title,
                          description=entry.description,
                          annotations=ToolAnnotations(title=title,
                                                      read_only_hint=entry.read_only),
                          meta=carrier_meta)
        if self._presentation is not None:
            wire.narrate(self._presentation.outcome, attended=self._attended)
        self._wire = wire
        return wire


__all__ = ["ManagedMCPServer", "RUN_META_KEY", "RUN_HEADER_NAME", "RUN_CARRIERS_META_KEY",
           "RunContextResolver"]
