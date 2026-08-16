"""Telegram 测试与工具。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import load_config
from notifier.telegram import get_telegram_config, send_telegram, send_test_message


def main() -> None:
    parser = argparse.ArgumentParser(description="Telegram 通知工具")
    parser.add_argument("-c", "--config", default=str(ROOT / "config.yaml"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    test_p = sub.add_parser("test", help="发送测试消息")
    test_p.set_defaults(func=cmd_test)

    args = parser.parse_args()
    args.func(args)


def cmd_test(args: argparse.Namespace) -> None:
    cfg = load_config(args.config)
    tg = get_telegram_config(cfg)
    if not tg["enabled"]:
        print("❌ Telegram 未启用。请设置 .env 中 TELEGRAM_ENABLED=true 或 config.yaml telegram.enabled: true")
        sys.exit(1)
    if not tg["bot_token"] or not tg["chat_id"]:
        print("❌ 缺少 bot_token 或 chat_id。请填写 .env 文件。")
        print("   参考: .env.example")
        sys.exit(1)
    try:
        send_test_message(cfg)
        print("✅ 测试消息已发送，请在 Telegram 查看。")
    except Exception as exc:
        print(f"❌ 发送失败: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
