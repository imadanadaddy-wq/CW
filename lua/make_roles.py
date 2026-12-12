"""Builds lua/farm_worker.lua and lua/farm_tower.lua from lua/farm_controller.lua (the one source).
Only a few things differ: the plugin name / description, the fixed ROLE line, the PC_ID line and a note that the file is generated.
The worker file has no PC number to fill in (PC_ID = -1: the server works the PC out from the account's seat); the tower file keeps PC_ID for the
one main computer (1..999).
Edit farm_controller.lua, then run:  python3 lua/make_roles.py     (tests/farm/test_roles.py fails if the two files are out of date)"""
import os, re

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "farm_controller.lua")
ROLE_BLOCK = re.compile(r'local ROLE          = "worker".*?Set "tower" on the tower\'s script only\.\n', re.S)
NAMES = {
    "worker": ("Farm Worker", "Farm session (1 CAR = 1 character, 3 shifts): creates its one character, keeps leveling it, reports to the dashboard, closes when its shift ends."),
    "tower": ("Farm Tower", "Control tower: reads / edits Violet profiles for the dashboard and launches the shifts. It never follows close / switch / level commands."),
}
ROLE_LINE = {
    "worker": 'local ROLE          = "worker"                            -- FIXED in this file: a farm session. Follows the server\'s commands (level, rest, finish).\n',
    "tower": 'local ROLE          = "tower"                             -- FIXED in this file: the control tower. It NEVER follows finish / switch / level / rest commands, so the server cannot close it.\n',
}


PC_LINE = re.compile(r"local PC_ID         = 0 .*?\n.*?seat\n", re.S)
PC_LINES = {
    "worker": 'local PC_ID         = -1                                  -- FIXED in this file: no PC number to fill in, the server works the PC out from the account\'s seat (group)\n',
    "tower": 'local PC_ID         = 1                                   -- the PC number of the MAIN computer (1..999, not 0). One tower for all PCs. Same number as "PC" in the dashboard\'s profile creation.\n',
}


def build(role: str, text: str) -> str:
    assert ROLE_BLOCK.search(text), "the ROLE block of farm_controller.lua changed: update lua/make_roles.py"
    assert PC_LINE.search(text), "the PC_ID block of farm_controller.lua changed: update lua/make_roles.py"
    out = PC_LINE.sub(lambda m: PC_LINES[role], text, count=1)
    out = ROLE_BLOCK.sub(lambda m: ROLE_LINE[role], out, count=1)
    name, desc = NAMES[role]
    out = re.sub(r'name = "Farm Controller"', f'name = "{name}"', out, count=1)
    out = re.sub(r'description = "[^"]*"', f'description = "{desc}"', out, count=1)
    fill = {"worker": "Fill in TOKEN here (there is no PC number)", "tower": "Fill in TOKEN and PC_ID (the main computer's number) here"}[role]
    note = f"-- GENERATED from lua/farm_controller.lua by lua/make_roles.py ({role} file). {fill}; change anything else in farm_controller.lua, not here.\n"
    return out.replace("-- ============================ CONFIG ============================", note + "-- ============================ CONFIG ============================", 1)


def main() -> None:
    text = open(SRC, encoding="utf-8").read()
    for role in ("worker", "tower"):
        with open(os.path.join(HERE, f"farm_{role}.lua"), "w", encoding="utf-8", newline="") as f:
            f.write(build(role, text))
        print("wrote", f"farm_{role}.lua")


if __name__ == "__main__":
    main()
