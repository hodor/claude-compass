"""Check Python naming and verb-first conventions using the miner's measures."""

import argparse
import ast
import re
import sys
import tokenize
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "cli"))

import convmine  # noqa: E402


RULE_IDS = {"naming": "CONV-001", "verb-first": "CONV-005"}
CONSTANT_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")
# Calls whose result is a class, so the name bound to it is a class name.
CLASS_FACTORIES = {"namedtuple", "NamedTuple", "TypedDict", "Enum", "IntEnum", "TypeVar", "NewType", "type"}
LIFECYCLE_NAMES = {
    "setUp", "tearDown", "setUpClass", "tearDownClass", "setUpModule", "tearDownModule",
}


def _shape(name):
    """The miner's identifier shape, read without one trailing underscore:
    PEP 8 adds that underscore to a name that would clash with a keyword or
    builtin (`id_`, `input_`), and it does not change the name's case."""
    if len(name) > 1 and name.endswith("_") and not name.endswith("__"):
        name = name[:-1]
    return convmine._shape_of(name)


def _class_bindings(tree):
    """The names bound by an assignment whose value is a class factory call,
    such as `Task = namedtuple(...)`: those names are classes."""
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        func = node.value.func
        called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if called in CLASS_FACTORIES:
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return names


def _binding_name(node):
    """Return a binding's name and its permitted identifier shapes."""
    if isinstance(node, ast.arg):
        return node.arg, {"snake"}
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        return node.id, {"snake", "constant"}
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return node.name, {"snake"}
    if isinstance(node, ast.MatchMapping):
        return node.rest, {"snake"}
    if isinstance(node, ast.alias):
        original = node.name.rsplit(".", 1)[-1]
        if CONSTANT_NAME.fullmatch(original):
            return node.asname, {"constant"}
        if convmine._shape_of(original) == "pascal":
            return node.asname, {"pascal", "constant"}
        return node.asname, {"snake"}
    return None, set()


def check_tree(tree, rule):
    """Yield each violating name and line once, in source order."""
    violations = set()
    class_names = _class_bindings(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = node.name
            if name.startswith("_") or name in LIFECYCLE_NAMES:
                continue
            valid = (_shape(name) == "snake" if rule == "naming"
                     else convmine._is_verb(name))
        elif rule == "naming" and isinstance(node, ast.ClassDef):
            name = node.name
            if name.startswith("_"):
                continue
            valid = convmine._shape_of(name) == "pascal"
        elif rule == "naming":
            name, shapes = _binding_name(node)
            if not name or name.startswith("_"):
                continue
            if name in class_names:
                shapes = shapes | {"pascal"}
            valid = (_shape(name) in shapes
                     or "constant" in shapes and CONSTANT_NAME.fullmatch(name))
        else:
            continue
        if not valid:
            violations.add((node.lineno, name))
    yield from sorted(violations)


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rule", required=True, choices=RULE_IDS)
    parser.add_argument("files", nargs="*")
    parser.add_argument("--paths", nargs="+", default=[])
    args = parser.parse_args(argv)
    paths = list(dict.fromkeys([*args.files, *args.paths]))
    if not paths:
        parser.error("provide at least one file")
    conv_id = RULE_IDS[args.rule]
    failed = False
    for path in paths:
        try:
            with tokenize.open(path) as source:
                tree = ast.parse(source.read(), filename=path)
        except (OSError, UnicodeError, SyntaxError, ValueError) as exc:
            line = getattr(exc, "lineno", None) or 1
            detail = getattr(exc, "msg", str(exc))
            print(f"{conv_id} {path}:{line} {detail}", file=sys.stderr)
            failed = True
            continue
        for line, name in check_tree(tree, args.rule):
            print(f"{conv_id} {path}:{line} {name}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())
