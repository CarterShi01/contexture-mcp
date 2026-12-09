"""A graph as a plain directory of Markdown and JSON files (no I/O, no business terms).

``contexture.directory/v2`` encodes selected nodes of a definition as a mapping
of relative POSIX paths to bytes, and overlays such a mapping back onto a
definition to produce a complete candidate. Writing the files to disk, zipping
them, and committing the candidate are the caller's job; committing must go
through an ordinary transaction (``ManagedGraphHost.import_directory`` uses the
existing reconcile path), so protection, admission and CAS all still apply.

Layout::

    .contexture/directory.json      schema, graph_id, revision, exported ids, placeholders,
                                    and one record per exported Skill folder
    <root name>/ROLE.md             front matter + instructions
    <role>/roles/<child>/ROLE.md    child Roles (``slot`` in front matter for process slots)
    <role>/skills/<name>/           one Agent Skill (agentskills.io): SKILL.md plus its
                                    scripts/, references/, assets/ and any other files
    <role>/tools/<name>.json        Tool cards (the node wire; bindings by reference only)

A Skill folder is a standard Agent Skill and nothing else. Its ``SKILL.md``
front matter holds only what the Agent Skills specification defines (``name``
equal to the folder name, ``description``, and whatever other keys its author
wrote); the folder can be copied into any Agent as is, and any Agent Skill
folder can be dropped in. What only this graph knows about a Skill (its node
id, ``uses``, ``mutable``, extensions, translations, a name or description the
specification cannot spell) is a record in the manifest keyed by the folder
path. A Skill folder without a record is a new Skill.

Front matter is the block between two ``---`` lines, read as the block subset
of YAML that Agent Skills use: scalars (plain, quoted, ``|`` and ``>``
blocks), nested mappings and sequences; a one-line JSON value is accepted
anywhere. ``ROLE.md`` is written with one ``key: <JSON>`` per line. Role and
Tool names are percent-escaped where a file system would reject them. A Role
or Tool file with an ``id`` updates that node; one without creates a node; an
exported id missing from the directory is deleted. Renaming a Role folder
renames the node unless the front matter states ``name``. Ancestors outside the
export are bare folders recorded as ``placeholders``; their content is never
written.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast
from uuid import uuid4

from .canonical import thaw_json, validate_id
from .errors import GraphError
from .index import GraphIndex
from .model import GraphDefinition, InstructionTemplate, NodeSpec, Slot, TextPart

DIRECTORY_SCHEMA = "contexture.directory/v2"
#: Node extension holding what an Agent Skill carries beyond name, description
#: and body: its other front matter keys and its bundled files.
SKILL_EXTENSION = "agentskills.io:skill"
MAX_SKILL_NAME = 64
MAX_SKILL_DESCRIPTION = 1024
MAX_SKILL_FILES = 64
MAX_SKILL_FILE_BYTES = 1024 * 1024  # all bundled files of one Skill together
MANIFEST = ".contexture/directory.json"
ROLE_FILE = "ROLE.md"
SKILL_FILE = "SKILL.md"
_ROLES, _SKILLS, _TOOLS = "roles", "skills", "tools"
_REF = re.compile(r"\{\{node:([^|{}\s]+)(?:\|([^{}]*))?\}\}")
_UNSAFE = set('%\\:*?"<>|')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
             *(f"lpt{i}" for i in range(1, 10))}
_PLAIN = re.compile(r"[^\W_][^\n\r\t\"'#:{}\[\],&*!|>%@`\\]*")
_YAML_WORDS = {"y", "n", "yes", "no", "on", "off", "true", "false", "null", "~"}
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
Files = Mapping[str, bytes]


def _fail(message: str, path: str | None = None, code: str = "schema_invalid") -> GraphError:
    return GraphError(code, _bounded(message if path is None else f"{message}: {path}"))


def _bounded(text: str) -> str:
    return text if len(text) <= 1024 else text[:1021] + "..."


# -- names ------------------------------------------------------------------


def escape_name(name: str) -> str:
    """A file-system-safe, reversible folder or file name for a node name."""
    chars = [f"%{ord(c):02X}" if c in _UNSAFE else c for c in name]
    if chars and chars[0] in (".", " "):
        chars[0] = f"%{ord(chars[0]):02X}"
    if chars and chars[-1] in (".", " "):
        chars[-1] = f"%{ord(chars[-1]):02X}"
    if name.split(".")[0].lower() in _RESERVED:
        chars[0] = f"%{ord(name[0]):02X}"
    return "".join(chars)


def unescape_name(text: str) -> str:
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), text)


# -- front matter ------------------------------------------------------------


def _dump_value(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(", ", ": "))


def render_front_matter(fields: Mapping[str, object], body: str) -> bytes:
    lines = ["---", *(f"{key}: {_dump_value(value)}" for key, value in fields.items()), "---"]
    # One newline always follows the body; the parser removes exactly one.
    return ("\n".join(lines) + "\n" + body + "\n").encode("utf-8")


def _yaml_scalar(text: str) -> str:
    """One YAML scalar for text: plain when unambiguous, else a JSON string."""
    plain = (_PLAIN.fullmatch(text) is not None and not text.endswith(" ")
             and text.casefold() not in _YAML_WORDS)
    if plain:
        try:
            json.loads(text)
        except ValueError:
            return text
    return json.dumps(text, ensure_ascii=False)


def _yaml_lines(key: str, value: object, indent: int = 0) -> list[str]:
    pad = " " * indent
    if isinstance(value, str):
        return [f"{pad}{key}: {_yaml_scalar(value)}"]
    if isinstance(value, Mapping) and value and all(isinstance(k, str) for k in value):
        lines = [f"{pad}{key}:"]
        for name, item in cast(Mapping[str, object], value).items():
            lines.extend(_yaml_lines(_yaml_scalar(name), item, indent + 2))
        return lines
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value):
        return [f"{pad}{key}:", *(f"{pad}  - {_yaml_scalar(cast(str, v))}" for v in value)]
    return [f"{pad}{key}: {_dump_value(value)}"]


def render_skill_file(fields: Mapping[str, object], body: str) -> bytes:
    """A standard ``SKILL.md``: block YAML front matter, then the Markdown body."""
    lines = ["---"]
    for key, value in fields.items():
        lines.extend(_yaml_lines(key, value))
    lines.append("---")
    return ("\n".join(lines) + "\n" + body + "\n").encode("utf-8")


class _Yaml:
    """The block subset of YAML found in Agent Skill front matter.

    Mappings by indentation, block sequences, plain / quoted / ``|`` / ``>``
    scalars, one-line JSON values and one-line ``[a, b]`` lists. Anchors, tags,
    multi-document streams and multi-line flow collections are not YAML this
    reads; they fail with the line number rather than being guessed at.
    """

    def __init__(self, lines: list[str], path: str) -> None:
        self.lines, self.path, self.at = lines, path, 0

    def fail(self, message: str, at: int | None = None) -> GraphError:
        number = (self.at if at is None else at) + 2  # line 1 is the opening ---
        return _fail(f"Front matter line {number} {message}", self.path)

    @staticmethod
    def _indent(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    def _skip(self) -> str | None:
        """Move to the next content line and return it (None at the end)."""
        while self.at < len(self.lines):
            line = self.lines[self.at]
            if line.strip() and not line.lstrip().startswith("#"):
                if line.lstrip(" ").startswith("\t"):
                    raise self.fail("must be indented with spaces")
                return line
            self.at += 1
        return None

    def mapping(self, indent: int) -> dict[str, object]:
        result: dict[str, object] = {}
        while (line := self._skip()) is not None:
            current = self._indent(line)
            if current < indent:
                break
            key, sep, rest = line[current:].partition(":")
            if current > indent or not sep or not key.strip() or key != key.strip():
                raise self.fail("must be 'key: value'")
            if key[0] in "\"'":
                try:
                    key = str(self._quoted(key))
                except ValueError:
                    raise self.fail("must be 'key: value'") from None
            if key in result:
                raise _fail(f"Duplicate front matter key {key!r}", self.path)
            self.at += 1
            result[key] = self.value(rest.strip(), current)
        return result

    def value(self, text: str, indent: int) -> object:
        if re.fullmatch(r"[|>][+-]?", text):
            return self.block(indent, text)
        if text:
            return self.scalar(text, indent)
        line = self._skip()
        if line is not None:
            deeper = self._indent(line)
            item = line.lstrip(" ")
            if item == "-" or item.startswith("- "):
                if deeper >= indent:
                    return self.sequence(deeper)
            elif deeper > indent:
                return self.mapping(deeper)
        return ""

    def sequence(self, indent: int) -> list[object]:
        result: list[object] = []
        while (line := self._skip()) is not None:
            item = line.lstrip(" ")
            if self._indent(line) != indent or not (item == "-" or item.startswith("- ")):
                break
            self.at += 1
            result.append(self.scalar(item[1:].strip(), indent))
        return result

    @staticmethod
    def _quoted(text: str) -> object:
        if text.startswith("'"):
            if len(text) < 2 or not text.endswith("'"):
                raise ValueError(text)
            return text[1:-1].replace("''", "'")
        return json.loads(text)

    def scalar(self, text: str, indent: int) -> object:
        try:
            return json.loads(text)
        except ValueError:
            pass
        if text.startswith("'"):
            try:
                return self._quoted(text)
            except ValueError:
                raise self.fail("has an unterminated quoted value", self.at - 1) from None
        if text.startswith("[") and text.endswith("]"):
            inner = text[1:-1].strip()
            return [self.scalar(part.strip(), indent) for part in inner.split(",")] if inner else []
        if text.startswith(("[", "{", "&", "*", "!", "%", "@", "`", '"')):
            raise self.fail("uses YAML this reader does not support", self.at - 1)
        pieces = [re.split(r"\s+#", text, maxsplit=1)[0]]
        # A plain scalar continues on more-indented lines; a blank line is a newline.
        while self.at < len(self.lines):
            ahead, blanks = self.at, 0
            while ahead < len(self.lines) and not self.lines[ahead].strip():
                ahead, blanks = ahead + 1, blanks + 1
            if ahead >= len(self.lines) or self._indent(self.lines[ahead]) <= indent:
                break
            pieces.append(("\n" * blanks or " ") + self.lines[ahead].strip())
            self.at = ahead + 1
        return "".join(pieces)

    def block(self, indent: int, style: str) -> str:
        rows: list[str] = []
        while self.at < len(self.lines):
            line = self.lines[self.at]
            if line.strip() and self._indent(line) <= indent:
                break
            rows.append(line)
            self.at += 1
        margin = min((self._indent(row) for row in rows if row.strip()), default=0)
        rows = [row[margin:] if row.strip() else "" for row in rows]
        if style[0] == "|":
            text = "\n".join(rows)
        else:
            # Folding joins neighbouring text lines with a space; each blank
            # line is one line break, and more-indented lines keep theirs.
            text, previous, blanks = "", None, 0
            for row in rows:
                if not row:
                    blanks += 1
                    continue
                if previous is None:
                    text += "\n" * blanks + row
                elif blanks:
                    text += "\n" * blanks + row
                elif row.startswith(" ") or previous.startswith(" "):
                    text += "\n" + row
                else:
                    text += " " + row
                previous, blanks = row, 0
            text += "\n" * blanks
        if style.endswith("+"):
            return text + "\n"
        text = text.rstrip("\n")
        return text if style.endswith("-") or not text else text + "\n"


def parse_front_matter(raw: bytes, path: str) -> tuple[dict[str, object], str]:
    """Front matter fields and the body (CRLF normalized, one final newline removed)."""
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise _fail("File is not UTF-8 text", path) from None
    text = text.removeprefix("﻿")
    fields: dict[str, object] = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---", 3)
        while end != -1 and text[end + 4:end + 5] not in ("", "\n"):
            end = text.find("\n---", end + 4)
        if end == -1:
            raise _fail("Unterminated front matter", path)
        reader = _Yaml(text[4:end].split("\n") if end > 3 else [], path)
        fields = reader.mapping(0)
        if reader._skip() is not None:
            raise reader.fail("must be 'key: value'")
        body = text[end + 5:]
    return fields, body.removesuffix("\n")


def _string(fields: Mapping[str, object], key: str, path: str) -> str | None:
    """A string field; plain YAML-like scalars that JSON read as numbers stay text."""
    if key not in fields:
        return None
    value = fields[key]
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)) or value is None:
        return _dump_value(value)
    raise _fail(f"Front matter {key!r} must be text", path)


# -- instruction bodies -------------------------------------------------------


def _body_of(spec: NodeSpec) -> tuple[str, dict[str, object]]:
    """The Markdown body, or ("", fields) when only JSON keeps it lossless."""
    if spec.instructions is not None:
        text = spec.instructions
        if "\r" in text or _REF.search(text) or text.startswith("\ufeff"):
            return "", {"instructions": text}
        return text, {}
    template = spec.instruction_template
    assert template is not None
    body = _template_text(template)
    # Keep the readable form only when it parses back to the identical template.
    reparsed = (None if "\r" in body or body.startswith("\ufeff")
                else _template_of(body, force=True))
    if reparsed is None or reparsed.as_json() != template.as_json():
        return "", {"instruction_template": template.as_json()}
    return body, {"template": True}


def _template_of(body: str, *, force: bool = False) -> InstructionTemplate | None:
    """Parse ``{{node:...}}`` references; None for plain text unless ``force``."""
    parts: list[dict[str, object]] = []
    position = 0
    for match in _REF.finditer(body):
        if match.start() > position:
            parts.append({"kind": "Text", "text": body[position:match.start()]})
        ref: dict[str, object] = {"kind": "NodeRef", "target_id": match.group(1)}
        if match.group(2) is not None:
            ref["label"] = match.group(2)
        parts.append(ref)
        position = match.end()
    if not parts and not force:
        return None
    if position < len(body):
        parts.append({"kind": "Text", "text": body[position:]})
    return InstructionTemplate.from_json({"parts": parts})


# -- Agent Skills ---------------------------------------------------------------


def skill_slug(name: str) -> str:
    """A name the Agent Skills specification accepts (also the folder name)."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:MAX_SKILL_NAME].strip("-")
    return slug or "skill"


def _written_description(description: str, fallback: str) -> str:
    """The description as SKILL.md can state it: one to 1024 characters."""
    return description.strip()[:MAX_SKILL_DESCRIPTION].rstrip() or fallback


def _readable(text: str) -> str:
    """Instructions as a Markdown body keeps them (the parser normalizes these)."""
    return text.removeprefix("\ufeff").replace("\r\n", "\n")


def _template_text(template: InstructionTemplate) -> str:
    pieces: list[str] = []
    for part in template.parts:
        if isinstance(part, TextPart):
            pieces.append(part.text)
        elif part.label is None:
            pieces.append(f"{{{{node:{part.target_id}}}}}")
        else:
            pieces.append(f"{{{{node:{part.target_id}|{part.label}}}}}")
    return "".join(pieces)


def _skill_extension(spec: NodeSpec, path: str) -> tuple[dict[str, object], dict[str, bytes]]:
    """A Skill's extra front matter and bundled files, from its node extension."""
    invalid = _fail(f"Node extension {SKILL_EXTENSION} is not a Skill record", path)
    raw = cast(dict[str, object], thaw_json(spec.extensions)).get(SKILL_EXTENSION, {})
    if not isinstance(raw, dict):
        raise invalid
    record = cast(dict[str, object], raw)
    front, stored = record.get("frontmatter", {}), record.get("files", {})
    if not isinstance(front, dict) or not isinstance(stored, dict):
        raise invalid
    files: dict[str, bytes] = {}
    for name, item in cast(dict[str, object], stored).items():
        entry = cast(dict[str, object], item) if isinstance(item, dict) else {}
        text, encoded = entry.get("text"), entry.get("base64")
        if len(entry) != 1 or not isinstance(text if "text" in entry else encoded, str):
            raise invalid
        files[name] = (cast(str, text).encode("utf-8") if "text" in entry
                       else base64.b64decode(cast(str, encoded)))
    return cast(dict[str, object], front), files


def quote_path(path: str) -> str:
    """A bundled file's path as it appears after ``#`` in a reference."""
    return re.sub(r"[^A-Za-z0-9._~/-]",
                  lambda m: "".join(f"%{byte:02X}" for byte in m.group().encode("utf-8")), path)


def unquote_path(text: str) -> str:
    raw = re.sub(rb"%([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), text.encode("utf-8"))
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _fail("File path is not UTF-8 text") from None


def skill_files(spec: NodeSpec) -> dict[str, bytes]:
    """The files bundled with a Skill node, by path inside its folder."""
    return _skill_extension(spec, spec.node_id)[1] if SKILL_EXTENSION in spec.extensions else {}


def _stored_files(files: Mapping[str, bytes], path: str) -> dict[str, object]:
    """Bundled files as inert node JSON: text where it is text, base64 otherwise."""
    if len(files) > MAX_SKILL_FILES:
        raise _fail(f"A Skill bundles at most {MAX_SKILL_FILES} files", path, "limit_exceeded")
    if sum(len(data) for data in files.values()) > MAX_SKILL_FILE_BYTES:
        raise _fail(f"A Skill's bundled files exceed {MAX_SKILL_FILE_BYTES} bytes", path,
                    "limit_exceeded")
    stored: dict[str, object] = {}
    for name, data in sorted(files.items()):
        try:
            text = data.decode("utf-8")
            # The graph stores Unicode scalars; anything else stays bytes.
            stored[name] = ({"text": text} if "\x00" not in text
                            else {"base64": base64.b64encode(data).decode("ascii")})
        except UnicodeDecodeError:
            stored[name] = {"base64": base64.b64encode(data).decode("ascii")}
    return stored


# -- selection ----------------------------------------------------------------


def _presentations_of(definition: GraphDefinition, node_id: str) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for catalog in definition.presentations.catalogs:
        for entry in catalog.entries:
            if entry.node_id == node_id:
                value = entry.as_json()
                value.pop("node_id")
                result[catalog.locale] = value
    return result


def select_nodes(definition: GraphDefinition, *, mutable_only: bool = False,
                 changed_since: GraphDefinition | None = None) -> tuple[str, ...]:
    """Node ids in containment preorder, filtered by two business-neutral rules.

    ``mutable_only`` keeps effectively mutable nodes. ``changed_since`` keeps
    nodes that are new or whose own definition or presentations differ from
    that earlier definition (e.g. the product's seed: what an author added on
    top). A parent that only gained or lost members is not selected: members
    carry their own presence, and their parent's content stays unexported.
    """
    index = GraphIndex.build(definition, verify_contracts=False)
    result: list[str] = []
    for node_id in index.preorder:
        if mutable_only and not index.locations[node_id].effective_mutable:
            continue
        if changed_since is not None:
            before = changed_since.nodes.get(node_id)
            if (before is not None and _own(before) == _own(definition.nodes[node_id])
                    and _presentations_of(changed_since, node_id)
                    == _presentations_of(definition, node_id)):
                continue
        result.append(node_id)
    return tuple(result)


def _own(spec: NodeSpec) -> dict[str, object]:
    """A node's wire without its member list."""
    wire = spec.as_json()
    wire.pop("members", None)
    return wire


# -- encode -------------------------------------------------------------------


def _segment(index: GraphIndex, definition: GraphDefinition, node_id: str,
             names: Mapping[str, str]) -> str:
    slot = index.locations[node_id].slot
    name = names[node_id]
    if slot is None:
        return f"{name}.json" if definition.nodes[node_id].kind == "tool" else name
    if slot == "skills":
        return f"{_SKILLS}/{name}"
    if slot == "tools":
        return f"{_TOOLS}/{name}.json"
    return f"{_ROLES}/{name}"


def _sibling_names(definition: GraphDefinition, index: GraphIndex) -> dict[str, str]:
    """Escaped names, unique per parent folder even on case-insensitive systems."""
    groups: dict[tuple[str | None, str], list[str]] = {}
    for node_id in index.preorder:
        loc = index.locations[node_id]
        group = {"skills": _SKILLS, "tools": _TOOLS, None: ""}.get(loc.slot, _ROLES)
        groups.setdefault((loc.parent_id, group), []).append(node_id)
    names: dict[str, str] = {}
    for members in groups.values():
        seen: set[str] = set()
        for node_id in members:
            spec = definition.nodes[node_id]
            is_skill = spec.kind == "skill"
            base = skill_slug(spec.name) if is_skill else escape_name(spec.name)
            candidate, n = base, 1
            while candidate.casefold() in seen:
                n += 1
                # A Skill folder name must itself be a valid Skill name.
                candidate = (f"{base[:MAX_SKILL_NAME - len(str(n)) - 1].rstrip('-')}-{n}"
                             if is_skill else f"{base}~{n}")
            seen.add(candidate.casefold())
            names[node_id] = candidate
    return names


def encode_directory(definition: GraphDefinition, *, node_ids: Sequence[str] | None = None,
                     revision: str | None = None) -> dict[str, bytes]:
    """Relative path -> bytes for the selected nodes (whole graph by default)."""
    index = GraphIndex.build(definition, verify_contracts=False)
    selected = list(index.preorder) if node_ids is None else [validate_id(n) for n in node_ids]
    chosen = set(selected)
    if len(chosen) != len(selected):
        raise _fail("Duplicate selected node")
    for node_id in selected:
        index.get(node_id)
    names = _sibling_names(definition, index)

    def folder(node_id: str) -> str:
        chain: list[str] = []
        current: str | None = node_id
        while current is not None:
            chain.append(_segment(index, definition, current, names))
            current = index.locations[current].parent_id
        return "/".join(reversed(chain))

    files: dict[str, bytes] = {}
    placeholders: dict[str, str] = {}
    skills: dict[str, dict[str, object]] = {}
    for node_id in selected:
        spec = definition.nodes[node_id]
        loc = index.locations[node_id]
        parent = loc.parent_id
        while parent is not None and parent not in chosen:
            placeholders[folder(parent)] = parent
            parent = index.locations[parent].parent_id
        path = folder(node_id)
        presentations = _presentations_of(definition, node_id)
        if spec.kind == "tool":
            wire = spec.as_json()
            if presentations:
                wire["presentations"] = presentations
            files[path] = (json.dumps(wire, ensure_ascii=False, sort_keys=True, indent=2)
                           + "\n").encode("utf-8")
            continue
        if spec.kind == "skill":
            skills[path] = _encode_skill(spec, path, names[node_id], presentations, files)
            if loc.slot is None:
                skills[path]["plane"] = loc.plane
            continue
        fields: dict[str, object] = {"id": node_id}
        if unescape_name(names[node_id]) != spec.name:
            fields["name"] = spec.name
        fields["description"] = spec.description
        if loc.slot in ("pre_process", "post_process"):
            fields["slot"] = loc.slot
        if spec.role_variant not in (None, "ordinary"):
            fields["variant"] = spec.role_variant
        if loc.slot is None:
            fields["plane"] = loc.plane
        if spec.mutable != "inherit":
            fields["mutable"] = spec.mutable
        if spec.uses:
            fields["uses"] = list(spec.uses)
        if spec.members is not None:
            for slot, group in (("children", _ROLES), ("skills", _SKILLS), ("tools", _TOOLS)):
                members = cast(tuple[str, ...], getattr(spec.members, slot))
                if len(members) > 1:
                    fields[f"order_{group}"] = [unescape_name(names[m]) for m in members]
        if spec.extensions:
            fields["extensions"] = thaw_json(spec.extensions)
        if presentations:
            fields["presentations"] = presentations
        body, extra = _body_of(spec)
        fields.update(extra)
        files[f"{path}/{ROLE_FILE}"] = render_front_matter(fields, body)
    manifest = {"schema": DIRECTORY_SCHEMA, "graph_id": definition.graph_id, "revision": revision,
                "definition_digest": definition.digest(), "nodes": selected,
                "placeholders": dict(sorted(placeholders.items())),
                "skills": dict(sorted(skills.items()))}
    files[MANIFEST] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return dict(sorted(files.items()))


def _encode_skill(spec: NodeSpec, path: str, folder: str,
                  presentations: Mapping[str, object], files: dict[str, bytes]) -> dict[str, object]:
    """Write one standard Agent Skill folder; return what only the graph knows."""
    record: dict[str, object] = {"id": spec.node_id}
    if spec.name != folder:
        record["name"] = spec.name
    description = _written_description(spec.description, folder)
    if description != spec.description:
        record["description"] = spec.description
    extra, bundled = _skill_extension(spec, path)
    front: dict[str, object] = {"name": folder, "description": description}
    front.update((k, v) for k, v in extra.items() if k not in front)
    if spec.mutable != "inherit":
        record["mutable"] = spec.mutable
    if spec.uses:
        record["uses"] = list(spec.uses)
    extensions = {k: v for k, v in cast(dict[str, object], thaw_json(spec.extensions)).items()
                  if k != SKILL_EXTENSION}
    if extensions:
        record["extensions"] = extensions
    if presentations:
        record["presentations"] = dict(presentations)
    if spec.instructions is not None:
        body = _readable(spec.instructions)
        if body != spec.instructions or "\r" in body:
            record["instructions"] = spec.instructions
    else:
        template = spec.instruction_template
        assert template is not None
        body = _template_text(template)
        reparsed = None if "\r" in body or body.startswith("\ufeff") else _template_of(body, force=True)
        if reparsed is not None and reparsed.as_json() == template.as_json():
            record["template"] = True
        else:
            record["instruction_template"] = template.as_json()
            body = _readable(body)
    files[f"{path}/{SKILL_FILE}"] = render_skill_file(front, body)
    for name, data in bundled.items():
        files[f"{path}/{name}"] = data
    return record


# -- decode and overlay ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Entry:
    path: str          # folder (role/skill) or file (tool) path
    parent: str        # parent folder path ("" for a root)
    group: str         # "" root, roles, skills, tools
    folder_name: str
    kind: str
    fields: Mapping[str, object]
    body: str
    tool: Mapping[str, object] | None
    #: What the graph knows beside the file: Role front matter, a Skill's
    #: manifest record (empty for a Skill folder the manifest never saw).
    record: Mapping[str, object]
    bundled: Mapping[str, bytes]


@dataclass(frozen=True, slots=True)
class DirectoryOverlay:
    """A complete candidate plus what the directory changed, by node id."""

    candidate: GraphDefinition
    created: tuple[str, ...]
    updated: tuple[str, ...]
    deleted: tuple[str, ...]
    ignored: tuple[str, ...]

    @property
    def changed(self) -> bool:
        return bool(self.created or self.updated or self.deleted)

    def as_json(self) -> dict[str, object]:
        return {"created": list(self.created), "updated": list(self.updated),
                "deleted": list(self.deleted), "ignored": list(self.ignored)}


def read_manifest(files: Files) -> dict[str, object]:
    raw = files.get(MANIFEST)
    if raw is None:
        raise _fail("Directory manifest missing", MANIFEST)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _fail("Directory manifest is not JSON", MANIFEST) from None
    if not isinstance(value, dict) or value.get("schema") != DIRECTORY_SCHEMA:
        raise _fail("Unsupported directory schema", MANIFEST)
    nodes, placeholders = value.get("nodes"), value.get("placeholders", {})
    skills = value.setdefault("skills", {})
    if (not isinstance(nodes, list) or not isinstance(placeholders, dict)
            or not isinstance(skills, dict)
            or any(not isinstance(record, dict) for record in skills.values())):
        raise _fail("Directory manifest needs nodes, placeholders and skills", MANIFEST)
    return value


def _is_skill_file(parts: Sequence[str]) -> bool:
    return parts[-1] == SKILL_FILE and (len(parts) == 2 or (len(parts) >= 4 and parts[-3] == _SKILLS))


def _records(files: Files, manifest: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    """Skill records by current folder; a moved folder keeps its record.

    A record whose folder is gone follows the one unrecorded Skill folder of
    the same name (the folder was moved to another Role). A renamed folder is a
    new Skill: the folder name is the Skill's name.
    """
    records = dict(cast(dict[str, Mapping[str, object]], manifest["skills"]))
    present = {path.rsplit("/", 1)[0] for path in files
               if path != MANIFEST and _is_skill_file(path.split("/"))}
    gone: dict[str, list[str]] = {}
    for folder in records:
        if folder not in present:
            gone.setdefault(folder.rsplit("/", 1)[-1], []).append(folder)
    fresh: dict[str, list[str]] = {}
    for folder in present:
        if folder not in records:
            fresh.setdefault(folder.rsplit("/", 1)[-1], []).append(folder)
    for name, old in gone.items():
        new = fresh.get(name, [])
        if len(old) == 1 and len(new) == 1:
            records[new[0]] = records.pop(old[0])
    return records


def _entries(files: Files, records: Mapping[str, Mapping[str, object]] | None = None,
             ) -> tuple[list[_Entry], list[str]]:
    entries: list[_Entry] = []
    ignored: list[str] = []
    records = records or {}
    for path in files:
        if path != MANIFEST and (path.startswith("/")
                                 or any(p in ("", ".", "..") for p in path.split("/"))):
            raise _fail("Unsafe path", path)
    # Everything in a Skill folder belongs to that Skill, whatever it is called.
    skill_folders = sorted((path.rsplit("/", 1)[0] for path in files
                            if path != MANIFEST and _is_skill_file(path.split("/"))),
                           key=len, reverse=True)
    bundled: dict[str, dict[str, bytes]] = {folder: {} for folder in skill_folders}
    for path in sorted(files):
        if path == MANIFEST:
            continue
        parts = path.split("/")
        leaf = parts[-1]
        root = len(parts) == 2
        owner = next((folder for folder in skill_folders if path.startswith(folder + "/")), None)
        if owner is not None and path != f"{owner}/{SKILL_FILE}":
            bundled[owner][path[len(owner) + 1:]] = files[path]
            continue
        if leaf == ROLE_FILE and (root or (len(parts) >= 4 and parts[-3] == _ROLES)):
            folder, group, kind = "/".join(parts[:-1]), "" if root else _ROLES, "role"
        elif leaf == SKILL_FILE and (root or (len(parts) >= 4 and parts[-3] == _SKILLS)):
            folder, group, kind = "/".join(parts[:-1]), "" if root else _SKILLS, "skill"
        elif leaf.endswith(".json") and (len(parts) == 1 or (len(parts) >= 3 and parts[-2] == _TOOLS)):
            folder, group, kind = path, "" if len(parts) == 1 else _TOOLS, "tool"
        else:
            ignored.append(path)
            continue
        segments = folder.split("/")
        parent = "/".join(segments[:-2]) if group else ""
        name = segments[-1].removesuffix(".json") if kind == "tool" else segments[-1]
        if kind == "tool":
            try:
                tool = json.loads(files[path].decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise _fail("Tool card is not JSON", path) from None
            if not isinstance(tool, dict):
                raise _fail("Tool card must be a JSON object", path)
            entries.append(_Entry(folder, parent, group, name, kind, {}, "", tool, tool, {}))
        else:
            fields, body = parse_front_matter(files[path], path)
            record = records.get(folder, {}) if kind == "skill" else fields
            entries.append(_Entry(folder, parent, group, name, kind, fields, body, None,
                                  record, bundled.get(folder, {})))
    return entries, ignored


def _node_wire(entry: _Entry, node_id: str, existing: NodeSpec | None) -> dict[str, object]:
    path = entry.path
    if entry.tool is not None:
        wire = {k: v for k, v in entry.tool.items() if k != "presentations"}
        wire["node_id"] = node_id
        wire.setdefault("name", unescape_name(entry.folder_name))
        return wire
    if entry.kind == "skill":
        return _skill_wire(entry, node_id, existing)
    fields = entry.fields
    known = {"id", "name", "description", "slot", "variant", "plane", "mutable", "uses",
             "order_roles", "order_skills", "order_tools", "extensions", "presentations",
             "instructions", "instruction_template", "template"}
    unknown = sorted(set(fields) - known)
    if unknown:
        raise _fail(f"Unknown front matter keys {unknown}", path)
    wire: dict[str, object] = dict(existing.as_json()) if existing is not None else {}
    wire.update({"node_id": node_id, "kind": entry.kind})
    wire["name"] = _string(fields, "name", path) or unescape_name(entry.folder_name)
    description = _string(fields, "description", path)
    if description is not None:
        wire["description"] = description
    elif existing is None:
        raise _fail("A new node needs a description", path)
    for key in ("instructions", "instruction_template"):
        wire.pop(key, None)
    stored = [key for key in ("instructions", "instruction_template") if key in fields]
    if len(stored) > 1 or (stored and entry.body.strip()):
        # Never ignore an edit silently: one representation per file.
        raise _fail(f"Instructions are in both the body and front matter {stored}; keep one", path)
    if "instructions" in fields:
        wire["instructions"] = _string(fields, "instructions", path) or ""
    elif "instruction_template" in fields:
        wire["instruction_template"] = fields["instruction_template"]
    else:
        template = _template_of(entry.body, force=fields.get("template") is True)
        if template is None:
            wire["instructions"] = entry.body
        else:
            wire["instruction_template"] = template.as_json()
    wire["mutable"] = fields.get("mutable", existing.mutable if existing is not None else "inherit")
    wire["uses"] = fields.get("uses", [])
    wire["extensions"] = fields.get("extensions", {})
    if entry.kind == "role":
        wire["role_variant"] = fields.get("variant", "ordinary")
        wire.setdefault("members", {"children": [], "skills": [], "tools": []})
    return wire


def _skill_wire(entry: _Entry, node_id: str, existing: NodeSpec | None) -> dict[str, object]:
    """A Skill node from a standard Agent Skill folder and its manifest record."""
    path, fields, record = entry.path, entry.fields, entry.record
    wire: dict[str, object] = dict(existing.as_json()) if existing is not None else {}
    wire.update({"node_id": node_id, "kind": "skill"})
    folder = unescape_name(entry.folder_name)
    stated = (_string(fields, "name", path) or "").strip()
    # The record's name stands while the file still says what the export wrote.
    kept = record.get("name") if stated in ("", folder) else None
    wire["name"] = kept if isinstance(kept, str) and kept else stated or folder
    description = _string(fields, "description", path)
    full = record.get("description")
    if description is None or not description.strip():
        if existing is None:
            raise _fail("A Skill needs a description in its SKILL.md front matter", path)
    elif isinstance(full, str) and description.strip() == _written_description(full, folder):
        wire["description"] = full
    else:
        wire["description"] = description.strip()
    for key in ("instructions", "instruction_template"):
        wire.pop(key, None)
    # A lossless form in the record stands only while the body is untouched.
    exact, template = record.get("instructions"), record.get("instruction_template")
    if isinstance(exact, str) and _readable(exact) == entry.body:
        wire["instructions"] = exact
    elif isinstance(template, dict) and _readable(_template_text(
            InstructionTemplate.from_json(template))) == entry.body:
        wire["instruction_template"] = template
    else:
        # Only a Skill this graph exported as a template has node references;
        # in anyone else's Skill ``{{node:...}}`` is ordinary text.
        parsed = (_template_of(entry.body, force=True)
                  if record.get("template") is True or template is not None else None)
        if parsed is None:
            wire["instructions"] = entry.body
        else:
            wire["instruction_template"] = parsed.as_json()
    wire["mutable"] = record.get("mutable", existing.mutable if existing is not None else "inherit")
    wire["uses"] = record.get("uses", [])
    extensions = record.get("extensions", {})
    if not isinstance(extensions, dict) or SKILL_EXTENSION in extensions:
        raise _fail("Skill record extensions must be an object without the Skill's own files", path)
    skill: dict[str, object] = {}
    extra = {k: v for k, v in fields.items() if k not in ("name", "description")}
    if extra:
        skill["frontmatter"] = extra
    if entry.bundled:
        skill["files"] = _stored_files(entry.bundled, path)
    wire["extensions"] = {**extensions, SKILL_EXTENSION: skill} if skill else dict(extensions)
    return wire


def _ordered(current: Sequence[str], wanted: Sequence[str], keep: set[str]) -> list[str]:
    """Members outside the directory keep their positions; directory members fill
    the positions they already held, in the requested order; extra ones (new or
    moved in) follow at the end."""
    queue = list(wanted)
    targets = set(wanted)
    result: list[str] = []
    for member in current:
        if member in keep:
            result.append(member)
        elif member in targets and queue:
            result.append(queue.pop(0))
    return result + queue


def overlay_directory(definition: GraphDefinition, files: Files, *,
                      id_factory: Callable[[], str] | None = None) -> DirectoryOverlay:
    """The complete candidate after applying an edited directory to ``definition``."""
    manifest = read_manifest(files)
    if manifest.get("graph_id") != definition.graph_id:
        raise _fail("Directory belongs to another graph", MANIFEST)
    exported = {validate_id(n) for n in cast(list[object], manifest["nodes"])}
    placeholders = {str(k): str(v) for k, v in cast(dict[str, object], manifest["placeholders"]).items()}
    make_id = id_factory or (lambda: f"n-{uuid4().hex}")
    index = GraphIndex.build(definition, verify_contracts=False)
    entries, ignored = _entries(files, _records(files, manifest))

    ids: dict[str, str] = {}
    seen: set[str] = set()
    for entry in entries:
        given = entry.tool.get("node_id") if entry.tool is not None else entry.record.get("id")
        node_id = make_id() if given is None else given
        if not isinstance(node_id, str):
            raise _fail("Node id must be text", entry.path)
        try:
            validate_id(node_id)
        except GraphError:
            raise _fail("Invalid node id", entry.path) from None
        if node_id in seen:
            raise _fail("Node id appears twice", entry.path)
        seen.add(node_id)
        existing = definition.nodes.get(node_id)
        if existing is not None and existing.kind != entry.kind:
            raise _fail("A file cannot change a node's kind", entry.path)
        ids[entry.path] = node_id
    folders = {entry.path: ids[entry.path] for entry in entries if entry.kind == "role"}
    for path, node_id in placeholders.items():
        if node_id not in definition.nodes:
            raise _fail("Placeholder refers to an unknown node", path)
        folders.setdefault(path, node_id)
    inside = set(ids.values())

    # Placement requested by the directory: parent id, slot, plane for roots.
    placement: dict[str, tuple[str | None, Slot]] = {}
    for entry in entries:
        node_id = ids[entry.path]
        if not entry.parent:
            placement[node_id] = (None, "children")
            continue
        parent_id = folders.get(entry.parent)
        if parent_id is None:
            raise _fail("Folder has no ROLE.md and is not a placeholder", entry.parent)
        slot = cast(Slot, {_SKILLS: "skills", _TOOLS: "tools"}.get(entry.group)
                    or entry.fields.get("slot", "children"))
        if slot not in ("children", "pre_process", "post_process", "skills", "tools"):
            raise _fail("Unknown slot", entry.path)
        placement[node_id] = (parent_id, slot)

    deleted: set[str] = set()
    for node_id in exported - inside:
        if node_id in definition.nodes:
            for member in index.preorder[index.locations[node_id].preorder:
                                         index.locations[node_id].subtree_end]:
                if member not in inside:
                    deleted.add(member)

    changed: dict[str, Mapping[str, object] | None] = {n: None for n in deleted}
    wires: dict[str, dict[str, object]] = {}
    for entry in entries:
        node_id = ids[entry.path]
        wires[node_id] = _node_wire(entry, node_id, definition.nodes.get(node_id))

    # Rebuild member lists of every Role that gains, loses or reorders members.
    order_of: dict[str, dict[str, list[str]]] = {}
    for entry in entries:
        if entry.kind == "role":
            order_of[ids[entry.path]] = {
                group: [str(n) for n in cast(list[object], entry.fields.get(f"order_{group}", []))]
                for group in (_ROLES, _SKILLS, _TOOLS)}
    # ``order_skills`` lists folder names: a Skill's folder is its portable name.
    names = {ids[e.path]: (unescape_name(e.folder_name) if e.kind == "skill"
                           else str(wires[ids[e.path]]["name"])) for e in entries}
    by_parent: dict[str, dict[Slot, list[str]]] = {}
    for node_id, (parent_id, slot) in placement.items():
        if parent_id is not None:
            by_parent.setdefault(parent_id, {}).setdefault(slot, []).append(node_id)
    moved_out = {n for n in inside if n in index.locations
                 and index.locations[n].parent_id != placement[n][0]}
    touched = set(by_parent) | {index.locations[n].parent_id for n in deleted | moved_out
                                if n in index.locations} - {None}
    for parent_id in sorted(cast(set[str], touched)):
        if parent_id in deleted:
            continue
        wire = wires.get(parent_id) or dict(definition.nodes[parent_id].as_json())
        current = cast(dict[str, object], wire.get("members") or {})
        requested = by_parent.get(parent_id, {})
        order = order_of.get(parent_id, {})
        members: dict[str, object] = {}
        for slot, group in (("children", _ROLES), ("skills", _SKILLS), ("tools", _TOOLS)):
            held = [str(m) for m in cast(list[object], current.get(slot, []))]
            keep = {m for m in held if m not in inside and m not in deleted}
            rank = {name: i for i, name in enumerate(order.get(group, []))}
            position = {m: i for i, m in enumerate(held)}
            wanted = sorted(requested.get(cast(Slot, slot), []),
                            key=lambda n: (rank.get(names[n], len(rank)), position.get(n, len(held))))
            members[slot] = _ordered(held, wanted, keep)
        for slot in ("pre_process", "post_process"):
            single = current.get(slot)
            wanted = requested.get(cast(Slot, slot), [])
            if len(wanted) > 1:
                raise _fail(f"Only one {slot} member allowed", parent_id)
            if wanted:
                members[slot] = wanted[0]
            elif single is not None and single not in inside and single not in deleted:
                members[slot] = single
        wire["members"] = members
        wires[parent_id] = wire

    header = definition.header()
    roots = [r for r in cast(list[dict[str, object]], header["roots"])
             if r["node_id"] not in deleted and placement.get(str(r["node_id"]), (None,))[0] is None]
    rooted = {str(r["node_id"]) for r in roots}
    for entry in entries:
        node_id = ids[entry.path]
        if placement[node_id][0] is None and node_id not in rooted:
            plane = entry.record.get("plane", "model")
            roots.append({"node_id": node_id, "plane": plane})
    header["roots"] = roots

    presentations = cast(dict[str, object], header["presentations"])
    catalogs = cast(list[dict[str, object]], presentations["catalogs"])
    wanted_presentations: dict[str, Mapping[str, object]] = {}
    for entry in entries:
        value = entry.record.get("presentations", {})
        if not isinstance(value, Mapping):
            raise _fail("presentations must map locale to entry", entry.path)
        wanted_presentations[ids[entry.path]] = cast(Mapping[str, object], value)
    governed = inside | deleted
    for catalog in catalogs:
        entries_json = [e for e in cast(list[dict[str, object]], catalog["entries"])
                        if e["node_id"] not in governed]
        for node_id in sorted(inside):
            item = wanted_presentations.get(node_id, {}).get(str(catalog["locale"]))
            if item is not None:
                entries_json.append({**cast(Mapping[str, object], item), "node_id": node_id})
        catalog["entries"] = entries_json
    known_locales = {str(c["locale"]).lower() for c in catalogs}
    for node_id in sorted(inside):
        for locale, item in wanted_presentations.get(node_id, {}).items():
            if locale.lower() not in known_locales:
                catalogs.append({"locale": locale, "entries": [
                    {**cast(Mapping[str, object], item), "node_id": node_id}]})
                known_locales.add(locale.lower())

    changed.update(wires)
    try:
        candidate = GraphDefinition.assemble(header, {k: v for k, v in definition.nodes.items()},
                                             changed, verify_contracts=False)
    except GraphError as error:
        raise GraphError(error.code, _bounded(f"Directory does not form a valid graph: {error}"),
                         location=error.location, diagnostics=error.diagnostics) from None
    created = sorted(n for n in inside if n not in definition.nodes)
    updated = sorted(n for n in candidate.nodes if n in definition.nodes
                     and (not candidate.nodes[n].same(definition.nodes[n])
                          or _presentations_of(candidate, n) != _presentations_of(definition, n)))
    return DirectoryOverlay(candidate, tuple(created), tuple(updated), tuple(sorted(deleted)),
                            tuple(ignored))


def directory_paths(files: Iterable[str]) -> list[str]:
    """Sorted unique paths, rejecting absolute or traversing names (for adapters)."""
    result: set[str] = set()
    for path in files:
        clean = path.replace("\\", "/")
        if clean.startswith("/") or any(p in ("", ".", "..") for p in clean.split("/")):
            raise _fail("Unsafe path", path)
        result.add(clean)
    return sorted(result)
