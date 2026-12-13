from docsync.doc_parser import parse_markdown

MD = '''Intro text with `Foo.bar()`.

# Title

Top body.

## Config

Set `timeout` and `MAX_RETRIES`. Use `--workers` flag.

```python
client = Client(retries=3)
client.get_user(1)
```

# Second

```
# comment, not a heading
```

### Deep

Details about get_thing().

## Empty parent

### Child

Child body.

## Config

Duplicate heading.
'''


def test_sections_and_paths():
    secs = parse_markdown("d.md", MD)
    titles = [s.title for s in secs]
    assert "(intro)" in titles[0]
    assert "Title" in titles
    assert "Title > Config" in titles
    assert "Second > Deep" in titles  # a new H1 resets the heading stack
    assert "Second > Empty parent > Child" in titles
    assert "Second > Empty parent" not in titles  # heading with no body of its own is dropped


def test_fenced_hash_is_not_heading():
    secs = parse_markdown("d.md", MD)
    assert not any("comment, not a heading" in s.title for s in secs)


def test_duplicate_ids_unique():
    secs = parse_markdown("d.md", MD)
    assert len({s.id for s in secs}) == len(secs)


def test_refs_extracted():
    secs = {s.title: s for s in parse_markdown("d.md", MD)}
    refs = set(secs["Title > Config"].refs)
    assert {"timeout", "MAX_RETRIES", "--workers", "Client", "get_user", "retries"} <= refs
    assert "get_thing" in {r for s in secs.values() for r in s.refs}


def test_line_ranges_cover_section_text():
    text = "# T\n\nbody one\n\n## S\n\nbody two\n"
    lines = text.splitlines()
    for s in parse_markdown("d.md", text):
        assert "\n".join(lines[s.start_line - 1 : s.end_line]) == s.content


def test_stop_words_not_refs():
    s = parse_markdown("d.md", "# T\n\nRun `pip install foo` and `print`.\n")[0]
    assert "pip" not in s.refs and "print" not in s.refs


def test_kebab_case_names_link_to_snake_case_identifiers():
    s = parse_markdown("d.md", "# T\n\n| `confidence-threshold` | 0.85 |\n\nUse `--dry-run`.\n")[0]
    assert {"confidence_threshold", "dry_run", "--dry-run"} <= set(s.refs)
    from docsync.code_parser import parse_python
    from docsync.graph import Graph
    chunks = parse_python("c.py", "class S:\n    confidence_threshold: float = 0.85\n")
    g = Graph.build(chunks, [s], None)
    assert any(l.chunk_id.endswith("S.confidence_threshold") for l in g.links)
