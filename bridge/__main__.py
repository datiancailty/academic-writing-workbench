"""Run the bridge in the foreground of a local interactive terminal."""
import sys
sys.dont_write_bytecode = True
import argparse
import errno
import os
import signal
import stat

from .process import shutdown_requested
from .server import LocalHTTP, PAGES_ORIGIN, Workbench, port_number, trusted_origin


def foreground(fd):
    return (os.isatty(fd) and stat.S_ISCHR(os.fstat(fd).st_mode)
            and os.tcgetpgrp(fd) == os.getpgrp())


def terminal():
    if any(os.environ.get(k) for k in ("SSH_TTY", "SSH_CONNECTION", "SSH_CLIENT")):
        raise OSError
    fd = os.open(os.ctermid(), os.O_WRONLY | os.O_NOCTTY | os.O_NOFOLLOW)
    try:
        if not foreground(fd):
            raise OSError
    except OSError:
        os.close(fd)
        raise
    return fd


def main():
    parser = argparse.ArgumentParser(description="启动本机论文审阅桥。请在前台交互终端中运行。")
    parser.add_argument("--port", type=port_number, default=8765)
    parser.add_argument("--allowed-origin", type=trusted_origin, action="append", default=[PAGES_ORIGIN],
                        help="额外信任一个精确 HTTPS 来源，可重复填写。")
    args = parser.parse_args()
    os.umask(0o077)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: shutdown_requested.set())
    try:
        fd = terminal()
    except OSError:
        print("需要本机前台交互终端，未生成配对信息。", file=sys.stderr)
        return 2

    def show(value):
        if shutdown_requested.is_set() or not foreground(fd):
            raise OSError
        message = ("\n本机工作台  http://127.0.0.1:" + str(args.port) + "/\n"
                   "GitHub Pages  " + PAGES_ORIGIN + "/academic-writing-workbench/\n"
                   "仅在本人信任的页面输入以下配对码。有效期 30 分钟，断开后自动更新。\n"
                   + value + "\n按 Ctrl+C 停桥。请勿分享或录屏。\n")
        os.write(fd, message.encode())

    try:
        with LocalHTTP(args.port, None, args.allowed_origin) as httpd:
            app = Workbench(show)
            httpd.workbench = app
            httpd.timeout = 0.25
            try:
                while not shutdown_requested.is_set():
                    httpd.handle_request()
                    if not shutdown_requested.is_set():
                        if not foreground(fd):
                            break
                        app.maintenance()
            finally:
                shutdown_requested.set()
                app.close()
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno == errno.EADDRINUSE:
            print(f"本机端口 {args.port} 已被占用，未启动新桥。请检查已有工作台或其他程序。", file=sys.stderr)
        else:
            print("本地桥无法运行。请检查交互终端、上游基线和本机配置，详见 README.md。", file=sys.stderr)
        return 1
    finally:
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
