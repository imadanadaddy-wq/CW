"""Builds lua/farm_worker.lua and lua/farm_tower.lua from lua/farm_controller.lua (the one source).
Only three things differ: the plugin name / description, the fixed ROLE line, and a note that the file is generated.
Edit farm_controller.lua, then run:  python3 lua/make_roles.py     (tests/farm/test_roles.py fails if the two files are out of date)"""
import os, re

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "farm_controller.lua")
ROLE_BLOCK = re.compile(r'local ROLE          = "worker".*?Set "tower" on the tower\'s script only\.\n', re.S)
NAMES = {
    "worker": ("Farm Worker", "Farm session: creates the character, levels, reports to the dashboard, follows its commands (gather, close, switch)."),
    "tower": ("Farm Tower", "Control tower: reads / edits Violet profiles for the dashboard, reports its position. It never follows close / switch / level commands."),
}
ROLE_LINE = {
    "worker": 'local ROLE          = "worker"                            -- FIXED in this file: a farm session. Follows the server\'s commands (level, gather, finish ...).\n',
    "tower": 'local ROLE          = "tower"                             -- FIXED in this file: the control tower. It NEVER follows finish / switch / level / rest / gather commands, so the server cannot close it.\n',
}


def build(role: str, text: str) -> str:
    assert ROLE_BLOCK.search(text), "the ROLE block of farm_controller.lua changed: update lua/make_roles.py"
    out = ROLE_BLOCK.sub(lambda m: ROLE_LINE[role], text, count=1)
    name, desc = NAMES[role]
    out = re.sub(r'name = "Farm Controller"', f'name = "{name}"', out, count=1)
    out = re.sub(r'description = "[^"]*"', f'description = "{desc}"', out, count=1)
    note = f"-- GENERATED from lua/farm_controller.lua by lua/make_roles.py ({role} file). Fill in TOKEN and PC_ID here; change anything else in farm_controller.lua, not here.\n"
    return out.replace("-- ============================ CONFIG ============================", note + "-- ============================ CONFIG ============================", 1)


def main() -> None:
    text = open(SRC, encoding="utf-8").read()
    for role in ("worker", "tower"):
        with open(os.path.join(HERE, f"farm_{role}.lua"), "w", encoding="utf-8", newline="") as f:
            f.write(build(role, text))
        print("wrote", f"farm_{role}.lua")


if __name__ == "__main__":
    main()
