"""Strip every comment from a Lua / Luau file (strings and long strings kept as they are), drop trailing spaces and blank lines.
Usage: python3 strip_lua.py in.lua out.lua [--keep-desc]"""
import re, sys

def strip(src: str) -> str:
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "-" and src.startswith("--", i):
            m = re.match(r"--\[(=*)\[", src[i:])
            if m:                                   # --[[ block ]] / --[==[ block ]==]
                close = "]" + m.group(1) + "]"
                j = src.find(close, i + m.end())
                i = n if j < 0 else j + len(close)
                continue
            j = src.find("\n", i)                   # -- line comment
            i = n if j < 0 else j
            continue
        if c in "\"'":                              # quoted string with escapes
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    j += 1
                elif src[j] == "\n":
                    break
                j += 1
            out.append(src[i:j + 1]); i = j + 1
            continue
        if c == "[":
            m = re.match(r"\[(=*)\[", src[i:])
            if m:                                   # long string [[ ... ]]
                close = "]" + m.group(1) + "]"
                j = src.find(close, i + m.end())
                j = n if j < 0 else j + len(close)
                out.append(src[i:j]); i = j
                continue
        out.append(c); i += 1
    lines = [l.rstrip() for l in "".join(out).split("\n")]
    return "\n".join(l for l in lines if l.strip()) + "\n"

if __name__ == "__main__":
    src = open(sys.argv[1], encoding="utf-8").read()
    res = strip(src)
    if "--keep-desc" not in sys.argv:
        res = re.sub(r'(\n\s*description\s*=\s*)"(?:[^"\\]|\\.)*"', r'\1""', res, count=1)
    open(sys.argv[2], "w", encoding="utf-8").write(res)
