from docsync.code_parser import parse_code, parse_python


def by_q(chunks):
    return {c.qualname: c for c in chunks}


SRC = '''
import argparse
from dataclasses import dataclass

MAX_ITEMS = 10

@dataclass
class Config:
    """Settings."""
    timeout: int = 30

class Client:
    def get(self, user_id, flag=False):
        """Fetch."""
        return user_id

    def _private(self):
        pass

@app.get("/health")
def health():
    return 1

def build():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers()
    s = sub.add_parser("sync")
    s.add_argument("--workers", type=int, default=4)
'''


def test_python_chunk_kinds():
    q = by_q(parse_python("m.py", SRC))
    assert q["MAX_ITEMS"].kind == "constant"
    assert q["Config"].kind == "class"
    assert q["Config.timeout"].kind == "field" and "30" in q["Config.timeout"].signature
    assert q["Client.get"].kind == "method" and q["Client.get"].params == ["user_id", "flag"]
    assert q["health"].kind == "endpoint" and "GET /health" in q["health"].signature
    assert q["build:--workers"].kind == "cli-arg"
    assert q["build:sync"].kind == "cli-command"
    assert q["Client.get"].id == "m.py::Client.get"


def test_public_private():
    q = by_q(parse_python("m.py", SRC))
    assert q["Client.get"].is_public and not q["Client._private"].is_public


def test_semantic_hash_ignores_noise():
    base = 'def f(a, b=1):\n    """Doc."""\n    x = a + b\n    return x\n'
    noisy = 'def f(a,   b=1):\n    """Different doc."""\n    # a comment\n    x = a  +  b\n\n    return x\n'
    a, b = parse_python("m.py", base)[0], parse_python("m.py", noisy)[0]
    assert a.semantic_hash == b.semantic_hash and a.signature_hash == b.signature_hash


def test_hash_sensitivity():
    base = parse_python("m.py", "def f(a, b=1):\n    return a + b\n")[0]
    default = parse_python("m.py", "def f(a, b=2):\n    return a + b\n")[0]
    body = parse_python("m.py", "def f(a, b=1):\n    return a - b\n")[0]
    assert base.signature_hash != default.signature_hash
    assert base.signature_hash == body.signature_hash and base.semantic_hash != body.semantic_hash


def test_rename_hash_blind_to_name():
    a = parse_python("m.py", "def old(x):\n    return x * 2\n")[0]
    b = parse_python("m.py", "def new(x):\n    return x * 2\n")[0]
    assert a.rename_hash == b.rename_hash and a.semantic_hash != b.semantic_hash


def test_syntax_error_is_tolerated():
    assert parse_python("m.py", "def broken(:\n") == []


def test_duplicate_definitions_get_unique_ids():
    chunks = parse_python("m.py", "def f():\n    return 1\n\ndef f():\n    return 2\n")
    assert len({c.id for c in chunks}) == 2


TS = '''
/** Add numbers. */
export function add(a: number, b = 2): number {
  return a + b; // sum
}

export const mul = (a: number, b: number) => a * b;

export class Greeter {
  greet() { return "hi {"; }
}

export interface Options { retries: number }

function internal() { return 1 }
'''


def test_typescript_chunks():
    q = by_q(parse_code("a.ts", TS))
    assert q["add"].kind == "function" and q["add"].is_public and "b = 2" in q["add"].signature
    assert q["mul"].kind == "function"
    assert q["Greeter"].kind == "class" and q["Greeter"].end_line > q["Greeter"].start_line
    assert q["Options"].kind == "interface"
    assert q["internal"].kind == "function"
    assert "Add numbers" in q["add"].docstring


def test_typescript_comment_does_not_change_semantic_hash():
    a = parse_code("a.ts", "export function f(a) {\n  return a;\n}\n")[0]
    b = parse_code("a.ts", "export function f(a) {\n  // hello\n  return a;  \n}\n")[0]
    assert a.semantic_hash == b.semantic_hash
