"""The README test command is plain unittest: every test must run there, with no extra package."""
import ast
import importlib
import unittest
from pathlib import Path

from plain_tests import plain_tests

HERE = Path(__file__).resolve().parent


def trees():
    return {p.stem: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(HERE.glob("test_*.py"))}


def ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from ids(item)
        else:
            yield item.id()


class ReadmeCommandTests(unittest.TestCase):
    def test_no_test_file_imports_pytest(self):
        for name, tree in trees().items():
            used = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    used.update(a.name.split(".")[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom):
                    used.add((node.module or "").split(".")[0])
            self.assertNotIn("pytest", used, name)

    def test_unittest_runs_every_plain_test_function(self):
        found = 0
        for name, tree in trees().items():
            plain = {n.name for n in tree.body
                     if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")}
            if not plain:
                continue
            found += len(plain)
            suite = unittest.TestLoader().loadTestsFromModule(importlib.import_module(name))
            self.assertEqual(plain - set(ids(suite)), set(), name + " needs load_tests")
        self.assertGreater(found, 0)


class PlainTestsTests(unittest.TestCase):
    def suite(self, **names):
        return plain_tests(names)(unittest.TestLoader(), unittest.TestSuite(), None)

    def test_functions_run_and_can_fail(self):
        folders = []

        def test_folder(tmp_path):
            folders.append(tmp_path)
            self.assertEqual(list(tmp_path.iterdir()), [])

        def test_bad():
            raise AssertionError("on purpose")
        result = unittest.TestResult()
        self.suite(test_folder=test_folder, test_bad=test_bad, helper=test_bad).run(result)
        self.assertEqual((result.testsRun, len(result.failures), len(result.errors)), (2, 1, 0))
        self.assertEqual(len(folders), 1)
        self.assertFalse(folders[0].exists())

    def test_unknown_argument_is_refused(self):
        def test_other(capsys):
            pass
        with self.assertRaisesRegex(TypeError, "capsys"):
            self.suite(test_other=test_other)

    def test_a_function_whose_body_would_not_run_is_refused(self):
        async def test_coroutine():
            raise AssertionError("never reached")

        def test_generator():
            yield
            raise AssertionError("never reached")

        async def test_async_generator():
            yield
        for func in (test_coroutine, test_generator, test_async_generator):
            with self.subTest(func.__name__), self.assertRaisesRegex(TypeError, "would not run"):
                self.suite(**{func.__name__: func})


if __name__ == "__main__":
    unittest.main()
