# ADR 027 — A sentence for the person above each gateway result

**Status:** accepted

**Date:** 2026-12-11

**Extends:** [ADR 024](024-machine-identity-and-human-presentation.md) and
[ADR 025](025-localized-node-presentation.md).

## Context

ADR 024 gave the five gateway Tools human titles and said plainly that showing
them is the Host's choice. A survey of Hosts in December 2026 (source read for
Codex CLI, Gemini CLI and VS Code; changelogs and issue reports for the rest)
found how that choice has gone:

- The line that announces a call shows the machine name in Codex CLI and
  Gemini CLI, and did in Claude Code as of the last report. VS Code shows the
  title. A person still mostly reads `contexture_invoke_read_only`.
- Below that line every Host shows the beginning of the result and folds the
  rest. A gateway result is a JSON payload written for a model, so the visible
  part is `{` and a few keys.
- A title is one string per Tool. It cannot say *what* was read: the Tool list
  is static and the five Tools serve every node.

So the one place where a server can reliably put words in front of a person,
and the only place where those words can name the node, is the first lines of
the result.

Hosts disagree on what a result is, though:

| Result carries | Codex, Claude Code, VS Code | Gemini CLI, Cursor |
| --- | --- | --- |
| text blocks only | show and forward every block, in order | the same |
| text and `structuredContent` | show and forward **only** the structured JSON; text blocks are dropped | forward only the text |

Text is the single channel every surveyed Host both shows and forwards.
Content-block `annotations.audience` is honoured by VS Code alone (a
`["user"]` block is shown to the person and withheld from the model) and
ignored, harmlessly, elsewhere.

There is also a second kind of client. A program that calls the gateway reads
the payload itself, often as "the structured result, else the first text
block". It has no person to show a sentence to, and it must not break.

## Decision

`Presentation` accepts an optional `OutcomePresentation`: six one-line
sentences (five gateway calls and a refusal), a separator, and phrases for the
stable failure codes. Sentences interpolate only `{target}`, `{count}` and
`{reason}`; other fields are refused at declaration.

When an outcome is declared, a gateway `tools/call` result becomes:

```
content[0]   the sentence, a text block with annotations.audience = ["user"]
content[1:]  the payload text blocks, byte for byte what they were
```

and, **for that application, a gateway result is text and only text**: the
five Tools declare no `outputSchema` and the result carries no
`structuredContent`. The payload block is the same JSON a model received
before; it is now the only copy, so no Host has a reason to hide the sentence.

`{target}` is the label of the node that was opened or invoked: its root and
itself, joined by the separator (`Projects › List projects`). The path between
is left out; a person needs the module and the thing.

### A label is declared with the capability

Every node takes an optional `label`, beside its `name` and `description`:

```python
class ListProjects(Tool):
    def __init__(self) -> None:
        super().__init__(
            name="list-projects",
            label="List projects",                    # read by a person
            description="List Project declarations.", # read by a model
            read_only=True,
        )
```

It lives there because whoever writes a capability is the one who knows what it
is to the person it serves, and because a name kept in a table somewhere else
is the name that is forgotten when the capability is added, renamed or removed.

The two strings have different readers and so different rules. `description`
is routing text: it is part of every card and payload. `label` is never part of
a card, a payload or a lowered graph. It reaches people only through a Host
adapter, so naming a node costs a model nothing and changes no graph.

A language that calls a node something else says so in a table,
`Presentation(labels={ref: "..."})`, validated against the compiled refs like
every other presentation entry. One language's label for a node is that table's
entry, else its localized routing title (`NodePresentation.title`), else the
label the node declares.

### Declaring an outcome makes labels mandatory

An application that declares an `OutcomePresentation` has promised people a
sentence that names what was used. Compilation therefore refuses, for every
language that declares an outcome, a graph in which any node has no label, and
lists the refs. An application without an outcome is asked for nothing.

The constraint is general (the framework states it once, for every
application), opt-in by the act that needs it, and enforced at the earliest
moment: when the graph is compiled, with the author of the unnamed node reading
the error.

### The label table is derived

`compiled.labels(locale)` (`contexture.server.node_labels`) returns
`ref -> label` for one language. Nobody authors that table; it is read off the
declarations. The static wire uses it directly, since a static reference is its
own path.

The managed wire serves a graph that may have changed since it was compiled:
its label is the graph catalog's title for the served locale, else a label the
Host supplies by stable node ID (`ManagedMCPServer(node_titles=...)`, which a
Host fills from the derived table), else the node's name. The graph's own title
wins because it may be the owner's edit. Labels are handed to the wire rather
than lowered into the graph so that naming a shipped node never needs a graph
revision.

A refusal is narrated by its stable public code, mapped to a declared phrase,
and by nothing from the call: no argument, reference, message or diagnostic.
The static wire has no public codes and uses the general phrase.

A Host port says when nobody is watching:
`ManagedMCPServer(attended=callable(Context) -> bool)`. An unattended request,
and one the port could not classify, gets the result exactly as it was before
narration: no sentence, structured result included. This is how a deployment
keeps programs written against the earlier result working.

Writing the sentence can never change, delay or fail the call it describes. If
anything goes wrong while writing it, the result is returned without one.

Listed Prompts and Resources on the managed wire also carry the label of the
node they open as their MCP `title`, when a presentation is configured.

The managed wire had not been publishing ADR 024's titles at all; it does now
(`ManagedMCPServer(presentation=...)`).

## What this does not do

- It does not rename a gateway Tool, add a model-supplied display argument, or
  emit a vendor's invocation-status metadata. ADR 024's three refusals stand.
- It does not summarize a result. "12 items" would need the framework to
  understand a business payload; a sentence names the capability and stops.
- It does not change what an application without an outcome serves. Its Tool
  list, results and golden files are byte for byte what they were.
- It does not make a Host show anything. Gemini CLI replaces an error result's
  text with its own line; a Host may fold results entirely.

## Consequences

- An application that turns narration on gives up `structuredContent` on the
  gateway for attended requests. Clients must read the payload as the text
  block that parses, not as the first block or the structured field. Programs
  the deployment knows about are kept on the plain result through `attended`.
- Claude Code, Codex and VS Code used to forward the compact structured JSON of
  `discover`, `inspect` and `open` to the model; they now forward the SDK's
  indented text of the same payload, which costs somewhat more tokens. Gemini
  CLI and Cursor always received that text.
- An application that narrates writes one more string per capability. That is
  the point: the string is product copy, and the framework's part is to make
  forgetting it impossible, not to guess it.
- Which language labels are written in, and how other languages are derived,
  is the application's policy. Contexture knows locales, not languages.
- Nodes created in a managed graph at run time are outside the compile-time
  constraint; they are named by the graph's title or by their name.

## Alternatives considered

- **Put the sentence inside the structured payload as a first key.** It would
  survive Hosts that prefer `structuredContent`, but a person would read
  `{"summary": "…"` rather than a sentence, the model would be handed
  presentation state as data, and every binding's payload contract would grow
  a field. Rejected.
- **Keep `structuredContent` and add the sentence block anyway.** The three
  navigation calls would stay un-narrated in exactly the Hosts most people use.
  Rejected after the survey.
- **Turn the payload into prose or Markdown.** A model reads references and
  nested structure less reliably from prose, and it is a different payload for
  every binding to keep in step. Rejected.
- **Keep the labels in one table, apart from the declarations.** This is what
  the first implementation did. It worked and it drifted by construction: the
  table had to be remembered whenever a capability changed, the module that
  held it depended on every business module, and the check that kept it honest
  was an application test rather than a rule of the framework. Rejected in
  favour of declaring the label where the capability is declared.
- **Require a label on every node of every application.** A breaking change
  for applications that show nothing to people. Rejected; the requirement
  follows from declaring an outcome.
- **Lower labels into the managed graph as catalog titles.** Titles there are
  part of routing cards, so every payload would grow, and an existing store
  would need a graph revision to learn a name. Rejected.
- **Decide per request from the client's declared name.** Client identity is
  not uniformly available across protocol revisions, and which clients are
  programs is the deployment's knowledge. The port takes the request context
  and lets the Host decide.

## Evidence

`tests/test_narration.py` drives both wires through the official client: the
sentence per call and per failure code, the unchanged payload block, the
absence of `structuredContent` and `outputSchema`, the plain result for an
unattended request and for an application without an outcome, label precedence,
that a label cannot forge a second line, that a narrating application with an
unnamed node does not compile, and that a label appears in no card or payload.
