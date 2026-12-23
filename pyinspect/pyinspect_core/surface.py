"""Read public names, definition sites, and signatures with ``ast``; run no package code."""

from __future__ import annotations

import ast
import builtins
import gc
import os
import sys
import unicodedata
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from pyinspect_core.config import (
    SURFACE_LINE_LIMIT,
    SURFACE_NAME_LIMIT,
    SURFACE_RESOLVE_DEPTH,
    SURFACE_ROOT_LIMIT,
    SYMBOL_MATCH_LIMIT,
    SYMBOL_SIGNATURE_LIMIT,
)
from pyinspect_core.layout import (
    METADATA_SUFFIXES,
    STUBS_SUFFIX,
    Root,
    collapsible_test_dir,
    find_roots,
    is_sdist_tree,
)

_COMPILED_SUFFIXES = (".pyd", ".so")
_ALL_MUTATORS = frozenset({"append", "extend", "insert", "remove", "pop", "clear"})
# ``type X = ...`` exists from Python 3.12.
_TYPE_ALIAS: type[ast.AST] | None = getattr(ast, "TypeAlias", None)

# How to pick among several bindings of a name. ``_PUBLIC``: the first one that leads to a
# definition, the implementation before the stub. The other two resolve a base class, so a later
# unconditional binding replaces the earlier ones; they differ in the kind of file they prefer.
_PUBLIC = "public"
_BASE_PY = "base-py"
_BASE_PYI = "base-pyi"
# Bases from here are not followed, and not reported either: they are in almost every package.
_KNOWN_MODULES = sys.stdlib_module_names | {"typing_extensions"}


@dataclass(frozen=True)
class Definition:
    """A function, class, or assignment in a module or class body."""

    name: str
    kind: str  # "function" / "class" / "variable"
    line: int
    end_line: int
    node: ast.stmt
    conditional: bool = False  # inside ``if`` or ``try``

    def signature(self, *, annotations: bool = True, scope: str = "") -> str:
        """One line of source text, never cut. Falls back to the name if it cannot be unparsed.

        ``scope`` (``"Session."``) is put before the name.
        """
        try:
            text = self._render(annotations, scope)
        except (RecursionError, ValueError):
            text = f"{scope}{self.name}"
        return " ".join(text.split())

    def _render(self, annotations: bool, scope: str) -> str:
        node = self.node
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            args = node.args if annotations else _without_annotations(node.args)
            returns = f" -> {ast.unparse(node.returns)}" if annotations and node.returns else ""
            return f"{prefix} {scope}{node.name}({ast.unparse(args)}){returns}"
        if isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(item) for item in [*node.bases, *node.keywords])
            name = f"class {scope}{node.name}"
            return f"{name}({bases})" if bases else name
        return f"variable {scope}{ast.unparse(node)}"


@dataclass(frozen=True)
class Import:
    """``import module`` (``attr`` is None) or ``from module import attr``, bound to ``name``."""

    name: str
    module: str | None  # absolute; None when a relative import leaves the distribution
    attr: str | None
    explicit: bool  # the ``Y as Y`` re-export form
    text: str
    conditional: bool = False


@dataclass
class Source:
    """One parsed file."""

    path: str  # relative to the tree, ``/`` separated
    module: str
    is_package: bool
    bindings: dict[str, list[Definition | Import]] = field(default_factory=dict)
    stars: list[Import] = field(default_factory=list)
    all_names: list[str] | None = None
    all_is_static: bool = True

    @property
    def is_stub(self) -> bool:
        return self.path.endswith(".pyi")


@dataclass(frozen=True)
class Target:
    """What a public name refers to."""

    kind: str  # "definition" / "module" / "external" / "compiled" / "unresolved"
    path: str = ""
    definition: Definition | None = None
    count: int = 1  # definitions of the same name in that file
    detail: str = ""
    origin: str = ""  # dotted name of an external import; empty when it is not known

    @property
    def is_found(self) -> bool:
        return self.kind in ("definition", "module")


@dataclass(frozen=True)
class PublicName:
    name: str
    target: Target


@dataclass(frozen=True)
class Surface:
    """Every public name of one root. Only the formatting truncates."""

    root: Root
    path: str
    from_all: bool
    names: list[PublicName]
    # ``(path, reason)`` for each cause of a list that may be wrong; empty when it is complete.
    partial: list[tuple[str, str]]


@dataclass(frozen=True)
class Match:
    """One definition found by ``--symbol``."""

    path: str  # relative to the tree
    module: str
    qualname: tuple[str, ...]  # inside the module, e.g. ``("Session", "get")``
    definition: Definition

    @property
    def full_name(self) -> str:
        return ".".join((self.module, *self.qualname))


@dataclass(frozen=True)
class OutsideBase:
    """A base class whose source cannot be followed."""

    text: str
    path: str  # the file that names it; empty when ``text`` is a full name
    is_known: bool  # from the standard library, so not worth a note


@dataclass(frozen=True)
class Member:
    """A name in a class body, with every definition of it (overloads, a property's setter)."""

    name: str
    owner: Match  # the class whose body it is in
    definitions: tuple[Definition, ...]

    @property
    def is_special_variable(self) -> bool:
        """``__slots__`` and the like, and a special method that is assigned."""
        return self.name.startswith("__") and all(d.kind == "variable" for d in self.definitions)

    @property
    def target(self) -> Target:
        return Target("definition", self.owner.path, self.definitions[0], len(self.definitions))

    def describe(self) -> str:
        """Every signature, uncut and without its location, to compare two versions."""
        return "; ".join(definition.signature() for definition in self.definitions)


@dataclass(frozen=True)
class Inherited:
    """A member that ``child`` gets from ``owner``."""

    child: Match
    owner: Match
    matches: list[Match]
    skipped: list[OutsideBase]  # earlier in the resolution order; may define the member too


def _without_annotations(args: ast.arguments) -> ast.arguments:
    def bare(arg: ast.arg | None) -> ast.arg | None:
        return ast.arg(arg=arg.arg) if arg is not None else None

    return ast.arguments(
        posonlyargs=[ast.arg(arg=a.arg) for a in args.posonlyargs],
        args=[ast.arg(arg=a.arg) for a in args.args],
        vararg=bare(args.vararg),
        kwonlyargs=[ast.arg(arg=a.arg) for a in args.kwonlyargs],
        kw_defaults=args.kw_defaults,
        kwarg=bare(args.kwarg),
        defaults=args.defaults,
    )


def _is_all(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "__all__"


def _changes_all(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if _is_all(child) and isinstance(child.ctx, ast.Store):
            return True
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and _is_all(child.func.value)
            and child.func.attr in _ALL_MUTATORS
        ):
            return True
    return False


def _target_names(node: ast.expr) -> Iterator[str]:
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, ast.Tuple | ast.List):
        for item in node.elts:
            yield from _target_names(item)
    elif isinstance(node, ast.Starred):
        yield from _target_names(node.value)


class _Scanner:
    """Fill a ``Source`` from module-level statements."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self._conditional = False

    def scan(self, body: list[ast.stmt], *, conditional: bool = False) -> None:
        for node in body:
            self._conditional = conditional
            self._statement(node, conditional)

    def _statement(self, node: ast.stmt, conditional: bool) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            self._define(node.name, "function", node)
        elif isinstance(node, ast.ClassDef):
            self._define(node.name, "class", node)
        elif isinstance(node, ast.Import):
            self._import(node)
        elif isinstance(node, ast.ImportFrom):
            self._import_from(node)
        elif isinstance(node, ast.Assign):
            self._assign(node, node.targets, node.value, conditional)
        elif isinstance(node, ast.AnnAssign):
            self._assign(node, [node.target], node.value, conditional)
        elif isinstance(node, ast.AugAssign):
            if _is_all(node.target):
                self._extend_all(node.value if isinstance(node.op, ast.Add) else None)
        elif isinstance(node, ast.If):
            self.scan(node.body, conditional=True)
            self.scan(node.orelse, conditional=True)
        elif isinstance(node, ast.Try | ast.TryStar):
            self.scan(node.body, conditional=True)
            for handler in node.handlers:
                self.scan(handler.body, conditional=True)
            self.scan(node.orelse, conditional=True)
            self.scan(node.finalbody, conditional=True)
        elif isinstance(node, ast.With):
            self.scan(node.body, conditional=conditional)
        elif isinstance(node, ast.Delete) and not conditional:
            for target in node.targets:
                for name in _target_names(target):
                    self.source.bindings.pop(name, None)
        elif _TYPE_ALIAS is not None and isinstance(node, _TYPE_ALIAS):
            self._define(node.name.id, "variable", node)
        elif isinstance(node, ast.Expr) and self._all_call(node.value):
            pass
        elif _changes_all(node):
            self.source.all_is_static = False

    def _bind(self, binding: Definition | Import) -> None:
        if self._conditional:
            binding = replace(binding, conditional=True)
        self.source.bindings.setdefault(binding.name, []).append(binding)

    def _define(self, name: str, kind: str, node: ast.stmt) -> None:
        self._bind(Definition(name, kind, node.lineno, node.end_lineno or node.lineno, node))

    def _assign(
        self,
        node: ast.stmt,
        targets: list[ast.expr],
        value: ast.expr | None,
        conditional: bool,
    ) -> None:
        for target in targets:
            if _is_all(target):
                # Branches are alternatives, so collect them instead of replacing.
                previous = self.source.all_names
                if not conditional:
                    self.source.all_names = None
                    self.source.all_is_static = True
                self._extend_all(value, previous=previous)
                continue
            for name in _target_names(target):
                if name == "__all__":
                    self._extend_all(None)
                else:
                    self._define(name, "variable", node)

    def _all_call(self, node: ast.expr) -> bool:
        """Handle ``__all__.append(x)`` and ``__all__.extend(xs)``."""
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and _is_all(node.func.value)
            and node.func.attr in ("append", "extend")
            and len(node.args) == 1
        ):
            return False
        arg = node.args[0]
        self._extend_all(ast.List(elts=[arg]) if node.func.attr == "append" else arg)
        return True

    def _extend_all(self, value: ast.expr | None, *, previous: list[str] | None = None) -> None:
        names, static = self._read_names(value, previous)
        known = self.source.all_names or []
        self.source.all_names = list(dict.fromkeys([*known, *names]))
        self.source.all_is_static = self.source.all_is_static and static

    def _read_names(
        self, node: ast.expr | None, previous: list[str] | None
    ) -> tuple[list[str], bool]:
        """Return the names that are literal, and whether that is all of them."""
        if isinstance(node, ast.List | ast.Tuple):
            names: list[str] = []
            static = True
            for item in node.elts:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    names.append(item.value)
                elif isinstance(item, ast.Starred):
                    inner, inner_static = self._read_names(item.value, previous)
                    names.extend(inner)
                    static = static and inner_static
                else:
                    static = False
            return names, static
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, left_static = self._read_names(node.left, previous)
            right, right_static = self._read_names(node.right, previous)
            return left + right, left_static and right_static
        if node is not None and _is_all(node) and previous is not None:
            return previous, True
        return [], False

    def _import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.partition(".")[0]
            module = alias.name if alias.asname else name
            text = f"import {alias.name}"
            self._bind(Import(name, module, None, alias.asname == alias.name, text))

    def _import_from(self, node: ast.ImportFrom) -> None:
        module = self._absolute(node.module, node.level)
        written = "." * node.level + (node.module or "")
        for alias in node.names:
            text = f"from {written} import {alias.name}"
            binding = Import(
                alias.asname or alias.name, module, alias.name, alias.asname == alias.name, text
            )
            if alias.name == "*":
                self.source.stars.append(binding)
            else:
                self._bind(binding)

    def _absolute(self, module: str | None, level: int) -> str | None:
        if level == 0:
            return module
        parts = self.source.module.split(".")
        drop = level - 1 if self.source.is_package else level
        if drop >= len(parts):
            return None
        return ".".join([*parts[: len(parts) - drop], *([module] if module else [])])


def _class_body(source: Source, node: ast.ClassDef) -> Source:
    body = Source(source.path, source.module, source.is_package)
    _Scanner(body).scan(node.body)
    return body


def _iter_matches(source: Source) -> Iterator[Match]:
    """Module-level definitions and class members. Function bodies are not searched."""

    def walk(scope: Source, outer: tuple[str, ...]) -> Iterator[Match]:
        for bindings in scope.bindings.values():
            for binding in bindings:
                if not isinstance(binding, Definition):
                    continue
                qualname = (*outer, binding.name)
                yield Match(source.path, source.module, qualname, binding)
                if isinstance(binding.node, ast.ClassDef):
                    yield from walk(_class_body(source, binding.node), qualname)

    yield from walk(source, ())


def _dotted(node: ast.expr) -> list[str] | None:
    """``a.b.C`` or ``a.b.C[T]`` as names; None for any other expression."""
    while isinstance(node, ast.Subscript):
        node = node.value
    names: list[str] = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    return [node.id, *reversed(names)] if isinstance(node, ast.Name) else None


def _in_force(bindings: list[Definition | Import]) -> list[Definition | Import]:
    """Drop the bindings that a later unconditional one replaces."""
    start = max((i for i, b in enumerate(bindings) if not b.conditional), default=0)
    return bindings[start:]


def _bound_before(scope: Source, name: str, definition: Definition) -> list[Definition | Import]:
    """The bindings of ``name`` that the bases of the class ``definition`` can refer to."""
    bindings = scope.bindings.get(name, [])
    if definition in bindings:  # ``class Session(Session)`` extends an earlier one
        bindings = bindings[: bindings.index(definition)]
    earlier = [b for b in bindings if isinstance(b, Import) or b.line < definition.line]
    # A stub may refer to a class further down.
    return earlier or (bindings if scope.is_stub else [])


_Order = list[Match | OutsideBase]


def _merge_orders(orders: list[_Order]) -> _Order | None:
    """The C3 merge; None if there is no consistent order."""
    orders = [list(order) for order in orders if order]
    merged: _Order = []
    while orders:
        head = next((o[0] for o in orders if not any(o[0] in other[1:] for other in orders)), None)
        if head is None:
            return None
        merged.append(head)
        orders = [rest for o in orders if (rest := o[1:] if o[0] == head else o)]
    return merged


def _module_name(root: Root) -> str:
    return ".".join((root.parts[0].removesuffix(STUBS_SUFFIX), *root.parts[1:]))


class SourceTree:
    """The modules of an unpacked distribution, parsed on demand and only once."""

    def __init__(self, tree_root: Path) -> None:
        self.tree_root = tree_root
        self.roots = find_roots(tree_root)
        self.is_sdist = is_sdist_tree(tree_root)
        # ``src/demo`` in an sdist is the module ``demo``.
        self._base = self.roots[0].base if self.roots else ()
        self.failures: dict[str, str] = {}
        self._files: dict[str, list[str]] = {}
        self._compiled: dict[str, str] = {}
        self._directories: dict[str, str] = {}
        self._parsed: dict[str, Source | None] = {}
        self._found: dict[tuple[str, str, str], Target] = {}
        self._orders: dict[tuple[Match, str], _Order] = {}
        self._bodies: dict[Match, dict[str, Member]] = {}
        self._list_modules()
        self._module_names = {
            path: module for module, paths in self._files.items() for path in paths
        }
        self._directory_names = {path: module for module, path in self._directories.items()}

    def _list_modules(self) -> None:
        # List names once: a lookup on a case-insensitive disk would confuse
        # ``session`` with ``Session``.
        for current, dirs, files in os.walk(self.tree_root):
            relative = Path(current).relative_to(self.tree_root)
            parts = relative.parts
            if not parts:
                dirs[:] = [d for d in dirs if not d.endswith(METADATA_SUFFIXES)]
            dirs.sort()
            # ``demo-stubs`` describes the module ``demo``.
            inner = parts[len(self._base) :] if parts[: len(self._base)] == self._base else parts
            package = (inner[0].removesuffix(STUBS_SUFFIX), *inner[1:]) if inner else ()
            if package:
                self._directories.setdefault(".".join(package), relative.as_posix())
            for filename in sorted(files):
                stem, _dot, rest = filename.partition(".")
                name = ".".join(package if stem == "__init__" else (*package, stem))
                path = (relative / filename).as_posix()
                if rest in ("py", "pyi"):
                    self._files.setdefault(name, []).append(path)
                elif filename.endswith(_COMPILED_SUFFIXES):
                    self._compiled.setdefault(name, path)
        for paths in self._files.values():
            # A package shadows a module; the implementation comes before the stub.
            paths.sort(
                key=lambda p: (p.endswith(".pyi"), Path(p).stem != "__init__", STUBS_SUFFIX in p)
            )

    def parse(self, path: str, module: str) -> Source | None:
        if path not in self._parsed:
            source = Source(path, module, is_package=Path(path).stem == "__init__")
            try:
                # Bytes, so that ast applies the file's own encoding declaration.
                content = (self.tree_root / path).read_bytes()
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    body = ast.parse(content).body
                _Scanner(source).scan(body)
            except (SyntaxError, ValueError, RecursionError, MemoryError, OSError) as exc:
                self.failures[path] = type(exc).__name__
                self._parsed[path] = None
            else:
                self._parsed[path] = source
        return self._parsed[path]

    def _sources(self, module: str, mode: str = _PUBLIC) -> Iterator[Source]:
        paths = self._files.get(module, [])
        if mode == _BASE_PYI:
            paths = sorted(paths, key=lambda path: not path.endswith(".pyi"))
        for path in paths:
            source = self.parse(path, module)
            if source is not None:
                yield source

    def _has_module(self, module: str) -> bool:
        return module in self._files or module in self._compiled or module in self._directories

    def _is_namespace(self, module: str) -> bool:
        """A bare directory: other distributions may add modules to it."""
        return module not in self._files and module not in self._compiled

    def _is_local(self, binding: Import) -> bool:
        module = binding.module
        if module is None or not self._has_module(module):
            return False
        if binding.attr is None or not self._is_namespace(module):
            return True
        return self._has_module(f"{module}.{binding.attr}")

    def _module_target(self, module: str) -> Target:
        paths = self._files.get(module)
        path = paths[0] if paths else self._compiled.get(module) or self._directories[module]
        return Target("module", path)

    def resolve(
        self,
        module: str,
        name: str,
        seen: frozenset[tuple[str, str]] = frozenset(),
        mode: str = _PUBLIC,
    ) -> Target:
        """Follow re-exports inside the distribution to the definition of ``module.name``."""
        key = (module, name)
        if (*key, mode) in self._found:
            return self._found[*key, mode]
        if key in seen or len(seen) >= SURFACE_RESOLVE_DEPTH:
            return Target("unresolved")
        seen |= {key}

        fallback: Target | None = None
        for source in self._sources(module, mode):
            target = self._resolve_in(source, name, seen, mode)
            if target.is_found:
                self._found[*key, mode] = target
                return target
            if fallback is None or fallback.kind == "unresolved":
                fallback = target
        submodule = f"{module}.{name}"
        if self._has_module(submodule):
            return self._module_target(submodule)
        if module in self._compiled and (fallback is None or fallback.kind == "unresolved"):
            return Target("compiled", self._compiled[module])
        return fallback or Target("unresolved")

    def _resolve_in(
        self,
        source: Source,
        name: str,
        seen: frozenset[tuple[str, str]],
        mode: str = _PUBLIC,
    ) -> Target:
        """Prefer the first binding that leads to a definition over one that does not."""
        bindings = source.bindings.get(name, [])
        if mode != _PUBLIC:
            bindings = _in_force(bindings)
        fallback = Target("unresolved")
        for binding in bindings:
            if isinstance(binding, Definition):
                count = sum(isinstance(b, Definition) for b in bindings)
                return Target("definition", source.path, binding, count)
            target = self._resolve_import(binding, seen, mode)
            if target.is_found:
                return target
            if fallback.kind == "unresolved":
                fallback = target
        for star in source.stars:
            if star.module is None or not self._star_provides(star.module, name, mode):
                continue
            target = self.resolve(star.module, name, seen, mode)
            if target.is_found:
                return target
            if fallback.kind == "unresolved":
                fallback = target
        return fallback

    def _resolve_import(
        self, binding: Import, seen: frozenset[tuple[str, str]], mode: str
    ) -> Target:
        if not self._is_local(binding) or binding.module is None:
            origin = ".".join(filter(None, (binding.module, binding.attr)))
            return Target("external", detail=binding.text, origin=origin if binding.module else "")
        if binding.attr is None:
            return self._module_target(binding.module)
        return self.resolve(binding.module, binding.attr, seen, mode)

    def _star_provides(self, module: str, name: str, mode: str) -> bool:
        source = next(self._sources(module, mode), None)
        if source is None:
            return False
        if source.all_names is not None and source.all_is_static:
            return name in source.all_names
        return not name.startswith("_") or name in (source.all_names or [])

    def _public_names(
        self, source: Source, seen: frozenset[str] = frozenset()
    ) -> tuple[list[str], list[tuple[str, str]]]:
        """Return the names, and ``(path, reason)`` for each cause of a doubtful list."""
        if source.all_names is not None and source.all_is_static:
            return source.all_names, []
        seen |= {source.path}
        names = list(source.all_names or [])
        reasons: list[tuple[str, str]] = []
        if not source.all_is_static:
            reasons.append((source.path, "`__all__` is computed at run time"))
        elif "__getattr__" in source.bindings:
            reasons.append((source.path, "`__getattr__` may provide more names"))
        for name, bindings in source.bindings.items():
            if not name.startswith("_") and any(self._is_public(source, b) for b in bindings):
                names.append(name)
        for star in source.stars:
            target = next(self._sources(star.module), None) if star.module else None
            if target is None:
                reasons.append((source.path, f"`{star.text}` cannot be expanded"))
            elif target.path not in seen:
                inner, inner_reasons = self._public_names(target, seen)
                names.extend(inner)
                reasons.extend(inner_reasons)
        return list(dict.fromkeys(names)), list(dict.fromkeys(reasons))

    def _is_public(self, source: Source, binding: Definition | Import) -> bool:
        if isinstance(binding, Definition) or binding.explicit:
            return True
        # In a stub, a plain import is private to the stub (PEP 484).
        return not source.is_stub and self._is_local(binding)

    def _lookup(self, module: str, parts: tuple[str, ...]) -> list[Match]:
        """Definitions of the public path ``module.parts``, following re-exports."""
        name, *rest = parts
        # Ask each file, so that both the implementation and the stub are reported.
        targets = [
            self._resolve_in(source, name, frozenset({(module, name)}))
            for source in self._sources(module)
        ]
        if not any(target.is_found for target in targets):
            targets = [self.resolve(module, name)]
        found: list[Match] = []
        for target in targets:
            if target.kind == "module" and rest:
                owner = self._module_names.get(target.path)
                if owner is not None:
                    found.extend(self._lookup(owner, tuple(rest)))
            elif target.definition is not None:
                qualname = (target.definition.name, *rest)
                for source in self._sources(self._module_names[target.path]):
                    found.extend(m for m in _iter_matches(source) if m.qualname == qualname)
        return list(dict.fromkeys(found))

    def _may_contain(self, path: str, name: str) -> bool:
        # The bytes of other names depend on the file's encoding.
        if not name.isascii():
            return True
        try:
            return name.encode("ascii") in (self.tree_root / path).read_bytes()
        except OSError:
            return True  # let parse() record the failure

    def find(self, parts: tuple[str, ...]) -> list[Match]:
        """Find definitions by public path, then by the end of their full name."""
        for end in range(len(parts) - 1, 0, -1):
            module = ".".join(parts[:end])
            if self._has_module(module):
                found = self._lookup(module, parts[end:])
                if found:
                    return found
        found = []
        for path, module in self._module_names.items():
            source = self.parse(path, module) if self._may_contain(path, parts[-1]) else None
            if source is None:
                continue
            for match in _iter_matches(source):
                if (*module.split("."), *match.qualname)[-len(parts) :] == parts:
                    found.append(match)
        if found:
            return found
        # A name that exists only as a re-export under another name.
        for root in self.roots:
            found.extend(self._lookup(_module_name(root), parts))
        return found

    def _enclosing_class(self, source: Source, match: Match) -> Match | None:
        line = match.definition.line
        for outer in _iter_matches(source):
            if (
                outer.qualname == match.qualname[:-1]
                and isinstance(outer.definition.node, ast.ClassDef)
                and outer.definition.line <= line <= outer.definition.end_line
            ):
                return outer
        return None

    def _resolve_base_name(self, source: Source, child: Match, name: str, mode: str) -> Target:
        """What ``name`` means where the bases of ``child`` are written."""
        seen = frozenset({(source.module, name)})
        bindings = _bound_before(source, name, child.definition)
        target = self._resolve_in(replace(source, bindings={name: bindings}), name, seen, mode)
        if target.kind != "unresolved":
            return target
        submodule = f"{source.module}.{name}"
        if source.is_package and self._has_module(submodule):
            return self._module_target(submodule)
        if not bindings and hasattr(builtins, name):
            return Target("external", origin=f"builtins.{name}")
        return target

    def _resolve_base(self, child: Match, node: ast.expr, mode: str) -> Match | OutsideBase:
        text = " ".join(ast.unparse(node).split())
        unknown = OutsideBase(text, child.path, is_known=False)
        names = _dotted(node)
        source = self.parse(child.path, child.module)
        if names is None or source is None:
            return unknown
        name, *rest = names

        local: list[Definition | Import] = []
        outer = self._enclosing_class(source, child) if len(child.qualname) > 1 else None
        if outer is not None and isinstance(outer.definition.node, ast.ClassDef):
            # The names of the class around it come before those of the module.
            body = _class_body(source, outer.definition.node)
            local = _in_force(_bound_before(body, name, child.definition))
        if outer is not None and local and isinstance(local[0], Definition):
            if rest or local[0].kind != "class":
                return unknown
            return Match(child.path, child.module, (*outer.qualname, name), local[0])
        if local and isinstance(local[0], Import):
            target = self._resolve_import(local[0], frozenset(), mode)
        else:
            target = self._resolve_base_name(source, child, name, mode)

        while target.kind == "module" and rest:
            module = self._module_names.get(target.path) or self._directory_names.get(target.path)
            if module is None:
                return unknown
            target = self.resolve(module, rest.pop(0), mode=mode)
        if target.kind == "external" and target.origin:
            full_name = ".".join((target.origin, *rest))
            return OutsideBase(full_name, "", full_name.partition(".")[0] in _KNOWN_MODULES)
        definition = target.definition
        if definition is None or definition.kind != "class" or rest:
            return unknown
        return Match(target.path, self._module_names[target.path], (definition.name,), definition)

    def resolution_order(
        self, cls: Match, mode: str | None = None, active: frozenset[Match] = frozenset()
    ) -> _Order:
        """``cls`` and its base classes in the order in which Python looks up a member."""
        node = cls.definition.node
        if not isinstance(node, ast.ClassDef):
            return [cls]
        # Keep to the kind of file that the search started from.
        mode = mode or (_BASE_PYI if cls.path.endswith(".pyi") else _BASE_PY)
        key = (cls, mode)
        if key in self._orders:
            return self._orders[key]
        active |= {cls}
        orders: list[_Order] = []
        for expression in node.bases:
            base = self._resolve_base(cls, expression, mode)
            if isinstance(base, OutsideBase):
                if base.text != "builtins.object":  # always last
                    orders.append([base])
            elif base not in active:  # a cycle cannot be real; do not follow it
                orders.append(self.resolution_order(base, mode, active))
        # Python drops ``Generic[T]`` when a later base is generic already.
        orders = [
            order
            for i, order in enumerate(orders)
            if not (
                isinstance(order[0], OutsideBase)
                and order[0].text in ("typing.Generic", "typing_extensions.Generic")
                and any(order[0] in later for later in orders[i + 1 :])
            )
        ]
        merged = _merge_orders([*orders, [order[0] for order in orders]])
        if merged is None:
            merged = list(dict.fromkeys(entry for order in orders for entry in order))
        self._orders[key] = [cls, *merged]
        return self._orders[key]

    def _own_members(self, cls: Match) -> dict[str, Member]:
        """The members in the body of ``cls`` itself."""
        if cls not in self._bodies:
            members: dict[str, Member] = {}
            source = self.parse(cls.path, cls.module)
            node = cls.definition.node
            if source is not None and isinstance(node, ast.ClassDef):
                for name, bindings in _class_body(source, node).bindings.items():
                    definitions = tuple(b for b in bindings if isinstance(b, Definition))
                    if definitions:
                        members[name] = Member(name, cls, definitions)
            self._bodies[cls] = members
        return self._bodies[cls]

    def members(self, cls: Match) -> dict[str, Member]:
        """The members of ``cls`` that are not private, including the inherited ones."""
        found: dict[str, Member] = {}
        for entry in self.resolution_order(cls):
            if isinstance(entry, Match):
                for name, member in self._own_members(entry).items():
                    if not _is_private(name):
                        found.setdefault(name, member)
        return found

    def outside_bases(self, cls: Match) -> list[str]:
        """The base classes that could not be followed, except those of the standard library."""
        return [
            entry.text
            for entry in self.resolution_order(cls)
            if isinstance(entry, OutsideBase) and not entry.is_known
        ]

    def class_of(self, target: Target) -> Match | None:
        """The class that a public name refers to; None if it is something else."""
        definition = target.definition
        if definition is None or definition.kind != "class":
            return None
        return Match(target.path, self._module_names[target.path], (definition.name,), definition)

    def find_inherited(self, parts: tuple[str, ...]) -> list[Inherited]:
        """For ``Child.member``: the first base class of each ``Child`` that defines it."""
        found: list[Inherited] = []
        for child in self.find(parts[:-1]) if len(parts) > 1 else []:
            skipped: list[OutsideBase] = []
            for entry in self.resolution_order(child)[1:]:
                if isinstance(entry, OutsideBase):
                    if not entry.is_known:
                        skipped.append(entry)
                elif member := self._own_members(entry).get(parts[-1]):
                    qualname = (*entry.qualname, member.name)
                    matches = [
                        Match(entry.path, entry.module, qualname, definition)
                        for definition in member.definitions
                    ]
                    found.append(Inherited(child, entry, matches, skipped))
                    break
        return found

    def describe(self, target: Target) -> str:
        """What the name is, uncut and without its location, to compare two versions."""
        source = self._parsed.get(target.path)
        if target.definition is not None and source is not None:
            # Every definition: an overload can change while the first one stays.
            bindings = source.bindings[target.definition.name]
            return "; ".join(b.signature() for b in bindings if isinstance(b, Definition))
        return f"external, {target.detail}" if target.kind == "external" else target.kind

    def surface(self, root: Root) -> Surface:
        module = _module_name(root)
        entry = root.entry.relative_to(self.tree_root).as_posix()
        # Start from the root's own file: ``demo`` and ``demo-stubs`` share a module name.
        source = self.parse(entry, module) or next(self._sources(module), None)
        if source is None:
            return Surface(root, entry, False, [], [(entry, "could not be parsed")])
        names, reasons = self._public_names(source)
        public: list[PublicName] = []
        for name in names:
            target = self._resolve_in(source, name, frozenset({(module, name)}))
            if not target.is_found:
                other = self.resolve(module, name)
                target = other if other.is_found or target.kind == "unresolved" else target
            public.append(PublicName(name, target))
        from_all = source.all_names is not None and source.all_is_static
        return Surface(root, source.path, from_all, public, reasons)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: max(limit - 3, 0)]}..."


def _fit_signature(definition: Definition, room: int, *, scope: str = "", tail: str = "") -> str:
    """The signature and ``tail`` in ``room`` characters; only the signature is cut."""
    signature = definition.signature(scope=scope)
    if len(signature) > room - len(tail) and definition.kind == "function":
        # Long annotations would push out the parameter names.
        tail = f" (annotations omitted){tail}"
        signature = definition.signature(annotations=False, scope=scope)
    return f"{_clip(signature, room - len(tail))}{tail}"


def format_name(item: PublicName, *, prefix: str = "") -> str:
    """One line per name. The location is never cut; the signature is."""
    target = item.target
    head = f"- {item.name}: "
    if target.kind == "external":
        return _clip(f"{head}external, {target.detail}", SURFACE_LINE_LIMIT)
    if target.kind == "module":
        return f"{head}{prefix}{target.path} module"
    if target.kind == "compiled":
        return f"{head}{prefix}{target.path} compiled, no source"
    definition = target.definition
    if definition is None:
        return f"{head}definition not found"
    head += f"{prefix}{target.path}:{definition.line}-{definition.end_line} "
    tail = f" ({target.count} definitions)" if target.count > 1 else ""
    return f"{head}{_fit_signature(definition, SURFACE_LINE_LIMIT - len(head), tail=tail)}"


def format_surface(tree_root: Path, roots: list[Root], *, prefix: str = "") -> list[str]:
    """Lines of the ``Public surface`` section."""
    if not roots:
        return ["- (none)"]
    tree = SourceTree(tree_root)
    lines: list[str] = []
    for root in roots[:SURFACE_ROOT_LIMIT]:
        surface = tree.surface(root)
        basis = "`__all__`" if surface.from_all else "definitions and re-exports"
        if lines:
            lines.append("")
        lines.append(f"### {root.name}")
        lines.append("")
        lines.append(f"- Entry: {prefix}{surface.path}")
        lines.append(f"- Names: {len(surface.names)} (from {basis})")
        lines.extend(f"- Partial: {prefix}{path}: {reason}" for path, reason in surface.partial)
        lines.append("")
        lines.extend(
            format_name(item, prefix=prefix) for item in surface.names[:SURFACE_NAME_LIMIT]
        )
        if len(surface.names) > SURFACE_NAME_LIMIT:
            lines.append(
                f"- (truncated: showing {SURFACE_NAME_LIMIT} of {len(surface.names)} names)"
            )
        if not surface.names:
            lines.append("- (none)")
    if len(roots) > SURFACE_ROOT_LIMIT:
        lines.extend(["", f"- (truncated: showing {SURFACE_ROOT_LIMIT} of {len(roots)} packages)"])
    if tree.failures:
        lines.append("")
        lines.extend(
            f"- Not parsed: {prefix}{path} ({error})"
            for path, error in sorted(tree.failures.items())
        )
    return lines


@dataclass(frozen=True)
class SymbolSearch:
    """Lines for stdout, and notes about them for stderr."""

    lines: list[str]
    notes: list[str]


def parse_symbol(symbol: str) -> tuple[str, ...] | None:
    """Split a dotted name; None if it is not one."""
    # Python compares identifiers in this form.
    parts = tuple(unicodedata.normalize("NFKC", symbol).split("."))
    return parts if all(part.isidentifier() for part in parts) else None


def _is_private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _is_outside_roots(module: str, roots: list[Root]) -> bool:
    return not any(f"{module}.".startswith(f"{_module_name(root)}.") for root in roots)


def _match_order(match: Match, tree: SourceTree) -> tuple[int, str, int]:
    """Public names, then private ones, then tests and what an sdist does not install."""
    if collapsible_test_dir(tuple(match.path.split("/")), tree.roots) is not None or (
        tree.is_sdist and _is_outside_roots(match.module, tree.roots)
    ):
        rank = 2
    else:
        rank = int(any(_is_private(n) for n in (*match.module.split("."), *match.qualname)))
    return rank, match.path, match.definition.line


def _location(match: Match, prefix: str) -> str:
    return f"{prefix}{match.path}:{match.definition.line}-{match.definition.end_line}"


def _owner_notes(tree: SourceTree, parts: tuple[str, ...], prefix: str) -> list[str]:
    """Where the class of a missing member is; the member may be inherited."""
    notes: list[str] = []
    for match in tree.find(parts[:-1]) if len(parts) > 1 else []:
        node = match.definition.node
        if isinstance(node, ast.ClassDef):
            bases = ", ".join(" ".join(ast.unparse(base).split()) for base in node.bases)
            name = ".".join(match.qualname)
            notes.append(f"class {name}: {_location(match, prefix)} (bases: {bases or 'none'})")
    return notes[:SYMBOL_MATCH_LIMIT]


def _inherited_notes(items: list[Inherited], name: str) -> list[str]:
    notes: list[str] = []
    for item in items:
        child, owner = item.child.full_name, item.owner.full_name
        notes.append(f"{child} inherits {name} from {owner}")
        if item.skipped:
            bases = ", ".join(base.text for base in item.skipped)
            notes.append(
                f"{child} may get {name} from a base class that comes earlier "
                f"and could not be followed: {bases}"
            )
    notes = list(dict.fromkeys(notes))  # the implementation and the stub say the same
    if len(notes) > SYMBOL_MATCH_LIMIT:
        more = len(notes) - SYMBOL_MATCH_LIMIT
        notes = [*notes[:SYMBOL_MATCH_LIMIT], f"{more} more notes on inheritance not shown"]
    return notes


@contextmanager
def gc_paused() -> Iterator[None]:
    """Parsing many files creates millions of live objects; rescanning them takes 40% of the time."""
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


@gc_paused()
def search_symbol(tree_root: Path, parts: tuple[str, ...], *, prefix: str = "") -> SymbolSearch:
    tree = SourceTree(tree_root)
    found = tree.find(parts)
    inherited = tree.find_inherited(parts) if not found else []
    if inherited:
        found = list(dict.fromkeys(match for item in inherited for match in item.matches))
    matches = sorted(found, key=lambda match: _match_order(match, tree))
    lines = []
    for match in matches[:SYMBOL_MATCH_LIMIT]:
        scope = "".join(f"{name}." for name in match.qualname[:-1])
        signature = _fit_signature(match.definition, SYMBOL_SIGNATURE_LIMIT, scope=scope)
        lines.append(f"{_location(match, prefix)}: {signature}")
    notes = _inherited_notes(inherited, parts[-1])
    if not matches:
        notes.append(f"symbol not found: {'.'.join(parts)}")
        notes.extend(_owner_notes(tree, parts, prefix))
    if len(matches) > SYMBOL_MATCH_LIMIT:
        notes.append(f"{len(matches) - SYMBOL_MATCH_LIMIT} more matches not shown")
    if tree.failures:
        notes.append(f"{len(tree.failures)} files could not be parsed and were skipped")
    return SymbolSearch(lines, notes)
