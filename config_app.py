import json
import os
from pathlib import Path

APP_DIR = Path(os.getenv('APPDATA', str(Path.home()))) / 'PumpCopyOpenSource'
CONFIG_FILE = APP_DIR / 'config.json'

DEFAULTS = {
    'rpc_url': 'RPC_URL_HERE',
    'ws_url': 'WS_URL_HERE',
    'gatekeeper_rpc_url': 'GATEKEEPER_RPC_URL_HERE',
    'watch_wallets': '',
    'buy_amount_sol': 0.02,
    'priority_fee_lamports': 200000,
    'fee_mode': 'fixed',
    'fee_bump_multiplier': 2.0,
    'buy_slippage_pct': 50,
    'mint_cooldown_sec': 900,
    'sub_commitment': 'processed',
    'enable_skip_preflight': True,
    'max_send_attempts': 3,
    'wait_for_confirmation': False,
    'private_key': '',
    'test_mode': False,
}


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        return dict(DEFAULTS)
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding='utf-8'))
        out = dict(DEFAULTS)
        out.update(data)
        return out
    except Exception:
        return dict(DEFAULTS)


def save_config(cfg: dict) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding='utf-8')


def _prompt(name: str, default):
    raw = input(f"{name} [{default}]: ").strip()
    if raw == '':
        return default
    return raw


def setup_interactive(existing: dict | None = None) -> dict:
    cfg = dict(DEFAULTS)
    if existing:
        cfg.update(existing)

    print('\n=== Pump Copy Setup (Open Source) ===')
    cfg['rpc_url'] = _prompt('RPC URL', cfg['rpc_url'])
    cfg['ws_url'] = _prompt('WS URL', cfg['ws_url'])
    cfg['gatekeeper_rpc_url'] = _prompt('Gatekeeper RPC URL', cfg['gatekeeper_rpc_url'])
    cfg['watch_wallets'] = _prompt('Wallets to watch (comma-separated)', cfg['watch_wallets'])
    cfg['buy_amount_sol'] = float(_prompt('Buy amount SOL', cfg['buy_amount_sol']))
    cfg['priority_fee_lamports'] = int(_prompt('Priority fee (lamports)', cfg['priority_fee_lamports']))
    cfg['fee_mode'] = _prompt('Fee mode (fixed/dynamic)', cfg['fee_mode']).lower()
    cfg['fee_bump_multiplier'] = float(_prompt('Fee bump multiplier', cfg['fee_bump_multiplier']))
    cfg['buy_slippage_pct'] = float(_prompt('Buy slippage %', cfg['buy_slippage_pct']))
    cfg['mint_cooldown_sec'] = int(_prompt('Mint cooldown sec', cfg['mint_cooldown_sec']))
    cfg['sub_commitment'] = _prompt('Subscription commitment', cfg['sub_commitment'])
    cfg['enable_skip_preflight'] = _prompt('Skip preflight (true/false)', str(cfg['enable_skip_preflight'])).lower() == 'true'
    cfg['max_send_attempts'] = int(_prompt('Max send attempts', cfg['max_send_attempts']))
    cfg['wait_for_confirmation'] = _prompt('Wait for confirmation (true/false)', str(cfg['wait_for_confirmation'])).lower() == 'true'
    cfg['test_mode'] = _prompt('TEST mode (true/false)', str(cfg['test_mode'])).lower() == 'true'

    pk = _prompt('Private key (base58)', cfg['private_key'])
    cfg['private_key'] = pk

    save_config(cfg)
    print(f"\nSaved config to: {CONFIG_FILE}")
    return cfg


def apply_to_env(cfg: dict) -> None:
    os.environ['RPC_URL'] = str(cfg['rpc_url'])
    os.environ['WS_URL'] = str(cfg['ws_url'])
    os.environ['GATEKEEPER_RPC_URL'] = str(cfg['gatekeeper_rpc_url'])
    os.environ['WATCH_WALLETS'] = str(cfg['watch_wallets'])
    os.environ['BUY_AMOUNT_SOL'] = str(cfg['buy_amount_sol'])
    os.environ['PRIORITY_FEE_LAMPORTS'] = str(cfg['priority_fee_lamports'])
    os.environ['FEE_BUMP_MULTIPLIER'] = str(cfg['fee_bump_multiplier'])
    os.environ['BUY_SLIPPAGE_PCT'] = str(cfg['buy_slippage_pct'])
    os.environ['MINT_COOLDOWN_SEC'] = str(cfg['mint_cooldown_sec'])
    os.environ['SUB_COMMITMENT'] = str(cfg['sub_commitment'])
    os.environ['ENABLE_SKIP_PREFLIGHT'] = '1' if cfg['enable_skip_preflight'] else '0'
    os.environ['MAX_SEND_ATTEMPTS'] = str(cfg['max_send_attempts'])
    os.environ['WAIT_FOR_CONFIRMATION'] = '1' if cfg.get('wait_for_confirmation') else '0'
    os.environ['TEST_MODE'] = '1' if cfg.get('test_mode') else '0'
    os.environ['PRIVATE_KEY'] = str(cfg['private_key'])
