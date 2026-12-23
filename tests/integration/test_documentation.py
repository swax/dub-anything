"""Check the published guides against the tools and language registry they describe."""

import re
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
        pages = [ROOT / "README.md", ROOT / "AGENTS.md", SCRIPTS / "README.md", *DOCS.rglob("*.md")]
        texts = {page: prose(page) for page in pages}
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

        help_text = subprocess.check_output(
            [sys.executable, str(SCRIPTS / "dub_anything.py"), "--help"], encoding="utf-8", timeout=30
        )
        subcommands = re.search(r"\{([\w,]+)\}", help_text)
        self.assertIsNotNone(subcommands)
        documented = re.findall(r"^\| `scripts/dub_anything\.py (\w+)", catalog, re.M)
        self.assertCountEqual(documented, subcommands[1].split(","))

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
