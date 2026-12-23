"""Check the published guides against the tools and language registry they describe."""

import re
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "scripts"))

from dubbing import SCRIPTS
from dubbing.languages import LANGUAGES, PAIRS

ROOT = SCRIPTS.parent
DOCS = ROOT / "docs"
PAGES = [ROOT / "README.md", ROOT / "AGENTS.md", SCRIPTS / "README.md", *DOCS.rglob("*.md")]


def prose(path):
    """Exclude fenced examples from heading and link discovery."""
    return re.sub(r"^```.*?^```[ \t]*$", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)


def anchors(text):
    """GitHub heading slugs and explicit anchors used by the research notes."""
    result = set(re.findall(r'<a id="([^"]+)"', text))
    for heading in re.findall(r"^#{1,6} +(.+)$", text, re.M):
        heading = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", heading)
        slug = re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
        result.add(slug)
    return result


class DocumentationTests(unittest.TestCase):
    def test_local_links_and_sections(self):
        texts = {page: prose(page) for page in PAGES}
        sections = {page: anchors(text) for page, text in texts.items()}
        for page, text in texts.items():
            for link in re.findall(r"\]\(([^()\s]+)\)", text):
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                target = (page.parent / unquote(url.path)).resolve() if url.path else page
                with self.subTest(page=page.relative_to(ROOT), link=link):
                    self.assertTrue(target.exists(), f"Missing {target}")
                    if url.fragment:
                        self.assertIn(unquote(url.fragment), sections[target])

    def test_command_reference_matches_entry_points(self):
        catalog = prose(DOCS / "reference/commands.md")
        commands = re.findall(r"^\| (`.+?`) \|", catalog, re.M)
        names = set(re.findall(r"`(?:scripts/)?(\w+\.(?:py|sh))\b", "\n".join(commands)))
        self.assertEqual(names, {p.name for p in SCRIPTS.iterdir() if p.suffix in (".py", ".sh")})

        for script in sorted(SCRIPTS.glob("*.py")):
            if script.name == "setup.py":
                continue
            with self.subTest(script=script.name):
                actions = runpy.run_path(str(script)).get("COMMANDS")
                if actions is None:
                    # The job, rendering and backend parsers expose their choices directly.
                    help_text = subprocess.check_output(
                        [sys.executable, str(script), "--help"], encoding="utf-8", timeout=30
                    )
                    choices = re.search(r"\{([\w,]+)\}", help_text)
                    self.assertIsNotNone(choices)
                    actions = choices[1].split(",")
                rows = re.findall(rf"^\| `scripts/{re.escape(script.name)} ([\w|\\]+)", catalog, re.M)
                self.assertCountEqual([verb for row in rows for verb in row.split(r"\|")], actions)

    def test_workflow_examples_including_code_blocks_and_diagram(self):
        workflows = {
            name: runpy.run_path(str(SCRIPTS / name))["COMMANDS"]
            for name in ("audio.py", "cast.py", "cloud.py", "media.py", "qa.py")
        }
        for page in [*PAGES, DOCS / "process.jg"]:
            text = page.read_text(encoding="utf-8")
            for name in set(re.findall(r"\bscripts[/\\](\w+\.(?:py|sh))\b", text)):
                with self.subTest(page=page.relative_to(ROOT), script=name):
                    self.assertTrue((SCRIPTS / name).is_file())
            for name, action in set(re.findall(r"\b(\w+\.py)[ \t]+(\w+)", text)):
                if name in workflows:
                    with self.subTest(page=page.relative_to(ROOT), script=name, action=action):
                        self.assertIn(action, workflows[name])

    def test_language_guides_and_pair_defaults(self):
        directory = DOCS / "languages"
        self.assertEqual({p.stem for p in directory.glob("*.md")} - {"README"}, set(LANGUAGES))
        guide = prose(directory / "README.md")
        for code in LANGUAGES:
            self.assertIn(f"]({code}.md)", guide)
        rows = re.findall(r"^\| `(\w+)` \| `(\w+)` \| [^|]+ \| (yes|no) \|", guide, re.M)
        expected = [(src, tgt, "yes" if opts["line_ref"] else "no") for (src, tgt), opts in PAIRS.items()]
        self.assertCountEqual(rows, expected)

    def test_research_index_lists_each_finding_once(self):
        directory = DOCS / "research"
        index = prose(directory / "README.md")
        links = re.findall(r"\]\(([\w-]+\.md)#finding-(\d+)\)", index)
        findings = [
            (path.name, number)
            for path in directory.glob("*.md")
            for number in re.findall(r'<a id="finding-(\d+)">', prose(path))
        ]
        self.assertTrue(findings)
        self.assertEqual(len(findings), len({number for _, number in findings}))
        self.assertCountEqual(links, findings)
