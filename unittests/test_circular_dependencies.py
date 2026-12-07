"""Detect circular imports between bCNC modules.

bCNC is not a package: bCNC/ and bCNC/lib/ are put on sys.path and modules
import each other by bare name (``import tkExtra``, ``from CNC import ...``).
Imports are therefore resolved the same way Python would at runtime: the
importing file's own directory first, then bCNC/, then bCNC/lib/.

Imports inside functions count too. Code under ``if __name__ == "__main__":``
does not, it only runs when the module is executed as a script.
"""

import ast
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "bCNC"))
SEARCH_PATH = [ROOT, os.path.join(ROOT, "lib")]

# Known cycles, to be fixed later. Each entry is a set of paths relative to
# bCNC/ forming one strongly connected component.
KNOWN_CYCLES = [
    {"lib/bFileDialog.py", "lib/tkExtra.py"},
]


def _is_main_guard(node):
    return (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    )


def _imports(body):
    """Yield import nodes, skipping ``if __name__ == "__main__"`` blocks."""
    for node in body:
        if _is_main_guard(node):
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                yield from _imports([child])


def _resolve(name, from_dir, files):
    for d in [from_dir] + SEARCH_PATH:
        base = os.path.join(d, *name.split("."))
        for cand in (base + ".py", os.path.join(base, "__init__.py")):
            if cand in files:
                return cand
    return None


def build_graph():
    files = {
        os.path.join(r, f)
        for r, _, fs in os.walk(ROOT)
        for f in fs
        if f.endswith(".py")
    }
    graph = {}
    for path in files:
        from_dir = os.path.dirname(path)
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        deps = set()
        for node in _imports(tree.body):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif node.level:
                # Relative import: resolve against the package directory
                pkg_dir = from_dir
                for _ in range(node.level - 1):
                    pkg_dir = os.path.dirname(pkg_dir)
                names = []
                if node.module:
                    names.append(node.module)
                else:
                    names.extend(a.name for a in node.names)
                for nm in names:
                    target = _resolve(nm, pkg_dir, files)
                    if target and target != path:
                        deps.add(target)
                continue
            else:
                names = [node.module]
                # "from pkg import mod" may import a submodule
                names += [f"{node.module}.{a.name}" for a in node.names]
            for nm in names:
                target = _resolve(nm, from_dir, files)
                if target and target != path:
                    deps.add(target)
        graph[path] = deps
    return graph


def find_cycles(graph):
    """Return strongly connected components with more than one module."""
    index, low, stack, on_stack, sccs = {}, {}, [], set(), []
    counter = [0]

    def visit(v):
        # Iterative Tarjan, the import graph can be deep
        work = [(v, iter(graph[v]))]
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        while work:
            node, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(graph[w])))
                    break
                if w in on_stack:
                    low[node] = min(low[node], index[w])
            else:
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
                if low[node] == index[node]:
                    scc = set()
                    while True:
                        w = stack.pop()
                        on_stack.discard(w)
                        scc.add(w)
                        if w == node:
                            break
                    if len(scc) > 1:
                        sccs.append({os.path.relpath(p, ROOT).replace(os.sep, "/")
                                     for p in scc})

    for v in graph:
        if v not in index:
            visit(v)
    return sccs


class TestCircularDependencies(unittest.TestCase):
    def test_no_circular_dependencies(self):
        cycles = find_cycles(build_graph())
        new = [sorted(c) for c in cycles if c not in KNOWN_CYCLES]
        self.assertEqual(new, [], "Circular imports found (bCNC/ relative)")

    def test_known_cycles_still_exist(self):
        """Remove entries from KNOWN_CYCLES once they are fixed."""
        cycles = find_cycles(build_graph())
        for known in KNOWN_CYCLES:
            self.assertIn(known, cycles,
                          f"{sorted(known)} is no longer a cycle, "
                          "remove it from KNOWN_CYCLES")


if __name__ == "__main__":
    unittest.main()
