#!/usr/bin/env python3
"""Check that tools/build_local.py configures CMake as `psxrecomp_cli.py rebuild` does.

DeadBallZone.exe builds through tools/build_local.py, which runs CMake itself (so
nothing stages overlay_toolchain/ and the build output streams). Its configure
arguments must stay those of the framework's `rebuild` for a release build without
PGO. Run this whenever the psxrecomp pin changes (tools/git-hooks/pre-commit does it
when a commit changes the gitlink):

  python3 -I tools/check_build_args.py            check (exit 0 = in step)
  python3 -I tools/check_build_args.py --accept   after reviewing a framework change

Two checks:
 1. Arguments. From psxrecomp_cli.py (read, not run): the strings `cmd_rebuild` adds
    (`cmake_extra`, and the `extra` of its non-PGO `_cmake_configure` call) and the
    ones `_cmake_configure` builds (generator, build type, PGO, compilers). Compared
    with build_local.configure_args(); paths are ignored, and EXTRA_CMAKE_ARGS (ours,
    with a reason each) is the only difference allowed.
 2. Fingerprint. A hash of those functions' code (and `_cmake_build`'s), recorded in
    tools/check_build_args.json with the pin it was reviewed at. Any change to them,
    even one the argument check cannot see (new environment, a new step), fails until
    someone reads it, updates build_local.py if needed, and runs --accept.

Standard library only.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "psxrecomp" / "psxrecomp_cli.py"
RECORD = Path(__file__).with_suffix(".json")
FUNCS = ("cmd_rebuild", "_cmake_configure", "_cmake_build")
PATH = "<path>"


def functions(tree):
    found = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in FUNCS}
    missing = [f for f in FUNCS if f not in found]
    if missing:
        raise SystemExit(f"check_build_args: {', '.join(missing)} not found in {CLI}: "
                         "the framework's rebuild changed shape; review it by hand")
    return found


def fingerprint(fn):
    body = fn.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
        body = body[1:]                                  # docstring changes don't count
    return hashlib.sha256("\n".join(ast.dump(n) for n in body).encode("utf-8")).hexdigest()


def render(node, names):
    """A string constant or f-string as text; f-string fields from names, else <path>."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = ""
        for v in node.values:
            if isinstance(v, ast.Constant):
                out += str(v.value)
            elif isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name):
                out += names.get(v.value.id, PATH)
            else:
                out += PATH
        return out
    return None


def strings_in(node, names):
    out = []
    for n in ast.walk(node):
        s = render(n, names)
        if s is not None:
            out.append(s)
    return out


def rebuild_args(found):
    """The configure arguments rebuild uses for a non-PGO release build."""
    args = []
    rb = found["cmd_rebuild"]
    for n in ast.walk(rb):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "cmake_extra"):
            args += strings_in(n.value, {})
    calls = [n for n in ast.walk(rb) if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "_cmake_configure"]
    plain = [c for c in calls if any(k.arg == "pgo" and isinstance(k.value, ast.Constant)
                                     and k.value.value == "" for k in c.keywords)]
    if len(plain) != 1:
        raise SystemExit("check_build_args: cmd_rebuild no longer has exactly one non-PGO "
                         "_cmake_configure(pgo=\"\") call; review it by hand")
    extra = next(k.value for k in plain[0].keywords if k.arg == "extra")
    args += strings_in(extra, {})
    # _cmake_configure: options it builds (pgo="" on this path). Only "-..." strings and
    # the generator name count; log and error texts are skipped.
    conf = strings_in(found["_cmake_configure"], {"pgo": ""})
    args += [s for s in conf if s.startswith("-D") or s in ("-G", "Ninja")]
    return args


def normalize(args):
    """{'-DNAME': value or <path>, '-G': 'Ninja'}; values that are paths become <path>."""
    out, it = {}, iter(args)
    for a in it:
        a = str(a)
        if a == "-G":
            out["-G"] = str(next(it, ""))
        elif a.startswith("-D") and "=" in a:
            k, v = a.split("=", 1)
            if k in ("-DCMAKE_MAKE_PROGRAM", "-DCMAKE_C_COMPILER", "-DCMAKE_CXX_COMPILER"):
                v = PATH
            out[k] = v
    return out


def ours():
    spec = importlib.util.spec_from_file_location("build_local", ROOT / "tools" / "build_local.py")
    bl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bl)
    tools = {k: Path("/pack/bin") / k for k in ("cmake", "ninja", "cc", "cxx")}
    return normalize(bl.configure_args(Path("/build"), tools, debug_tools=False)), \
        normalize(bl.EXTRA_CMAKE_ARGS)


def pin():
    try:
        for line in (ROOT / "framework_pins.txt").read_text(encoding="utf-8").splitlines():
            if line.startswith("psxrecomp="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept", action="store_true",
                    help="record the current framework code as reviewed (after the argument check passes)")
    a = ap.parse_args()
    found = functions(ast.parse(CLI.read_text(encoding="utf-8")))

    fw = normalize(rebuild_args(found))
    mine, allowed = ours()
    problems = []
    for k, v in fw.items():
        if k not in mine:
            problems.append(f"rebuild passes {k}={v}; build_local.py does not")
        elif mine[k] != v:
            problems.append(f"rebuild passes {k}={v}; build_local.py passes {k}={mine[k]}")
    for k, v in mine.items():
        if k not in fw and allowed.get(k) != v:
            problems.append(f"build_local.py passes {k}={v}; rebuild does not "
                            "(add it to EXTRA_CMAKE_ARGS with a reason if intended)")
    print("rebuild:      " + " ".join(f"{k}={v}" for k, v in sorted(fw.items())))
    print("build_local:  " + " ".join(f"{k}={v}" for k, v in sorted(mine.items())))

    prints = {f: fingerprint(found[f]) for f in FUNCS}
    try:
        rec = json.loads(RECORD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
    changed = [f for f in FUNCS if rec.get("functions", {}).get(f) != prints[f]]

    if problems:
        print("\nARGUMENTS DIFFER:\n  " + "\n  ".join(problems))
        print("Update REBUILD_CMAKE_ARGS / configure_args() in tools/build_local.py.")
        return 1
    if changed and not a.accept:
        print(f"\nFRAMEWORK CODE CHANGED since it was reviewed at psxrecomp {rec.get('psxrecomp', '?')} "
              f"(now {pin()}): {', '.join(changed)} in psxrecomp/psxrecomp_cli.py.")
        print("Read what changed (git -C psxrecomp diff <old pin> -- psxrecomp_cli.py), update "
              "tools/build_local.py if the build needs it, then run with --accept.")
        return 1
    if a.accept:
        RECORD.write_text(json.dumps({"psxrecomp": pin(), "functions": prints}, indent=1) + "\n",
                          encoding="utf-8", newline="\n")
        print(f"\nrecorded as reviewed at psxrecomp {pin()}: {RECORD.name}")
    else:
        print(f"\nOK: same arguments, framework code as reviewed at psxrecomp {rec.get('psxrecomp')}"
              + ("" if rec.get("psxrecomp") == pin() else f" (pin now {pin()}; unchanged code)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
