"""The image must hold every module the server imports: the Dockerfile copies files by name, so a new module that is not
named there starts fine here and crashes on deploy (ModuleNotFoundError). Run: python3 tests/farm/test_docker.py"""
import ast, os, re, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def local_imports(name, seen):
    """Root-level modules reached from <name>.py (followed through their own imports)."""
    if name in seen:
        return seen
    seen.add(name)
    with open(os.path.join(ROOT, name + ".py"), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
        for mod in mods:
            top = mod.split(".")[0]
            if os.path.isfile(os.path.join(ROOT, top + ".py")):
                local_imports(top, seen)
    return seen


class Image(unittest.TestCase):
    def test_every_imported_module_and_served_file_is_copied(self):
        with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as handle:
            copied = set(re.search(r"^COPY (.+) \./$", handle.read(), re.M).group(1).split())
        need = {m + ".py" for m in local_imports("server", set())}
        self.assertEqual(need - copied, set(), "modules the server imports but the Dockerfile does not copy")
        self.assertTrue({"index.html", "server.py"} <= copied)
        import sys
        sys.path.insert(0, ROOT)
        from server import STATIC_IMAGES
        images = {name for name, _ in STATIC_IMAGES.values()}
        self.assertEqual(images - copied, set(), "images the server serves but the Dockerfile does not copy")
        self.assertEqual({n for n in images if not os.path.isfile(os.path.join(ROOT, n))}, set(), "images the server names that are not in the repo")


if __name__ == "__main__":
    unittest.main()
