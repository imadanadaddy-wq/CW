"""lua/farm_worker.lua and lua/farm_tower.lua are generated from lua/farm_controller.lua (lua/make_roles.py).
Run: python3 tests/farm/test_roles.py   (needs `pip install lupa` for the syntax check)"""
import os, sys, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "lua"))
import make_roles

read = lambda n: open(os.path.join(ROOT, "lua", n), encoding="utf-8").read()


class Roles(unittest.TestCase):
    def test_files_are_up_to_date(self):
        src = read("farm_controller.lua")
        for role in ("worker", "tower"):
            self.assertEqual(read(f"farm_{role}.lua"), make_roles.build(role, src), f"farm_{role}.lua is out of date: run python3 lua/make_roles.py")

    def test_role_is_fixed_and_everything_else_is_the_same(self):
        src = read("farm_controller.lua").splitlines()
        for role, other in (("worker", "tower"), ("tower", "worker")):
            text = read(f"farm_{role}.lua")
            self.assertEqual(text.count('local ROLE          = "' + role + '"'), 1)
            self.assertNotIn('local ROLE          = "' + other + '"', text)
            self.assertNotIn("Set \"tower\" on the tower's script only", text)
            gen = text.splitlines()
            extra = [l for l in gen if l not in src]
            self.assertEqual(len(extra), 5, extra)                  # name, description, the generated note, the PC_ID line, the ROLE line
            self.assertGreaterEqual(len(gen), len(src) - 3)

    def test_both_files_keep_the_placeholders_and_compile(self):
        for role in ("worker", "tower"):
            text = read(f"farm_{role}.lua")
            self.assertIn('local TOKEN         = "PASTE_PROXYCHECK_TOKEN"', text)
            self.assertIn("local PC_ID         = " + ("-1" if role == "worker" else "1") + " ", text)
            self.assertTrue(text.startswith("plugin = {"))
            try:
                from lupa.lua51 import LuaRuntime
            except ImportError:
                continue
            ok, err = LuaRuntime(unpack_returned_tuples=True).eval("function(s) local f, e = loadstring(s, 'x') return f ~= nil, e end")(text)
            self.assertTrue(ok, err)


if __name__ == "__main__":
    unittest.main()
