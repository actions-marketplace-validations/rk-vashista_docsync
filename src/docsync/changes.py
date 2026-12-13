"""Turn a git diff into semantic code changes, discarding noise."""

from __future__ import annotations

from dataclasses import dataclass, field

from .code_parser import parse_code
from .config import Config
from .gitutil import Git
from .models import CodeChunk
from .scan import is_code_path, read_text


@dataclass
class ChunkChange:
    kind: str  # added | removed | renamed | signature | behavior
    old: CodeChunk | None
    new: CodeChunk | None
    note: str = ""

    @property
    def probe(self) -> CodeChunk:
        """The chunk to use when looking up docs: docs describe the *old* name/behaviour."""
        return self.old or self.new  # type: ignore[return-value]

    @property
    def id(self) -> str:
        return self.probe.id

    def label(self) -> str:
        o, n = self.old, self.new
        name = (n or o).qualname  # type: ignore[union-attr]
        return {
            "added": f"`{name}` was added",
            "removed": f"`{name}` was removed",
            "renamed": f"`{o.qualname}` was renamed to `{n.qualname}`" if o and n else name,
            "signature": f"`{name}` signature changed",
            "behavior": f"`{name}` behaviour changed",
        }[self.kind]


@dataclass
class ChangeSet:
    changes: list[ChunkChange] = field(default_factory=list)
    files_changed: int = 0
    code_files_changed: int = 0
    ignored: int = 0  # chunk-level changes discarded as non-semantic or moves


def _diff_file(old: list[CodeChunk], new: list[CodeChunk], stats: ChangeSet) -> list[ChunkChange]:
    old_by, new_by = {c.qualname: c for c in old}, {c.qualname: c for c in new}
    out: list[ChunkChange] = []
    removed = [c for q, c in old_by.items() if q not in new_by]
    added = [c for q, c in new_by.items() if q not in old_by]
    for q, o in old_by.items():
        n = new_by.get(q)
        if n is None:
            continue
        if o.signature_hash != n.signature_hash:
            out.append(ChunkChange("signature", o, n))
        elif o.semantic_hash != n.semantic_hash:
            out.append(ChunkChange("behavior", o, n))
        else:
            stats.ignored += 1  # comment / whitespace / docstring-only
    # Pure renames: same body under a different name.
    for r in list(removed):
        match = next((a for a in added if a.kind == r.kind and r.rename_hash == a.rename_hash), None)
        if match:
            out.append(ChunkChange("renamed", r, match))
            removed.remove(r)
            added.remove(match)
    out += [ChunkChange("removed", r, None) for r in removed]
    out += [ChunkChange("added", None, a) for a in added]
    return out


def compute_changes(root, cfg: Config, base: str, head: str | None) -> ChangeSet:
    """Semantic changes between `base` and `head` (None = working tree)."""
    git, result = Git(root), ChangeSet()
    files = git.diff_files(base, head)
    result.files_changed = len(files)
    for fc in files:
        path = fc.new_path or fc.old_path
        if not path or not is_code_path(path, cfg):
            continue
        result.code_files_changed += 1
        old_text = git.show(base, fc.old_path) if fc.old_path else None
        if fc.new_path is None:
            new_text = None
        elif head:
            new_text = git.show(head, fc.new_path)
        else:
            new_text = read_text(root, fc.new_path)
        old = parse_code(fc.old_path, old_text) if old_text is not None and fc.old_path else []
        new = parse_code(fc.new_path, new_text) if new_text is not None and fc.new_path else []
        # Normalise ids across file renames so chunks are matched by qualname.
        result.changes.extend(_diff_file(old, new, result))

    # Moves between files: a chunk that vanished from one file and appeared unchanged in another.
    removed = [c for c in result.changes if c.kind == "removed"]
    added = [c for c in result.changes if c.kind == "added"]
    for r in removed:
        for a in added:
            if (a.new and r.old and a.new.kind == r.old.kind and a.new.name == r.old.name
                    and a.new.rename_hash == r.old.rename_hash and a.new.rename_hash):
                result.changes.remove(r)
                result.changes.remove(a)
                added.remove(a)
                result.ignored += 2
                break
    return result
