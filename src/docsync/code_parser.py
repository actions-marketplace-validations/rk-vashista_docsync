"""Parse source files into semantic CodeChunks.

Python is parsed with the stdlib `ast` module (precise: comments, whitespace and docstrings never
affect the semantic hash).  TypeScript/JavaScript uses a lightweight scanner, good enough for
exported functions, classes, interfaces and type aliases.
"""

from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

from .models import CodeChunk, sha

LANG_BY_EXT = {
    ".py": "python", ".ts": "typescript", ".tsx": "typescript", ".js": "javascript",
    ".jsx": "javascript", ".mjs": "javascript",
}
HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options", "route", "websocket"}


def language_of(path: str) -> str | None:
    return LANG_BY_EXT.get(Path(path).suffix.lower())


def parse_code(path: str, text: str) -> list[CodeChunk]:
    lang = language_of(path)
    if lang == "python":
        return parse_python(path, text)
    if lang in ("typescript", "javascript"):
        return parse_ts(path, text, lang)
    return []


# ------------------------------------------------------------------------ Python


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _is_public(qualname: str) -> bool:
    for part in qualname.split("."):
        if part.startswith("_") and not (part.startswith("__") and part.endswith("__")):
            return False
    return True


def _decorator_text(node) -> list[str]:
    return [ast.unparse(d) for d in getattr(node, "decorator_list", [])]


def _func_signature(node) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{prefix} {node.name}({ast.unparse(node.args)}){ret}"


def _param_names(args: ast.arguments) -> list[str]:
    names = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
    if args.vararg:
        names.append(args.vararg.arg)
    if args.kwarg:
        names.append(args.kwarg.arg)
    return [n for n in names if n not in ("self", "cls")]


def _route_of(node) -> str | None:
    """Detect `@app.get("/path")`-style decorators."""
    for dec in getattr(node, "decorator_list", []):
        if (
            isinstance(dec, ast.Call)
            and isinstance(dec.func, ast.Attribute)
            and dec.func.attr.lower() in HTTP_METHODS
            and dec.args
            and isinstance(dec.args[0], ast.Constant)
            and isinstance(dec.args[0].value, str)
        ):
            return f"{dec.func.attr.upper()} {dec.args[0].value}"
    return None


class _PyVisitor:
    def __init__(self, path: str, text: str):
        self.path = path
        self.lines = text.splitlines()
        self.chunks: list[CodeChunk] = []
        self.seen: dict[str, int] = {}

    def _segment(self, node) -> tuple[str, int, int]:
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        end = node.end_lineno or node.lineno
        return "\n".join(self.lines[start - 1 : end]), start, end

    def _add(self, *, qualname, name, kind, signature, docstring, source, start, end,
             sig_hash, sem_hash, rename_hash, public, params=()) -> None:
        n = self.seen.get(qualname, 0) + 1
        self.seen[qualname] = n
        q = qualname if n == 1 else f"{qualname}#{n}"
        self.chunks.append(CodeChunk(
            id=f"{self.path}::{q}", path=self.path, qualname=q, name=name, kind=kind,
            language="python", signature=signature, docstring=docstring, source=source,
            start_line=start, end_line=end, signature_hash=sig_hash, semantic_hash=sem_hash,
            rename_hash=rename_hash, is_public=public, params=list(params),
        ))

    # -- scopes
    def visit_body(self, body, prefix: str, in_class: bool) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.function(node, prefix, in_class)
            elif isinstance(node, ast.ClassDef):
                self.klass(node, prefix)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                self.assignment(node, prefix, in_class)
            elif isinstance(node, (ast.If, ast.Try)):  # conditional definitions
                self.visit_body(node.body, prefix, in_class)
                for extra in (getattr(node, "orelse", []), getattr(node, "finalbody", [])):
                    self.visit_body(extra, prefix, in_class)
            self.collect_cli(node, prefix.rstrip(".") or "<module>")

    def function(self, node, prefix: str, in_class: bool) -> None:
        qual = prefix + node.name
        source, start, end = self._segment(node)
        decorators = _decorator_text(node)
        sig = _func_signature(node)
        stripped = copy.copy(node)
        stripped.body = _strip_docstring(node.body) or [ast.Pass()]
        sem = ast.dump(stripped)
        renamed = copy.copy(stripped)
        renamed.name = "_"
        route = _route_of(node)
        full_sig = "\n".join([*(f"@{d}" for d in decorators), sig])
        self._add(
            qualname=qual, name=node.name, kind="endpoint" if route else ("method" if in_class else "function"),
            signature=(f"{route}  ->  " if route else "") + full_sig,
            docstring=ast.get_docstring(node) or "", source=source, start=start, end=end,
            sig_hash=sha(full_sig), sem_hash=sha(sem), rename_hash=sha(ast.dump(renamed)),
            public=_is_public(qual), params=_param_names(node.args),
        )

    def klass(self, node: ast.ClassDef, prefix: str) -> None:
        qual = prefix + node.name
        source, start, end = self._segment(node)
        bases = ", ".join(ast.unparse(b) for b in [*node.bases, *node.keywords])
        decorators = _decorator_text(node)
        header = "\n".join([*(f"@{d}" for d in decorators), f"class {node.name}({bases})"])
        shell = copy.copy(node)
        shell.body = [
            s for s in _strip_docstring(node.body)
            if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ] or [ast.Pass()]
        renamed = copy.copy(shell)
        renamed.name = "_"
        self._add(
            qualname=qual, name=node.name, kind="class", signature=header,
            docstring=ast.get_docstring(node) or "", source=source, start=start, end=end,
            sig_hash=sha(header), sem_hash=sha(ast.dump(shell)), rename_hash=sha(ast.dump(renamed)),
            public=_is_public(qual),
        )
        self.visit_body(node.body, qual + ".", in_class=True)

    def assignment(self, node, prefix: str, in_class: bool) -> None:
        targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
        for t in targets:
            if not isinstance(t, ast.Name):
                continue
            is_const = t.id.isupper() and len(t.id) > 2 and not in_class
            if not (is_const or in_class):
                continue
            text = ast.unparse(node)
            source, start, end = self._segment(node)
            renamed = text.replace(t.id, "_", 1)
            self._add(
                qualname=prefix + t.id, name=t.id, kind="constant" if is_const else "field",
                signature=text, docstring="", source=source, start=start, end=end,
                sig_hash=sha(text), sem_hash=sha(text), rename_hash=sha(renamed),
                public=_is_public(prefix + t.id),
            )

    def collect_cli(self, node, scope: str) -> None:
        """argparse `add_argument` / `add_parser` calls become cli-arg / cli-command chunks."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = node.name if scope == "<module>" else f"{scope}.{node.name}"
            for child in ast.walk(node):
                if isinstance(child, ast.Call):
                    self.maybe_cli(child, scope)
        elif isinstance(node, (ast.Expr, ast.Assign)):
            for child in ast.walk(node):
                if isinstance(child, ast.Call):
                    self.maybe_cli(child, scope)

    def maybe_cli(self, call: ast.Call, scope: str) -> None:
        if not (isinstance(call.func, ast.Attribute) and call.func.attr in ("add_argument", "add_parser")):
            return
        strs = [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        if not strs:
            return
        if call.func.attr == "add_parser":
            name, kind = strs[0], "cli-command"
        else:
            longs = [s for s in strs if s.startswith("--")]
            name, kind = (longs or strs)[0], "cli-arg"
        text = ast.unparse(call)
        seg = ast.get_source_segment("\n".join(self.lines), call) or text
        self._add(
            qualname=f"{scope}:{name}", name=name, kind=kind, signature=text, docstring="",
            source=seg, start=call.lineno, end=call.end_lineno or call.lineno,
            sig_hash=sha(text), sem_hash=sha(text), rename_hash=sha(text.replace(name, "_")),
            public=True,
        )


def parse_python(path: str, text: str) -> list[CodeChunk]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    v = _PyVisitor(path, text)
    v.visit_body(tree.body, "", in_class=False)
    return v.chunks


# ------------------------------------------------------------------ TypeScript / JavaScript

_TS_DECL = re.compile(
    r"""^(?P<indent>[ \t]*)(?P<export>export\s+(?:default\s+)?)?(?:declare\s+)?
        (?:
          (?P<fn>(?:async\s+)?function\s*\*?\s*(?P<fname>[A-Za-z_$][\w$]*))
        | (?P<cls>(?:abstract\s+)?class\s+(?P<cname>[A-Za-z_$][\w$]*))
        | (?P<itf>interface\s+(?P<iname>[A-Za-z_$][\w$]*))
        | (?P<typ>type\s+(?P<tname>[A-Za-z_$][\w$]*))
        | (?P<enum>(?:const\s+)?enum\s+(?P<ename>[A-Za-z_$][\w$]*))
        | (?P<var>(?:const|let|var)\s+(?P<vname>[A-Za-z_$][\w$]*))
        )""",
    re.M | re.X,
)


def _strip_ts_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"(?<!:)//[^\n]*", "", src)
    return re.sub(r"\s+", " ", src).strip()


def _end_of_decl(text: str, start: int) -> int:
    """Index just past the declaration beginning at `start` (brace matching, or `;`/newline)."""
    depth, i, n = 0, start, len(text)
    seen_brace = False
    quote = None
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                return n
        elif text.startswith("/*", i):
            j = text.find("*/", i)
            i = n if j < 0 else j + 1
        elif c in "{(":
            depth += 1
            seen_brace = seen_brace or c == "{"
        elif c in "})":
            depth -= 1
            if depth == 0 and c == "}" and seen_brace:
                return i + 1
        elif c == ";" and depth == 0:
            return i + 1
        elif c == "\n" and depth == 0 and not seen_brace:
            # a one-line declaration ends at newline unless the line continues (=>, =, operators)
            rest = text[start:i].rstrip()
            if rest and rest[-1] not in "=>,(&|+-?:" and not rest.endswith("=>"):
                nxt = text[i + 1 : i + 80].lstrip()
                if not nxt.startswith((".", "?", ":", "&&", "||", "+")):
                    return i
        i += 1
    return n


def parse_ts(path: str, text: str, lang: str) -> list[CodeChunk]:
    chunks: list[CodeChunk] = []
    seen: dict[str, int] = {}
    pos = 0
    while True:
        m = _TS_DECL.search(text, pos)
        if not m:
            break
        kind_key = next(k for k in ("fn", "cls", "itf", "typ", "enum", "var") if m.group(k))
        name = m.group({"fn": "fname", "cls": "cname", "itf": "iname", "typ": "tname",
                        "enum": "ename", "var": "vname"}[kind_key])
        exported = bool(m.group("export"))
        start = m.start() + len(m.group("indent"))
        # Only top-level declarations (no indentation) to avoid nested helpers.
        if m.group("indent"):
            pos = m.end()
            continue
        end = _end_of_decl(text, m.end())
        source = text[start:end]
        if kind_key == "var" and not re.search(r"=>|function|=\s*[{\[A-Z\"'\d]", source[:400]):
            pos = max(end, m.end())
            continue
        head_end = len(source)
        for token in ("{", "=>"):
            idx = source.find(token)
            if idx >= 0:
                head_end = min(head_end, idx + (len(token) if token == "=>" else 0))
        signature = re.sub(r"\s+", " ", source[:head_end]).strip()
        norm = _strip_ts_comments(source)
        kind = {"fn": "function", "cls": "class", "itf": "interface", "typ": "type",
                "enum": "enum", "var": "constant"}[kind_key]
        if kind_key == "var" and "=>" in source[:head_end + 3]:
            kind = "function"
        doc = ""
        before = text[:start].rstrip()
        if before.endswith("*/"):
            doc = re.sub(r"^\s*\*\s?", "", before[before.rfind("/**") + 3 : -2], flags=re.M).strip() if "/**" in before else ""
        n = seen.get(name, 0) + 1
        seen[name] = n
        q = name if n == 1 else f"{name}#{n}"
        chunks.append(CodeChunk(
            id=f"{path}::{q}", path=path, qualname=q, name=name, kind=kind, language=lang,
            signature=signature, docstring=doc, source=source,
            start_line=text.count("\n", 0, start) + 1, end_line=text.count("\n", 0, end) + 1,
            signature_hash=sha(_strip_ts_comments(signature)), semantic_hash=sha(norm),
            rename_hash=sha(re.sub(rf"\b{re.escape(name)}\b", "_", norm)),
            is_public=exported or not name.startswith("_"), params=[],
        ))
        pos = max(end, m.end())
    return chunks
