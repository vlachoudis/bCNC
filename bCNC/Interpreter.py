# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2026-2027 @harvie Tomas Mudrunka

"""The line language of bCNC: interpret() is the only parser/evaluator of the
lines of a program, preview included. See SCRIPTING.md.

A line asks for what it needs by its syntax, the caller says what it allows
(sandbox, python, commands); the line gets the lower of the two.
"""

import ast
import functools
import math
import os
import re

import rexx
from CNC import CNC, PARENPAT

AUXPAT = re.compile(r"^%%?(wait|msg|state)\b *(.*)$")
ASSIGNPAT = re.compile(r"^#\w+\s*=")
PARAMPAT = re.compile(r"([A-Za-z])\s*(-?#\w+)")  # X#1 = X[#1]
GCODEPAT = re.compile(r"[A-Za-z]\s*[-+]?[\d.\[]")
COMMENTPAT = re.compile(PARENPAT.pattern + r"|;.*")

# Lines acting at once, not part of a program: only alone in a submission
REALTIME = ("!", "~", "?")
IMMEDIATE = ("STOP", "PAUSE", "RESUME", "RESET", "SENDHEX", "RUN")

WAIT = object()  # action: feed nothing more until the controller is done


class Refused(Exception):
    """The line is not allowed where it comes from."""


# ----------------------------------------------------------------------------
# Sandbox: an AST whitelist, evaluated without builtins
# ----------------------------------------------------------------------------
def _pow(a, b):
    return math.pow(a, b)  # float: overflows instead of freezing (9**9**9)


FUNCS = {name: getattr(math, name) for name in (
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "floor",
    "ceil", "pi")}
FUNCS.update(abs=abs, round=round, min=min, max=max, int=int, float=float,
             pow=_pow, __builtins__={})

NODES = (
    ast.Module, ast.Expression, ast.Expr, ast.Assign, ast.AugAssign,
    ast.Name, ast.Load, ast.Store, ast.Constant, ast.Tuple, ast.Call,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod,
    ast.UAdd, ast.USub, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
)


class _PowToCall(ast.NodeTransformer):
    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.Pow):
            return ast.Call(ast.Name("pow", ast.Load()),
                            [node.left, node.right], [])
        return node


@functools.lru_cache(maxsize=4096)
def safeCompile(source, mode="exec", io=False):
    """Compile code of the sandbox, raise SyntaxError if not allowed.
    io: entry() and print() may be called, strings only as their
    arguments."""
    tree = _PowToCall().visit(ast.parse(source.strip(), "<sandbox>", mode))
    funcs = set(FUNCS) | ({"entry", "print"} if io else set())
    strings = set()
    for node in ast.walk(tree):
        if not isinstance(node, NODES):
            raise SyntaxError(f"not allowed: {type(node).__name__}")
        if isinstance(node, ast.Name) and (
                node.id.startswith("__")
                or (isinstance(node.ctx, ast.Store)
                    and not node.id.startswith("_"))):
            raise SyntaxError(f"not allowed: {node.id}")
        if isinstance(node, ast.Call):
            if (not isinstance(node.func, ast.Name)
                    or node.func.id not in funcs or node.keywords):
                raise SyntaxError("not allowed: call")
            if node.func.id in ("entry", "print"):
                strings.update(id(a) for a in node.args)
        if (isinstance(node, ast.Constant)
                and not isinstance(node.value, (int, float, type(None)))
                and id(node) not in strings):
            raise SyntaxError(f"not allowed: {node.value!r}")
    return compile(ast.fix_missing_locations(tree), "<sandbox>", mode)


def _io(app):
    def entry(prompt=""):
        value = app.entry(prompt, type_="float")
        if value is None:
            raise Refused("entry cancelled")
        return value

    def print_(*args):
        app.log.put((app.MSG_RECEIVE, " ".join(str(a) for a in args)))

    return dict(FUNCS, entry=entry, print=print_)


def evaluate(expr, scope=CNC.vars):
    """Value of an expression in the sandbox, e.g. typed in the DRO"""
    return eval(safeCompile(expr, "eval"), FUNCS, scope)


def _format(value):
    if isinstance(value, float):
        value = round(value, CNC.digits)
    return str(value)


# ----------------------------------------------------------------------------
# G-code line with [expr] and #var: the text to send
# ----------------------------------------------------------------------------
def _gcode(line, scope):
    if "[" not in line and "#" not in line:
        return COMMENTPAT.sub("", line).strip() or None
    line = PARAMPAT.sub(r"\1[\2]", line).replace("#", "_")
    out = []
    expr = ""
    depth = paren = 0  # [ ] of the expression, ( ) of a comment
    for ch in line:
        if depth:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            if depth:
                expr += {"[": "(", "]": ")"}.get(ch, ch)
                continue
            if scope is None:
                safeCompile(expr, "eval")
            else:
                out.append(_format(evaluate(expr, scope)))
            expr = ""
        elif paren:
            paren += {"(": 1, ")": -1}.get(ch, 0)
        elif ch == "(":
            paren = 1
        elif ch == ";":
            break
        elif ch == "[":
            depth = 1
        else:
            out.append(ch)
    if depth:
        raise SyntaxError("missing ]")
    return "".join(out).strip() or None


# ----------------------------------------------------------------------------
def interpret(line, scope=None, app=None, sandbox=False, python=False,
              commands=()):
    """Interpret one line of a program, the only place lines are evaluated.

    scope   variables: a mapping, written ones go to its first map (a
            ChainMap of the job/session layers and CNC.vars, read-only).
            None = check only: compile everything, run nothing.
    app     the application, for entry(), print(), %msg, %%, commands,
            %state (the query of app.mcontrol, returned as the line).
    sandbox %python lines allowed (always sandboxed)
    python  %%python lines allowed (full python)
    commands allowed command names (`in`), app.commands = all of them

    #x=, [expr], G-code, %wait, %msg, %state are always allowed.
    Return what to do: a str to send, WAIT, or None (done, or nothing).
    Raise Refused if the line is not allowed, other exceptions on errors.
    """
    line = line.strip()
    if not line or line in ("%", "%%"):
        return None
    if line[0] in "${@":  # raw: controller settings, JSON, ...
        return line
    word = line.split()[0].upper()
    if line in REALTIME or word in IMMEDIATE:
        raise Refused(_("must be sent alone"))

    pat = AUXPAT.match(line)
    if pat:
        if pat.group(1) == "wait":
            return WAIT
        if scope is not None and app is not None:
            if pat.group(1) == "state":  # sent as a line of the program
                return app.mcontrol.stateQuery()  # $G of GRBL, None if none
            app._msg = pat.group(2) or None
        return None

    if line[0] == "%":
        if line[1] == "%":
            if not python:
                raise Refused(_("%% python not allowed here"))
            code = compile(line[2:].replace("#", "_").strip(), "<%%>", "exec")
            namespace = {"app": app, "os": os, "system": app and app.system}
        else:
            if not sandbox:
                raise Refused(_("% python not allowed here"))
            code = safeCompile(line[1:].replace("#", "_"), io=True)
            namespace = _io(app) if scope is not None else None
        if scope is not None:
            exec(code, namespace, scope)
        return None

    if ASSIGNPAT.match(line):  # #x = expr
        line = COMMENTPAT.sub("", line).replace("#", "_")
        code = safeCompile(line.replace("[", "(").replace("]", ")"))
        if scope is not None:
            exec(code, FUNCS, scope)
        return None

    if commands and not GCODEPAT.match(PARAMPAT.sub(r"\1[\2]", line)):
        return _command(line, scope, app, commands)
    return _gcode(line, scope)


def _command(line, scope, app, commands):
    args = line.replace(",", " ").split()
    name = match(args[0].upper(), app.commands)
    if name in commands:
        if scope is not None:
            app.commands[name][0](app, args, line)
    elif commands is not app.commands:
        raise Refused(_("command not allowed here"))
    elif args[0].lower() in app.mcontrol.consoleCommands:
        if scope is not None:  # its replies are not oks: not a line sent
            app.serial_write(line + "\n")
    else:
        raise Refused(_("unknown command"))
    return None


def match(word, registry):
    """Name of the command word abbreviates, None if none."""
    if word in registry:
        return word
    for name, (_handler, minlen) in registry.items():
        if minlen is not None and rexx.abbrev(name, word, minlen):
            return name
    return None


def needsPython(lines):
    """The %% lines: the format marker of a file needing full python, a
    text scan (grep '^%%'), the code is not parsed."""
    lines = (line.strip() for line in lines if isinstance(line, str))
    return [line for line in lines if line.startswith("%%")
            and line != "%%" and not AUXPAT.match(line)]


def check(lines, app=None, **flags):
    """Lines refused under these flags of submit(), before anything runs.
    Returns a list of "line: reason", empty if the program can run."""
    errors = []
    for line in lines:
        if isinstance(line, str):
            try:
                interpret(line, None, app, **flags)
            except Exception as e:
                errors.append(f"{line.strip()}: {e}")
    return errors
