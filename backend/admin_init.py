"""Interactive first-run initializer for the initial AgentJudge administrator."""

from __future__ import annotations

import asyncio
import getpass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

from setting.auth import AuthStore, validate_password, validate_username
from store.pg import close_pool


async def _run() -> int:
    root = Path(__file__).resolve().parent.parent
    if load_dotenv is not None:
        load_dotenv(root / ".env")
    store = AuthStore()
    await store.init()
    if await store.is_initialized():
        print("管理员已经初始化；请登录后在“系统”页面修改账户。")
        return 1

    try:
        username = validate_username(input("管理员用户名 [admin]: ").strip() or "admin")
        password = validate_password(getpass.getpass("管理员密码: "))
        confirmation = getpass.getpass("再次输入密码: ")
    except (EOFError, KeyboardInterrupt):
        print("\n已取消。")
        return 1
    except ValueError as exc:
        print(str(exc))
        return 1
    if password != confirmation:
        print("两次输入的密码不一致。")
        return 1
    if not await store.initialize(username, password):
        print("管理员已经由另一个初始化进程创建。")
        return 1
    await store.record_event("admin_initialized", username=username, detail="interactive_cli")
    print(f"管理员 {username} 已创建。")
    return 0


async def _main() -> int:
    try:
        return await _run()
    finally:
        await close_pool()


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
