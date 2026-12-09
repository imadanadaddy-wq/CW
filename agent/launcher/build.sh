#!/bin/sh
# Builds "HERV DASH.exe" (Windows, no console): double-click starts dash_agent.pyw next to it with the installed Python.
# Needs mingw-w64 (apt install gcc-mingw-w64-x86-64). Put the exe in the agent folder, beside dash_agent.pyw.
set -e
cd "$(dirname "$0")"
x86_64-w64-mingw32-windres -c 65001 res.rc -O coff -o res.o
x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows -finput-charset=UTF-8 launch.c res.o -o "../HERV DASH.exe" -lshell32
rm -f res.o
