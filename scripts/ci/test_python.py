"""Автономные тесты ML и инфраструктуры без импорта MCP SDK."""
import unittest
from pathlib import Path


def main():
    root = Path("tests")
    loader = unittest.TestLoader()
    patterns = sorted({path.name for path in root.rglob("test*.py")
                       if not path.name.startswith("test_mcp_")})
    suite = unittest.TestSuite(loader.discover(str(root), pattern=pattern) for pattern in patterns)
    if not suite.countTestCases():
        raise SystemExit("Автономные тесты ML и инфраструктуры не найдены")
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
