from docsync.code_parser import parse_python
from docsync.doc_parser import parse_markdown
from docsync.embeddings import LexicalEmbedder, tokens, top_k_similar
from docsync.graph import Graph, load_graph_json

CODE = '''
class Client:
    def get_user(self, user_id):
        return user_id

    def get(self):
        pass

class Other:
    def get(self):
        pass

def parse_response(payload):
    """Extract the data section of a response payload."""
    return payload
'''
DOC = '''# D

## Users

Call `client.get_user(1)` to fetch a user.

## Qualified

Use `Client.get` for things.

## Generic

Call `get` sometimes.

## Parsing

This section explains how a response payload is parsed to extract its data section.
'''


def build(embedder=None):
    return Graph.build(parse_python("c.py", CODE), parse_markdown("d.md", DOC), embedder, with_links=True)


def links_by_chunk(g):
    out = {}
    for l in g.links:
        out.setdefault(l.chunk_id.split("::")[1], {})[l.section_id.split("::")[1]] = l
    return out


def test_name_links_and_weights():
    g = build()
    ln = links_by_chunk(g)
    assert ln["Client.get_user"]["D > Users"].via == "name"
    assert ln["Client.get_user"]["D > Users"].score >= 0.9  # unique name
    assert ln["Client.get"]["D > Qualified"].score == 1.0  # qualified mention
    # `get` is shared by two chunks: weak (<0.9) but still linked
    assert ln["Client.get"]["D > Generic"].score < 0.9


def test_embedding_links_add_unmentioned_sections():
    g = build(LexicalEmbedder())
    assert "D > Parsing" in links_by_chunk(g)["parse_response"]
    assert links_by_chunk(g)["parse_response"]["D > Parsing"].via == "embedding"


def test_links_for_removed_chunk_not_in_graph():
    g = build()
    removed = parse_python("old.py", "def legacy_fn():\n    pass\n")[0]
    doc = parse_markdown("e.md", "# E\n\n## S\n\nUse `legacy_fn()` here.\n")
    g2 = Graph.build(list(g.chunks.values()), doc, None, with_links=False)
    assert g2.links_for([removed])[removed.id][0].section_id.endswith("E > S")


def test_save_and_load(tmp_path):
    g = build()
    g.save(tmp_path / "g.json")
    data = load_graph_json(tmp_path / "g.json")
    assert data["links"] and data["chunks"] and data["sections"]


def test_tokens_split_identifiers():
    assert tokens("getUserName snake_case_name") == ["get", "user", "name", "snake", "case", "name"]


def test_top_k_dense_and_sparse():
    (idx, sim), = top_k_similar([1.0, 0.0], [[1.0, 0.0], [0.0, 1.0]], 2, 0.5)
    assert idx == 0 and abs(sim - 1.0) < 1e-6
    assert top_k_similar({1: 1.0}, [{1: 1.0}, {2: 1.0}], 2, 0.5) == [(0, 1.0)]


def test_prose_mentions_of_constants_link_by_words():
    chunks = parse_python("c.py", "DEFAULT_TIMEOUT_CONFIG = 5.0\nRETRY = 3\n\ndef unrelated():\n    return 1\n")
    docs = parse_markdown("d.md", "# D\n\n## Timeouts\n\nThe default behavior is to raise after 5 seconds of "
                          "network timeout.\n\n## Other\n\nNothing relevant, just a default value.\n")
    g = Graph.build(chunks, docs, None, with_links=True)
    linked = {(l.chunk_id.split("::")[1], l.section_id.split("::")[1], l.via) for l in g.links}
    assert ("DEFAULT_TIMEOUT_CONFIG", "D > Timeouts", "words") in linked
    # one matching word is not enough; single-word names and functions never word-link
    assert not any(c == "DEFAULT_TIMEOUT_CONFIG" and s == "D > Other" for c, s, _ in linked)
    assert not any(c in ("RETRY", "unrelated") and v == "words" for c, _, v in linked)
