"""ADR 027: one sentence for the person above each gateway result.

Both wires are driven through the official ClientSession, because the sentence
is added where a result leaves the server, not where a gateway function returns.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from contexture import (
    Contexture, GatewayPresentation, ModelValidationError, NodePresentation,
    OutcomePresentation, Presentation, PresentationCatalog, Role, Skill, Tool,
)
from contexture.core.constants import (
    DISCOVER_TOOL, INSPECT_TOOL, INVOKE_READ_ONLY_TOOL, INVOKE_TOOL, OPEN_TOOL,
)
from contexture.server import compile_application, node_labels
from contexture.server.managed import ManagedMCPServer
from contexture.server.managed_publications import PUBLIC_ERROR_CODES
from contexture.server.narration import path_labels
from tests.test_managed_mcp import session
from tests.test_managed_runtime import ref, setup, system as system, uid

ZH = OutcomePresentation(
    discover="已列出能力", inspect="已比较 {count} 项", open="已打开：{target}",
    invoke_read_only="已读取：{target}", invoke="已完成：{target}",
    failed="未完成：{reason}", unknown_reason="没有办成",
    reasons={"permission_denied": "没有权限"},
)


def test_outcome_sentences_are_declared_copy_and_nothing_else():
    default = OutcomePresentation()
    assert default.sentence(DISCOVER_TOOL) == "Listed what is available"
    assert default.sentence(INSPECT_TOOL, count=3) == "Compared 3 capabilities"
    assert default.sentence(OPEN_TOOL, labels=("Projects", "Organize")) == "Opened Projects › Organize"
    assert default.sentence(INVOKE_READ_ONLY_TOOL, labels=("Projects",)) == "Read Projects"
    assert default.sentence(INVOKE_TOOL, labels=("Work", "Create task")) == "Done: Work › Create task"
    # Every public failure code has a phrase; an unknown one has the general phrase.
    assert set(default.reasons) >= PUBLIC_ERROR_CODES | {"internal_error"}
    assert default.sentence(INVOKE_TOOL, failure="wrong_door") == \
        "Not completed: it was asked through the wrong door"
    assert default.sentence(INVOKE_TOOL, failure="") == \
        "Not completed: the request could not be carried out"
    # Declared reasons are laid over the defaults, never instead of them.
    assert ZH.sentence(OPEN_TOOL, failure="permission_denied") == "未完成：没有权限"
    assert ZH.reasons["stale_reference"] == default.reasons["stale_reference"]
    assert ZH.sentence(OPEN_TOOL, failure="never-heard-of-it") == "未完成：没有办成"
    # A label cannot forge a second line, and blank labels are dropped.
    assert default.sentence(INVOKE_READ_ONLY_TOOL, labels=("A\n{\"ok\": true}", " ", "B")) == \
        'Read A {"ok": true} › B'
    # Braces in a label are data, not template fields.
    assert default.sentence(OPEN_TOOL, labels=("{count}",)) == "Opened {count}"


@pytest.mark.parametrize("declared", [
    {"open": ""}, {"open": "two\nlines"}, {"open": "Opened {ref}"}, {"discover": "Listed {target}"},
    {"inspect": "Compared {count:>3}"}, {"failed": "No: {reason!r}"}, {"open": "Opened {"},
    {"reasons": {"permission_denied": ""}}, {"reasons": ["permission_denied"]},
    {"unknown_reason": "because {reason}"}, {"separator": ""},
])
def test_outcome_declarations_are_validated(declared):
    with pytest.raises(ModelValidationError):
        OutcomePresentation(**declared)


def test_presentation_takes_an_outcome_or_nothing():
    assert Presentation().outcome is None
    assert Presentation(outcome=ZH).outcome is ZH
    with pytest.raises(ModelValidationError, match="OutcomePresentation"):
        Presentation(outcome="已完成")  # type: ignore[arg-type]


def test_static_path_labels_name_the_root_and_the_target():
    titles = {"project": "项目", "project/resource/read": "读取资料"}
    assert path_labels(titles, "project") == ("项目",)
    assert path_labels(titles, "project/resource/read") == ("项目", "读取资料")
    assert path_labels(titles, "project/resource/list") == ("项目", "list")
    assert path_labels(titles, "other/thing#file.md") == ("other", "thing")
    assert path_labels(titles, "") == path_labels(titles, None) == path_labels(titles, ["x"]) == ()


def same_gateway_but_text_only(bare, narrated):
    """A narrated gateway is the same five Tools, promising text instead of a schema."""
    assert [tool.name for tool in narrated.tools] == [tool.name for tool in bare.tools]
    assert any(tool.output_schema is not None for tool in bare.tools)
    for before, after in zip(bare.tools, narrated.tools, strict=True):
        assert after.output_schema is None
        assert after == before.model_copy(update={"output_schema": None})


def said(result):
    """The sentence block and the rest, checked for the contract every Host relies on."""
    first, *rest = result.content
    assert first.type == "text" and "\n" not in first.text
    assert first.annotations is not None and first.annotations.audience == ["user"]
    return first.text, rest


@pytest.mark.asyncio
@pytest.mark.parametrize("modern", [True, False])
async def test_managed_results_open_with_the_sentence_and_keep_the_payload(system, modern):
    coordinator, authority, runtime = await setup(system)
    plain = ManagedMCPServer(runtime)
    narrated = ManagedMCPServer(runtime, presentation=Presentation(outcome=ZH),
                                node_titles={"r": "读取样例", "unknown-node": "无关"})
    calls = [
        (DISCOVER_TOOL, {}, "已列出能力"),
        (INSPECT_TOOL, {"refs": [ref("r"), ref("w")]}, "已比较 2 项"),
        (OPEN_TOOL, {"ref": ref("r")}, "已打开：读取样例"),
        (INVOKE_READ_ONLY_TOOL, {"ref": ref("r")}, "已读取：读取样例"),
        # No Host label and no catalog title: the node's own name.
        (INVOKE_TOOL, {"ref": ref("w")}, "已完成：w"),
        (INVOKE_TOOL, {"ref": ref("r")}, "未完成：" + OutcomePresentation().reasons["wrong_door"]),
        (INVOKE_READ_ONLY_TOOL, {"ref": ref("r"), "arguments": {"value": "many"}},
         "未完成：" + OutcomePresentation().reasons["schema_invalid"]),
        (OPEN_TOOL, {"ref": ref("r", generation=999)},
         "未完成：" + OutcomePresentation().reasons["stale_reference"]),
        (OPEN_TOOL, {"ref": "not-a-reference"}, None),
    ]
    try:
        async with session(plain, modern=modern) as bare, session(narrated, modern=modern) as client:
            same_gateway_but_text_only(await bare.list_tools(), await client.list_tools())
            for name, arguments, sentence in calls:
                before = await bare.call_tool(name, arguments)
                after = await client.call_tool(name, arguments)
                text, rest = said(after)
                if sentence is not None:
                    assert text == sentence, (name, arguments)
                else:
                    assert text.startswith("未完成：")
                # The payload a model reads is exactly what it was, and it is the
                # only copy: a structured result would hide the sentence in Hosts
                # that show and forward nothing else once one is present.
                assert rest == before.content
                assert after.structured_content is None
                assert after.is_error == before.is_error
                # A failure names its public code's phrase and nothing from the call.
                if after.is_error:
                    assert "ctxg" not in text and "many" not in text
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_an_unattended_request_gets_the_plain_result(system):
    """A program, or a client written before narration, sees what it always saw."""
    coordinator, authority, runtime = await setup(system)
    watching: list[bool | Exception] = [True]

    def attended(ctx):
        assert ctx.request_context is not None
        answer = watching[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    narrated = ManagedMCPServer(runtime, presentation=Presentation(outcome=ZH), attended=attended)
    try:
        async with session(ManagedMCPServer(runtime)) as bare, session(narrated) as client:
            for name, arguments in ((DISCOVER_TOOL, {}), (OPEN_TOOL, {"ref": ref("r")}),
                                    (INVOKE_READ_ONLY_TOOL, {"ref": ref("r")}),
                                    (INVOKE_TOOL, {"ref": ref("r")})):
                before = await bare.call_tool(name, arguments)
                watching[0] = True
                assert said(await client.call_tool(name, arguments))[1] == before.content
                # Unattended, and "could not tell", both mean the plain result.
                for answer in (False, RuntimeError("no idea"), "yes"):
                    watching[0] = answer  # type: ignore[assignment]
                    after = await client.call_tool(name, arguments)
                    assert (after.content, after.structured_content, after.is_error) == \
                        (before.content, before.structured_content, before.is_error)
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_managed_wire_without_an_outcome_is_unchanged(system):
    coordinator, authority, runtime = await setup(system)
    titled = ManagedMCPServer(runtime, presentation=Presentation(
        title="Service", gateway=GatewayPresentation()), node_titles={"r": "Read sample"})
    try:
        async with session(ManagedMCPServer(runtime)) as bare, session(titled) as client:
            assert [tool.output_schema for tool in (await client.list_tools()).tools] == \
                [tool.output_schema for tool in (await bare.list_tools()).tools]
            for name, arguments in ((DISCOVER_TOOL, {}), (INVOKE_READ_ONLY_TOOL, {"ref": ref("r")}),
                                    (INVOKE_TOOL, {"ref": ref("r")})):
                before, after = await bare.call_tool(name, arguments), await client.call_tool(name, arguments)
                assert (after.content, after.structured_content, after.is_error) == \
                    (before.content, before.structured_content, before.is_error)
    finally:
        await coordinator.shutdown()


@pytest.mark.asyncio
async def test_lineage_is_display_material_for_what_the_request_may_see(system):
    coordinator, authority, runtime = await setup(system)
    try:
        async with runtime.request() as request:
            assert request.lineage(ref("r")) == (("r", "r", None),)
            assert request.lineage(ref("r") + "#notes/a.md") == (("r", "r", None),)
            assert request.lineage(ref("r", generation=999)) == ()
            assert request.lineage(ref("r", graph="other")) == ()
            assert request.lineage("not-a-reference") == request.lineage(None) == ()  # type: ignore[arg-type]
        async with runtime.request(selection=frozenset({"w"})) as narrowed:
            # Outside this request's scope: nothing to say about it.
            assert narrowed.lineage(ref("r")) == ()
    finally:
        await coordinator.shutdown()


def test_managed_labels_prefer_the_graph_then_the_host_then_the_name():
    server = ManagedMCPServer(object(), node_titles={"root": "Host root", "leaf": "Host leaf"})  # type: ignore[arg-type]
    request = SimpleNamespace(lineage=lambda _ref: (
        ("root", "root-name", "Graph root"), ("mid", "mid-name", None), ("leaf", "leaf-name", None)))
    assert server._labels(request, "any") == ("Graph root", "Host leaf")
    alone = SimpleNamespace(lineage=lambda _ref: (("other", "other-name", None),))
    assert server._labels(alone, "any") == ("other-name",)

    def broken(_ref):
        raise RuntimeError("no lineage")
    assert server._labels(SimpleNamespace(lineage=broken), "any") == ()
    for wrong in ({"a": ""}, {"a": 1}, {1: "a"}, ["a"]):
        with pytest.raises(ValueError):
            ManagedMCPServer(object(), node_titles=wrong)  # type: ignore[arg-type]


class _Lookup(Tool):
    def __init__(self) -> None:
        super().__init__(name="look-up", description="Look one order up.", read_only=True,
                         label="查订单")

    async def invoke(self, order: str = "A1") -> dict:
        return {"order": order, "state": "shipped"}


class _Refund(Skill):
    def __init__(self) -> None:
        super().__init__(name="refund", description="Refund an order.",
                         instructions="Look the order up, then refund it.", label="退款")


class _Orders(Role):
    def __init__(self) -> None:
        super().__init__(name="orders", description="Handle orders.",
                         instructions="Find the order first.", label="订单",
                         skills=[_Refund()], tools=[_Lookup()])


class _Desk(Role):
    def __init__(self) -> None:
        super().__init__(name="desk", description="Serve customers.",
                         instructions="Start with the order.", label="服务台",
                         children=[_Orders()])


def _desk(presentation):
    return compile_application(Contexture(name="narration-probe", roots=(_Desk,),
                                          presentation=presentation))


@pytest.mark.asyncio
async def test_static_results_open_with_the_sentence_and_keep_the_payload():
    catalog = PresentationCatalog(default_locale="zh-CN", locales={
        "zh-CN": Presentation(outcome=ZH),
        # English names two nodes its own way and inherits the rest as declared.
        "en": Presentation(outcome=OutcomePresentation(),
                           labels={"desk": "Service desk", "desk/orders/look-up": "Look up an order"}),
    })
    silent = PresentationCatalog(default_locale="zh-CN", locales={
        "zh-CN": Presentation(), "en": Presentation()})
    chinese, english = _desk(catalog).server(), _desk(catalog).server(locale="en")
    async with session(_desk(silent).server()) as bare, \
            session(chinese) as client, session(english) as other:
        same_gateway_but_text_only(await bare.list_tools(), await client.list_tools())
        for name, arguments, zh, en in (
            (DISCOVER_TOOL, {}, "已列出能力", "Listed what is available"),
            (INSPECT_TOOL, {"refs": ["desk"]}, "已比较 1 项", "Compared 1 capabilities"),
            (OPEN_TOOL, {"ref": "desk"}, "已打开：服务台", "Opened Service desk"),
            # The module and the thing; the path between is left out.
            (OPEN_TOOL, {"ref": "desk/orders/refund"}, "已打开：服务台 › 退款",
             "Opened Service desk › 退款"),
            (INVOKE_READ_ONLY_TOOL, {"ref": "desk/orders/look-up"}, "已读取：服务台 › 查订单",
             "Read Service desk › Look up an order"),
            (OPEN_TOOL, {"ref": "no/such/node"}, "未完成：没有办成",
             "Not completed: the request could not be carried out"),
        ):
            before = await bare.call_tool(name, arguments)
            for wire, sentence in ((client, zh), (other, en)):
                after = await wire.call_tool(name, arguments)
                text, rest = said(after)
                assert text == sentence
                # A label is for people: it is in the sentence and nowhere in the payload.
                assert rest == before.content
                assert after.structured_content is None
                assert after.is_error == before.is_error


def test_an_application_that_narrates_must_name_every_node():
    """Declared beside the capability, enforced where the graph is compiled."""
    class Unnamed(Tool):
        def __init__(self) -> None:
            super().__init__(name="count", description="Count orders.", read_only=True)

        async def invoke(self) -> dict:
            return {"count": 0}

    class Shop(Role):
        def __init__(self) -> None:
            super().__init__(name="shop", description="Run the shop.", instructions="Count.",
                             label="店铺", tools=[Unnamed()])

    def compiled(presentation):
        return compile_application(Contexture(name="shop", roots=(Shop,), presentation=presentation))

    # Without an outcome nobody is promised a name, and nothing is required.
    assert compiled(Presentation()).labels() == {"shop": "店铺"}
    with pytest.raises(ModelValidationError, match=r"1 have none: 'shop/count'"):
        compiled(Presentation(outcome=ZH))
    # A translation table or a localized routing title names it as well as `label=` does.
    assert compiled(Presentation(outcome=ZH, labels={"shop/count": "数订单"})).labels() == \
        {"shop": "店铺", "shop/count": "数订单"}
    titled = Presentation(outcome=ZH, nodes={"shop/count": NodePresentation(title="订单数")})
    assert compiled(titled).labels()["shop/count"] == "订单数"
    # Every language that narrates is checked, and a table cannot name what is not there.
    catalog = PresentationCatalog(default_locale="zh-CN", locales={
        "zh-CN": Presentation(labels={"shop/count": "数订单"}),
        "en": Presentation(outcome=OutcomePresentation())})
    with pytest.raises(ModelValidationError, match="locale 'en'"):
        compiled(catalog)
    with pytest.raises(ModelValidationError, match="unknown node ref 'shop/total'"):
        compiled(Presentation(labels={"shop/total": "合计"}))
    named = _desk(PresentationCatalog(default_locale="zh-CN", locales={
        "zh-CN": Presentation(outcome=ZH), "en": Presentation(labels={"desk": "Service desk"})}))
    assert named.labels() == {"desk": "服务台", "desk/orders": "订单",
                              "desk/orders/refund": "退款", "desk/orders/look-up": "查订单"}
    assert named.labels("en-US")["desk"] == "Service desk"
    assert node_labels(named.index, named.presentation, "en")["desk/orders"] == "订单"


@pytest.mark.parametrize("label", ["", "  ", "two\nlines", 7])
def test_a_label_is_one_line(label):
    with pytest.raises(ModelValidationError, match="label"):
        Role(name="r", description="d", instructions="i", label=label)  # type: ignore[arg-type]
    with pytest.raises(ModelValidationError, match="label"):
        Presentation(labels={"r": label})  # type: ignore[dict-item]


@pytest.mark.asyncio
async def test_a_label_never_reaches_a_card_or_a_payload():
    plain = _desk(Presentation()).server().surface.api
    named = _desk(Presentation(outcome=ZH)).server().surface.api
    assert await plain.discover() == await named.discover()
    for ref in ("desk", "desk/orders", "desk/orders/refund", "desk/orders/look-up"):
        opened = await named.open(ref)
        assert opened == await plain.open(ref)
        assert "服务台" not in repr(opened) and "label" not in opened


def test_uid_fixture_is_the_one_the_references_use():
    assert ref("r").split(":")[3] == uid(101)


@pytest.mark.asyncio
async def test_listed_publications_carry_the_label_of_what_they_open(system):
    coordinator, authority, runtime = await setup(system)
    named = ManagedMCPServer(runtime, presentation=Presentation(title="Service"),
                             node_titles={"reserved": "值守命令"})
    try:
        async with session(ManagedMCPServer(runtime)) as bare, session(named) as client:
            before, after = (await bare.list_prompts()).prompts, (await client.list_prompts()).prompts
            assert [prompt.title for prompt in before] == [None]
            assert [prompt.title for prompt in after] == ["值守命令"]
            # Only the title differs, and the prompt is fetched by the same name.
            assert after[0].model_copy(update={"title": None}) == before[0]
            assert (await client.get_prompt(after[0].name)).messages == \
                (await bare.get_prompt(before[0].name)).messages
    finally:
        await coordinator.shutdown()
