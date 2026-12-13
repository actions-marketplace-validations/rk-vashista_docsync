"""All LLM prompts in one place."""

from __future__ import annotations

from .changes import ChunkChange
from .models import DocSection

VERIFY_SYSTEM = """You are a meticulous technical-documentation auditor.

You are given code changes from a pull request and ONE section of a project's documentation that may
describe that code. Decide whether the documentation section is now STALE: it contains a concrete
statement, example, default value, parameter or option name, command, flag, return value or
behaviour description that is no longer accurate for the NEW code.

Rules:
- Judge only against the code shown. Do not speculate about code you cannot see.
- Stale means something the section says is now wrong or misleading. Missing coverage of a new
  optional feature is NOT stale unless the section claims to be exhaustive.
- Refactors that preserve behaviour (renamed locals, restructured loops, performance work,
  internal helpers) are NOT stale. Be skeptical: when the docs remain true, answer stale=false.
- If a documented symbol was removed or renamed, any text or example that still uses the old name is stale.
- If the section was already edited in this pull request, judge the section as it reads now.
- change_type: "simple" for mechanical fixes (renamed symbol/parameter/flag, changed default or
  constant, changed signature). "complex" when fixing it needs judgement (new or removed capability,
  changed semantics, new error behaviour, restructured workflow).

Reply with ONE JSON object and nothing else:
{"stale": true|false,
 "confidence": <0.0-1.0, your confidence in this verdict>,
 "change_type": "simple"|"complex",
 "reason": "<one or two sentences naming exactly what is wrong, or why the docs are still accurate>",
 "stale_excerpts": ["<verbatim quotes from the section that are now wrong>"]}"""

REPAIR_SYSTEM = """You are a senior technical writer repairing stale documentation.

You receive a documentation section, a diagnosis of what is wrong, and the code changes that made
it stale. Rewrite ONLY the inaccurate parts so the section is correct for the NEW code.

Rules:
- Keep every line that is still accurate exactly as written (wording, formatting, punctuation).
- Keep the heading line exactly as it is. Keep the markdown structure, tone, voice and code-fence languages.
- Do not add new sections, marketing language, or commentary about the change. Do not write "now",
  "previously" or "changed" unless the section already uses that style.
- Only use identifiers, flags and values that appear in the code you were shown.
- "todos" is only for genuine open questions a human must answer: a decision the code does not
  settle, or information that is not available to you. Never use it to ask for confirmation of
  facts the diagnosis or the code changes already establish, and never to hedge. If the fix is
  clear, return an empty list. An unnecessary TODO blocks an otherwise safe automatic fix.

Reply with ONE JSON object and nothing else:
{"updated_section": "<the full section as markdown, heading line included>",
 "confidence": <0.0-1.0>,
 "summary": "<one sentence describing what you changed>",
 "todos": ["<open questions for a human reviewer, if any>"]}"""

VALIDATE_SYSTEM = """You are a strict reviewer acting as a quality gate for automated documentation fixes.

Compare the ORIGINAL section, the PROPOSED section and the NEW code. Check:
1. accurate: does the proposed section correctly describe the new code (no stale or invented claims)?
2. preserved_correct_parts: were the parts that were already correct left untouched?
3. style_consistent: does the writing style, tone and formatting match the rest of the original?

Reply with ONE JSON object and nothing else:
{"accurate": true|false, "preserved_correct_parts": true|false, "style_consistent": true|false,
 "confidence": <0.0-1.0>, "issues": ["<specific problems, empty if none>"]}"""


def _trunc(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def render_changes(changes: list[ChunkChange], max_chars: int) -> str:
    blocks = []
    for ch in changes:
        lang = (ch.new or ch.old).language  # type: ignore[union-attr]
        path = (ch.new or ch.old).path  # type: ignore[union-attr]
        old = f"```{lang}\n{_trunc(ch.old.source, max_chars)}\n```" if ch.old else "(did not exist before)"
        new = f"```{lang}\n{_trunc(ch.new.source, max_chars)}\n```" if ch.new else "(removed in the new code)"
        blocks.append(
            f"### {ch.label()}  [{ch.kind}] in {path}\nOLD:\n{old}\nNEW:\n{new}"
        )
    return "\n\n".join(blocks)


def verify_prompt(section: DocSection, changes: list[ChunkChange], max_chars: int,
                  edited_in_pr: bool) -> str:
    note = "\nNote: this section was already edited in this pull request.\n" if edited_in_pr else ""
    return (
        f"## Code changes\n{render_changes(changes, max_chars)}\n\n"
        f"## Documentation section ({section.path}, lines {section.start_line}-{section.end_line})\n"
        f"{note}<section>\n{section.content}\n</section>"
    )


def repair_prompt(section: DocSection, changes: list[ChunkChange], reason: str,
                  excerpts: list[str], max_chars: int, feedback: list[str] | None = None) -> str:
    ex = "\n".join(f"- {e}" for e in excerpts) or "- (not specified)"
    fb = ""
    if feedback:
        fb = "\n## Problems with your previous attempt (fix these)\n" + "\n".join(f"- {f}" for f in feedback) + "\n"
    return (
        f"## Diagnosis\n{reason}\nStale excerpts:\n{ex}\n\n"
        f"## Code changes\n{render_changes(changes, max_chars)}\n{fb}\n"
        f"## Current section to repair\n<section>\n{section.content}\n</section>"
    )


def validate_prompt(section: DocSection, proposed: str, changes: list[ChunkChange], max_chars: int) -> str:
    return (
        f"## NEW code\n{render_changes(changes, max_chars)}\n\n"
        f"## ORIGINAL section\n<original>\n{section.content}\n</original>\n\n"
        f"## PROPOSED section\n<proposed>\n{proposed}\n</proposed>"
    )
