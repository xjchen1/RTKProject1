import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ProjectDependencyTests(unittest.TestCase):
    def test_declares_report_runtime_dependencies(self):
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        project_section = re.search(r"^\[project\]\s*(.*?)(?=^\[|\Z)", pyproject, flags=re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(project_section, "pyproject.toml is missing [project]")
        dependencies = re.search(r"dependencies\s*=\s*\[(.*?)\]", project_section.group(1), flags=re.DOTALL)
        self.assertIsNotNone(dependencies, "pyproject.toml is missing project.dependencies")
        dependency_names = {
            re.split(r"[ <>=!~;\[]", requirement, maxsplit=1)[0]
            .lower()
            .replace("_", "-")
            .replace(".", "-")
            for requirement in re.findall(r'["\']([^"\']+)["\']', dependencies.group(1))
        }

        required = {"georinex", "python-docx", "pyproj"}
        self.assertTrue(
            required.issubset(dependency_names),
            f"missing report runtime dependencies: {sorted(required - dependency_names)}",
        )


if __name__ == "__main__":
    unittest.main()
