"""Let `python3 -m unittest` run test files that hold plain `test_*` functions.

unittest collects only TestCase classes and skips plain functions without a word. A test file with
plain functions ends with `load_tests = plain_tests(globals())`. pytest does not need that line.
"""
import functools
import inspect
import tempfile
import unittest
from pathlib import Path


def _with_tmp_path(func):
    """Give the function a new empty folder, as pytest does for an argument named tmp_path."""
    @functools.wraps(func)
    def run():
        with tempfile.TemporaryDirectory() as tmp:
            func(Path(tmp))
    return run


def plain_tests(names):
    """A `load_tests` hook that adds each plain test function of one file to its TestCase classes."""
    def load_tests(loader, tests, pattern):
        for name, func in list(names.items()):
            if not name.startswith("test_") or not inspect.isfunction(func):
                continue
            if (inspect.iscoroutinefunction(func) or inspect.isgeneratorfunction(func)
                    or inspect.isasyncgenfunction(func)):
                raise TypeError(name + ": a call would not run the body; use a normal function")
            args = list(inspect.signature(func).parameters)
            if args not in ([], ["tmp_path"]):
                raise TypeError(name + ": unittest cannot fill the arguments " + ", ".join(args))
            tests.addTest(unittest.FunctionTestCase(_with_tmp_path(func) if args else func))
        return tests
    return load_tests
