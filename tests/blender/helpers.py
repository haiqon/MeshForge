"""Shared helpers for in-Blender tests."""
from meshforge.core import executor


def run(op, **params):
    r = executor.execute(op, params)
    assert r["status"] == "ok", f"{op} -> {r}"
    return r["result"]


def run_fail(op, **params):
    r = executor.execute(op, params)
    assert r["status"] != "ok", f"{op} unexpectedly succeeded: {r}"
    return r


def approx(a, b, tol=1e-4):
    if isinstance(a, (list, tuple)):
        assert len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b)), f"{a} != {b} (tol {tol})"
    else:
        assert abs(a - b) <= tol, f"{a} != {b} (tol {tol})"
