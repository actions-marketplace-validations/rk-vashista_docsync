"""Parse markdown documentation into heading-delimited sections with code references."""

from __future__ import annotations

import re

from .models import DocSection, sha

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
DOTTED_RE = re.compile(rf"{IDENT}(?:\.{IDENT})*")
FLAG_RE = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")
KEBAB_RE = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?![\w-])")
CALL_RE = re.compile(rf"\b({IDENT}(?:\.{IDENT})*)\s*\(")
CONST_RE = re.compile(r"\b[A-Z][A-Z0-9_]{3,}\b")
INLINE_CODE_RE = re.compile(r"(`+)(.+?)\1")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
PLAIN_CALL_RE = re.compile(rf"\b({IDENT})\(\)")

STOP = {
    "the", "and", "for", "with", "this", "that", "from", "import", "print", "len", "str", "int",
    "float", "list", "dict", "set", "tuple", "bool", "true", "false", "none", "null", "self",
    "cls", "def", "class", "return", "yield", "pass", "async", "await", "try", "except", "raise",
    "if", "else", "elif", "while", "not", "pip", "npm", "git", "cd", "ls", "echo", "export",
    "range", "open", "type", "json", "text", "args", "kwargs", "http", "https", "www", "com",
    "const", "let", "var", "function", "new", "console", "log", "require", "module", "bash", "sh",
    "python", "python3", "node", "yaml", "toml", "docker", "run", "sudo", "curl", "install",
    "True", "False", "None",
}


def _add_dotted(token: str, refs: set[str]) -> None:
    if token.lower() in STOP or len(token) < 3:
        return
    refs.add(token)
    if "." in token:
        parts = token.split(".")
        if parts[-1].lower() not in STOP and len(parts[-1]) >= 3:
            refs.add(parts[-1])
        if parts[0][:1].isupper():
            refs.add(parts[0])


def _add_kebab(text: str, refs: set[str]) -> None:
    """`confidence-threshold` / `--dry-run` in docs usually name `confidence_threshold` / `dry_run`."""
    for kb in KEBAB_RE.findall(text):
        snake = kb.replace("-", "_")
        if snake.lower() not in STOP and len(snake) >= 3:
            refs.add(snake)
    for flag in FLAG_RE.findall(text):
        refs.add(flag.lstrip("-").replace("-", "_"))


def extract_refs(text: str, in_fence_lines: list[str]) -> list[str]:
    refs: set[str] = set()
    for _, span in INLINE_CODE_RE.findall(text):
        _add_kebab(span, refs)
        for tok in DOTTED_RE.findall(span):
            _add_dotted(tok, refs)
        refs.update(FLAG_RE.findall(span))
        refs.update(CONST_RE.findall(span))
    for name in PLAIN_CALL_RE.findall(text):
        _add_dotted(name, refs)
    refs.update(CONST_RE.findall(text))
    refs.update(FLAG_RE.findall(text))
    fence_text = "\n".join(in_fence_lines)
    _add_kebab(fence_text, refs)
    for tok in CALL_RE.findall(fence_text):
        _add_dotted(tok, refs)
    for tok in re.findall(rf"\b(?:class|def|function|import|from)\s+({IDENT}(?:\.{IDENT})*)", fence_text):
        _add_dotted(tok, refs)
    refs.update(FLAG_RE.findall(fence_text))
    refs.update(CONST_RE.findall(fence_text))
    # keyword arguments / attribute names in examples: foo(timeout=10), config.timeout
    for kw in re.findall(rf"\b({IDENT})\s*=(?!=)", fence_text):
        _add_dotted(kw, refs)
    for kw in re.findall(rf"\b({IDENT})\s*=(?!=)", " ".join(s for _, s in INLINE_CODE_RE.findall(text))):
        _add_dotted(kw, refs)
    return sorted(refs)


def parse_markdown(path: str, text: str) -> list[DocSection]:
    lines = text.splitlines()
    # 1) find headings (outside fenced code)
    heads: list[tuple[int, int, str]] = []  # (line index, level, title)
    fence: str | None = None
    for i, line in enumerate(lines):
        fm = FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)[0]
            fence = None if fence == marker else (fence or marker)
            continue
        if fence:
            continue
        hm = HEADING_RE.match(line)
        if hm:
            heads.append((i, len(hm.group(1)), hm.group(2).strip()))
    # 2) slice sections
    bounds: list[tuple[int, int, list[str], int]] = []  # start, end(excl), heading path, level
    if not heads or heads[0][0] > 0:
        first = heads[0][0] if heads else len(lines)
        if any(l.strip() for l in lines[:first]):
            bounds.append((0, first, [], 0))
    stack: list[tuple[int, str]] = []
    for idx, (ln, level, title) in enumerate(heads):
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        end = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
        bounds.append((ln, end, [t for _, t in stack], level))
    # 3) build sections
    sections: list[DocSection] = []
    seen: dict[str, int] = {}
    for start, end, hpath, level in bounds:
        chunk = lines[start:end]
        while chunk and not chunk[-1].strip():
            chunk.pop()
        if not chunk:
            continue
        body_lines = chunk[1:] if hpath else chunk
        if hpath and not any(l.strip() for l in body_lines):
            continue  # heading with no body of its own
        content = "\n".join(chunk)
        fenced: list[str] = []
        prose_lines: list[str] = []
        f: str | None = None
        for line in chunk:
            fm = FENCE_RE.match(line)
            if fm:
                marker = fm.group(1)[0]
                f = None if f == marker else (f or marker)
                continue
            (fenced if f else prose_lines).append(line)
        prose = "\n".join(prose_lines)
        title = " > ".join(hpath) if hpath else "(intro)"
        sid = f"{path}::{title}"
        n = seen.get(sid, 0) + 1
        seen[sid] = n
        if n > 1:
            sid = f"{sid} #{n}"
        sections.append(DocSection(
            id=sid, path=path, heading_path=hpath or ["(intro)"], level=level, content=content,
            start_line=start + 1, end_line=start + len(chunk), refs=extract_refs(prose, fenced),
            content_hash=sha(content),
        ))
    return sections
