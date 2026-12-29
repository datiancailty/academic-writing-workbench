#!/bin/zsh -f
set -eu
umask 077
failure='启动流程中断，请核实 Python 和项目目录。'
trap 'if (( $? != 0 )); then print -u2 -- "$failure"; fi' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

if [[ -L "$0" || "${0:a}" != "${0:A}" ]]; then
    failure='请从实际项目目录启动，不能通过符号链接运行。'
    exit 2
fi
cd -P -- "${0:A:h}"
if ! command -v python3 >/dev/null 2>&1 || ! python3 -I -B -S -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    failure='工作台需要 Python 3.11 或更高版本。请安装后重新打开。'
    exit 2
fi
if ! python3 -I -B -S -c '
from pathlib import Path
import sys
for name in ("bridge", "scripts"):
    folder = Path(name)
    if folder.is_symlink() or not folder.is_dir():
        sys.exit(1)
    for item in folder.rglob("*"):
        if item.is_symlink() or (item.is_file() and item.stat().st_nlink != 1):
            sys.exit(1)
'; then
    failure='程序目录不完整或含链接。请恢复可信的项目副本。'
    exit 2
fi

# 保留前台进程号与控制终端，退出清理由桥的 finally 执行。
exec python3 -E -S -B -m bridge --port 8765 --allowed-origin 'https://datiancailty.github.io'
