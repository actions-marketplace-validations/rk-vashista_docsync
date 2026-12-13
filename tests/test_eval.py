import json

import docsync.evalharness as ev
from docsync.config import Config
from docsync.embeddings import LexicalEmbedder
from docsync.evalharness import DATA, run_eval, summarize


def test_bundled_cases_are_well_formed():
    data = json.loads((DATA / "cases.json").read_text())
    ids = [c["id"] for c in data["cases"]]
    assert len(ids) == len(set(ids)) >= 20
    assert any(not c["expected_stale"] for c in data["cases"])  # negatives exist
    assert (DATA / "fixture" / "README.md").is_file()


def test_every_mutation_applies_cleanly(tmp_path):
    import shutil
    for case in json.loads((DATA / "cases.json").read_text())["cases"]:
        d = tmp_path / case["id"]
        shutil.copytree(DATA / "fixture", d)
        for m in case["mutations"]:
            ev.apply_mutation(d, case["id"], m)


def test_no_llm_baseline_has_full_recall(tmp_path):
    """Stage 1 (link graph) alone must not miss any stale section; the LLM then removes false alarms."""
    out = tmp_path / "r.json"
    run_eval(Config(), None, LexicalEmbedder(), output=str(out), as_json=True)
    data = json.loads(out.read_text())
    s = data["summary"]
    assert s["errors"] == 0 and s["fn"] == 0 and s["recall"] == 1.0
    negatives = {c["id"]: c for c in data["cases"] if not c["expected"]}
    for cid in ("neg-comment", "neg-whitespace", "neg-docstring", "neg-test-file", "neg-new-function",
                "neg-private-helper"):
        assert negatives[cid]["fp"] == 0, cid


def test_summarize_math():
    r = ev.CaseResult("a", "", ["x"], ["x"], tp=1)
    r2 = ev.CaseResult("b", "", [], ["y"], fp=1)
    s = summarize([r, r2])
    assert s["precision"] == 0.5 and s["recall"] == 1.0
