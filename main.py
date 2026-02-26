import argparse
import asyncio

from config_app import apply_to_env, load_config, setup_interactive


def main() -> int:
    parser = argparse.ArgumentParser(description='Pump Copy Launcher (Open Source)')
    parser.add_argument('--setup', action='store_true', help='Run interactive setup')
    args = parser.parse_args()

    cfg = load_config()

    if args.setup:
        cfg = setup_interactive(cfg)

    if not cfg.get('private_key') and not cfg.get('test_mode'):
        print('Missing private key in config. Run: python main.py --setup')
        return 1

    apply_to_env(cfg)

    import bot_core
    asyncio.run(bot_core.run())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
