import asyncio
import json
import logging
import os
import struct
import time
from dataclasses import dataclass
from collections import defaultdict
from pathlib import Path

import websockets
from dotenv import load_dotenv

from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.system_program import ID as SYSTEM_PROGRAM_ID
from solders.sysvar import RENT as SYSVAR_RENT
from solders.token import ID as TOKEN_PROGRAM_ID
from solders.transaction import VersionedTransaction
from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Confirmed
from solana.rpc.types import TokenAccountOpts, TxOpts
from spl.token.instructions import create_idempotent_associated_token_account

load_dotenv(override=False)
Path("logs").mkdir(parents=True, exist_ok=True)

SOL_MINT = "So11111111111111111111111111111111111111112"
PUMP_PROGRAM = Pubkey.from_string("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P")
GLOBAL = Pubkey.from_string("4wTV1YmiEkRvAtNtsSGPtUrqRYQMe5SKy2uB4Jjaxnjf")
FEE_RECIPIENT = Pubkey.from_string("CebN5WGQ4jvEPvsVU4EoHEpgzq1VV7AbicfhtW4xC9iM")
EVENT_AUTHORITY = Pubkey.from_string("Ce6TQqeHC9p8KetsN6JsjHK7UTZk7nasjjnr7XxXp9F1")
ASSOCIATED_TOKEN_PROGRAM_ID = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
TOKEN_2022_PROGRAM_ID = Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
GLOBAL_VOLUME_ACCUMULATOR = Pubkey.from_string("Hq2wp8uJ9jCPsYgNHex8RtqdvMPfVGoYwjvF1ATiwn2Y")
FEE_CONFIG = Pubkey.from_string("8Wf5TiAheLUqBrKXeYg2JtAFFMWtKdG2BSFgqUcPVwTt")
PUMP_FEES_PROGRAM = Pubkey.from_string("pfeeUxB6jkeY1Hxd7CsFCAjcbHA9rWtchMGdZ6VojVZ")
BUY_DISCRIMINATOR = bytes([0x66, 0x06, 0x3D, 0x12, 0x01, 0xDA, 0xEB, 0xEA])
SELL_DISCRIMINATOR = bytes([0x33, 0xE6, 0x85, 0xA4, 0x01, 0x7F, 0x83, 0xAD])

RPC_URL = os.getenv("RPC_URL", "RPC_URL_HERE")
WS_URL = os.getenv("WS_URL", "WS_URL_HERE")
GATEKEEPER_RPC_URL = os.getenv("GATEKEEPER_RPC_URL", "GATEKEEPER_RPC_URL_HERE")
BUY_AMOUNT_SOL = float(os.getenv("BUY_AMOUNT_SOL", "0.02"))
PRIORITY_FEE_LAMPORTS = int(os.getenv("PRIORITY_FEE_LAMPORTS", "10000"))
BUY_SLIPPAGE_PCT = float(os.getenv("BUY_SLIPPAGE_PCT", "50"))
WATCH_WALLETS = [w.strip() for w in os.getenv("WATCH_WALLETS", "").split(",") if w.strip()]
TEST_MODE = os.getenv("TEST_MODE", "1") == "1"
MINT_COOLDOWN_SEC = int(os.getenv("MINT_COOLDOWN_SEC", "900"))
SUB_COMMITMENT = os.getenv("SUB_COMMITMENT", "processed")
ENABLE_SKIP_PREFLIGHT = os.getenv("ENABLE_SKIP_PREFLIGHT", "1") == "1"
FEE_BUMP_MULTIPLIER = float(os.getenv("FEE_BUMP_MULTIPLIER", "2.0"))
MAX_SEND_ATTEMPTS = int(os.getenv("MAX_SEND_ATTEMPTS", "3"))
WAIT_FOR_CONFIRMATION = os.getenv("WAIT_FOR_CONFIRMATION", "0") == "1"

COMPUTE_UNIT_LIMIT = 300_000

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler("logs/copy_bot.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("copy-bot")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


def load_wallet() -> Keypair:
    raw = os.getenv("PRIVATE_KEY", "").strip()
    if not raw:
        raise ValueError("PRIVATE_KEY is missing in .env")
    if raw.startswith("["):
        arr = json.loads(raw)
        return Keypair.from_bytes(bytes(arr))
    return Keypair.from_base58_string(raw)


WALLET = None if TEST_MODE else load_wallet()
RPC_CLIENT = AsyncClient(GATEKEEPER_RPC_URL or RPC_URL, commitment=Confirmed)


def _extract_api_key(url: str) -> str:
    marker = "api-key="
    idx = url.find(marker)
    if idx == -1:
        return ""
    return url[idx + len(marker):].strip()


def _with_api_key(base_url: str, api_key: str) -> str:
    if not api_key:
        return base_url
    if "api-key=" in base_url:
        prefix = base_url.split("api-key=", 1)[0]
        return prefix + "api-key=" + api_key
    sep = "&" if "?" in base_url else "?"
    return base_url + f"{sep}api-key={api_key}"


# Heal broken HTTP URL when WS has valid key but RPC key is empty.
_rpc_key = _extract_api_key(RPC_URL)
_ws_key = _extract_api_key(WS_URL)
if not _rpc_key and _ws_key:
    RPC_URL = _with_api_key(RPC_URL, _ws_key)


@dataclass
class CurveState:
    virtual_token_reserves: int
    virtual_sol_reserves: int
    complete: bool
    creator: Pubkey | None


def get_ata(owner: Pubkey, mint: Pubkey, token_program: Pubkey = TOKEN_PROGRAM_ID) -> Pubkey:
    return Pubkey.find_program_address([bytes(owner), bytes(token_program), bytes(mint)], ASSOCIATED_TOKEN_PROGRAM_ID)[0]


async def get_bonding_curve(mint: Pubkey) -> CurveState | None:
    try:
        bonding_curve, _ = Pubkey.find_program_address([b"bonding-curve", bytes(mint)], PUMP_PROGRAM)
        info = await RPC_CLIENT.get_account_info(bonding_curve)
        if not info.value:
            return None
        data = info.value.data
        return CurveState(
            virtual_token_reserves=int.from_bytes(data[8:16], "little"),
            virtual_sol_reserves=int.from_bytes(data[16:24], "little"),
            complete=bool(data[40]),
            creator=Pubkey.from_bytes(data[49:81]) if len(data) >= 81 else None,
        )
    except Exception:
        return None


async def get_mint_token_program(mint: Pubkey) -> Pubkey | None:
    try:
        info = await RPC_CLIENT.get_account_info(mint)
        if not info.value:
            return None
        owner = info.value.owner
        if owner == TOKEN_PROGRAM_ID or owner == TOKEN_2022_PROGRAM_ID:
            return owner
        return None
    except Exception:
        return None


async def resolve_trade_accounts(mint: Pubkey):
    user = WALLET.pubkey()
    bonding_curve, _ = Pubkey.find_program_address([b"bonding-curve", bytes(mint)], PUMP_PROGRAM)

    token_program = await get_mint_token_program(mint)
    if token_program is None:
        return None

    assoc_bonding = get_ata(bonding_curve, mint, token_program)
    info = await RPC_CLIENT.get_account_info(assoc_bonding)
    if not info.value:
        return None
    if info.value.owner != token_program:
        return None

    assoc_user = get_ata(user, mint, token_program)
    user_volume, _ = Pubkey.find_program_address([b"user_volume_accumulator", bytes(user)], PUMP_PROGRAM)

    return {
        "user": user,
        "bonding_curve": bonding_curve,
        "token_program": token_program,
        "assoc_bonding": assoc_bonding,
        "assoc_user": assoc_user,
        "user_volume": user_volume,
    }


async def direct_buy(mint_str: str) -> str | None:
    mint = Pubkey.from_string(mint_str)
    lamports_in = int(BUY_AMOUNT_SOL * 1_000_000_000)

    ctx = await resolve_trade_accounts(mint)
    if ctx is None:
        log.warning(f"BUY skip {mint_str[:8]}... missing curve ATA")
        return None
    try:
        bal = await RPC_CLIENT.get_balance(ctx["user"])
        # Buy amount + estimated ATA rent/fees buffer.
        need = lamports_in + 2_500_000
        if int(bal.value) < need:
            have_sol = int(bal.value) / 1_000_000_000
            need_sol = need / 1_000_000_000
            log.warning(f"BUY skip {mint_str[:8]}... low SOL balance ({have_sol:.4f} < {need_sol:.4f})")
            return None
    except Exception:
        pass

    curve = None
    for _ in range(6):
        curve = await get_bonding_curve(mint)
        if curve and curve.virtual_sol_reserves > 0:
            break
        await asyncio.sleep(0.4)
    if not curve or curve.virtual_sol_reserves == 0 or curve.complete:
        return None

    amount = int(lamports_in * curve.virtual_token_reserves / curve.virtual_sol_reserves * 1.05)
    amount = max(1, amount)
    max_sol_cost = int(lamports_in * (1.0 + BUY_SLIPPAGE_PCT / 100.0))

    account10 = SYSVAR_RENT
    writable10 = False
    if curve.creator is not None:
        creator_vault, _ = Pubkey.find_program_address([b"creator-vault", bytes(curve.creator)], PUMP_PROGRAM)
        account10 = creator_vault
        writable10 = True

    accounts = [
        AccountMeta(GLOBAL, is_signer=False, is_writable=False),
        AccountMeta(FEE_RECIPIENT, is_signer=False, is_writable=True),
        AccountMeta(mint, is_signer=False, is_writable=False),
        AccountMeta(ctx["bonding_curve"], is_signer=False, is_writable=True),
        AccountMeta(ctx["assoc_bonding"], is_signer=False, is_writable=True),
        AccountMeta(ctx["assoc_user"], is_signer=False, is_writable=True),
        AccountMeta(ctx["user"], is_signer=True, is_writable=True),
        AccountMeta(SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
        AccountMeta(ctx["token_program"], is_signer=False, is_writable=False),
        AccountMeta(account10, is_signer=False, is_writable=writable10),
        AccountMeta(EVENT_AUTHORITY, is_signer=False, is_writable=False),
        AccountMeta(PUMP_PROGRAM, is_signer=False, is_writable=False),
        AccountMeta(GLOBAL_VOLUME_ACCUMULATOR, is_signer=False, is_writable=True),
        AccountMeta(ctx["user_volume"], is_signer=False, is_writable=True),
        AccountMeta(FEE_CONFIG, is_signer=False, is_writable=False),
        AccountMeta(PUMP_FEES_PROGRAM, is_signer=False, is_writable=False),
    ]

    buy_ix = Instruction(PUMP_PROGRAM, BUY_DISCRIMINATOR + struct.pack("<QQ", amount, max_sol_cost), accounts)
    ixs = []

    ata_info = await RPC_CLIENT.get_account_info(ctx["assoc_user"])
    if not ata_info.value:
        ixs.append(
            create_idempotent_associated_token_account(
                payer=ctx["user"],
                owner=ctx["user"],
                mint=mint,
                token_program_id=ctx["token_program"],
            )
        )
    elif ata_info.value.owner != ctx["token_program"]:
        log.warning(f"BUY skip {mint_str[:8]}... user ATA owner mismatch")
        return None

    ixs.append(buy_ix)
    return await send_with_fee_bump(ixs, ctx["user"])


async def get_wallet_token_amount(mint: Pubkey) -> int:
    owner = WALLET.pubkey()
    for token_program in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
        ata = get_ata(owner, mint, token_program)
        try:
            bal = await RPC_CLIENT.get_token_account_balance(ata)
            amt = int(bal.value.amount)
            if amt > 0:
                return amt
        except Exception:
            pass

    for token_program in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
        try:
            resp = await RPC_CLIENT.get_token_accounts_by_owner_json_parsed(
                owner,
                TokenAccountOpts(mint=mint, program_id=token_program),
                commitment=Confirmed,
            )
            total = 0
            for acct in resp.value or []:
                try:
                    amt = int(acct.account.data.parsed["info"]["tokenAmount"]["amount"])
                    total += amt
                except Exception:
                    continue
            if total > 0:
                return total
        except Exception:
            continue
    return 0


async def get_wallet_token_amount_for_program(mint: Pubkey, token_program: Pubkey) -> int:
    owner = WALLET.pubkey()
    ata = get_ata(owner, mint, token_program)
    try:
        bal = await RPC_CLIENT.get_token_account_balance(ata)
        amt = int(bal.value.amount)
        if amt > 0:
            return amt
    except Exception:
        pass
    return 0


async def direct_sell_all(mint_str: str) -> str | None:
    mint = Pubkey.from_string(mint_str)
    user = WALLET.pubkey()
    bonding_curve, _ = Pubkey.find_program_address([b"bonding-curve", bytes(mint)], PUMP_PROGRAM)
    user_volume, _ = Pubkey.find_program_address([b"user_volume_accumulator", bytes(user)], PUMP_PROGRAM)
    token_program = await get_mint_token_program(mint)
    if token_program is None:
        log.warning(f"SELL skip {mint_str[:8]}... cannot resolve mint owner program")
        return None

    curve = await get_bonding_curve(mint)
    account10 = SYSVAR_RENT
    writable10 = False
    if curve and curve.creator is not None:
        creator_vault, _ = Pubkey.find_program_address([b"creator-vault", bytes(curve.creator)], PUMP_PROGRAM)
        account10 = creator_vault
        writable10 = True

    order = [token_program, TOKEN_PROGRAM_ID if token_program == TOKEN_2022_PROGRAM_ID else TOKEN_2022_PROGRAM_ID]
    for tp in order:
        amount = 0
        # SELL sygnał bywa szybciej niż finalizacja BUY na naszym portfelu.
        for _ in range(12):
            amount = await get_wallet_token_amount_for_program(mint, tp)
            if amount > 0:
                break
            await asyncio.sleep(0.25)
        if amount <= 0:
            continue

        assoc_bonding = get_ata(bonding_curve, mint, tp)
        assoc_user = get_ata(user, mint, tp)
        info = await RPC_CLIENT.get_account_info(assoc_bonding)
        if not info.value:
            continue
        if info.value.owner != tp:
            continue

        # Sell account order follows current pump.fun instruction layout.
        accounts = [
            AccountMeta(GLOBAL, is_signer=False, is_writable=False),
            AccountMeta(FEE_RECIPIENT, is_signer=False, is_writable=True),
            AccountMeta(mint, is_signer=False, is_writable=False),
            AccountMeta(bonding_curve, is_signer=False, is_writable=True),
            AccountMeta(assoc_bonding, is_signer=False, is_writable=True),
            AccountMeta(assoc_user, is_signer=False, is_writable=True),
            AccountMeta(user, is_signer=True, is_writable=True),
            AccountMeta(SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
            AccountMeta(account10, is_signer=False, is_writable=writable10),
            AccountMeta(tp, is_signer=False, is_writable=False),
            AccountMeta(EVENT_AUTHORITY, is_signer=False, is_writable=False),
            AccountMeta(PUMP_PROGRAM, is_signer=False, is_writable=False),
            AccountMeta(FEE_CONFIG, is_signer=False, is_writable=False),
            AccountMeta(PUMP_FEES_PROGRAM, is_signer=False, is_writable=False),
        ]
        sell_ix = Instruction(PUMP_PROGRAM, SELL_DISCRIMINATOR + struct.pack("<QQ", int(amount), 0), accounts)
        sig = await send_with_fee_bump([sell_ix], user)
        if sig:
            return sig

    log.warning(f"SELL skip {mint_str[:8]}... no valid token account/program path")
    return None


def _compute_unit_price_micro_from_lamports(lamports: int) -> int:
    return max(1, int(lamports * 1_000_000 / COMPUTE_UNIT_LIMIT))


async def send_with_fee_bump(ixs: list, payer: Pubkey) -> str | None:
    fee_lamports = PRIORITY_FEE_LAMPORTS
    for attempt in range(MAX_SEND_ATTEMPTS):
        try:
            fee_micro = _compute_unit_price_micro_from_lamports(fee_lamports)
            all_ixs = [
                set_compute_unit_limit(COMPUTE_UNIT_LIMIT),
                set_compute_unit_price(fee_micro),
                *ixs,
            ]
            recent = (await RPC_CLIENT.get_latest_blockhash()).value.blockhash
            msg = MessageV0.try_compile(payer, all_ixs, [], recent)
            tx = VersionedTransaction(msg, [WALLET])
            opts = TxOpts(skip_preflight=ENABLE_SKIP_PREFLIGHT, preflight_commitment=SUB_COMMITMENT, max_retries=0)
            sig = await RPC_CLIENT.send_raw_transaction(bytes(tx), opts=opts)
            sig_str = str(sig.value)
            if not WAIT_FOR_CONFIRMATION:
                return sig_str
            ok, reason = await confirm_tx_result(sig_str, timeout_sec=12.0)
            if ok:
                return sig_str
            if ok is False:
                log.warning(f"tx rejected on-chain ({sig_str[:10]}...): {reason}")
                if attempt == MAX_SEND_ATTEMPTS - 1:
                    return None
                fee_lamports = int(max(fee_lamports + 1, fee_lamports * FEE_BUMP_MULTIPLIER))
                await asyncio.sleep(0.05)
                continue

            # Unknown confirmation state: avoid duplicate sends that can create false failures.
            log.warning(f"tx confirmation timeout ({sig_str[:10]}...), treating as submitted; no resend")
            return sig_str
        except Exception as e:
            if attempt == MAX_SEND_ATTEMPTS - 1:
                log.warning(f"send failed after {MAX_SEND_ATTEMPTS} attempts: {e}")
                return None
            fee_lamports = int(max(fee_lamports + 1, fee_lamports * FEE_BUMP_MULTIPLIER))
            await asyncio.sleep(0.05)
    return None


async def confirm_tx_result(sig_str: str, timeout_sec: float = 12.0) -> tuple[bool | None, str]:
    deadline = time.time() + timeout_sec
    sig = Signature.from_string(sig_str)
    last_err = ""

    while time.time() < deadline:
        try:
            resp = await RPC_CLIENT.get_signature_statuses([sig], search_transaction_history=True)
            statuses = resp.value or []
            st = statuses[0] if statuses else None
            if st is None:
                await asyncio.sleep(0.25)
                continue

            err = getattr(st, "err", None)
            if err is not None:
                return False, str(err)

            conf = str(getattr(st, "confirmation_status", "") or "")
            if conf in ("confirmed", "finalized"):
                return True, conf

            confirmations = getattr(st, "confirmations", None)
            if confirmations is None:
                return True, "finalized"
        except Exception as e:
            last_err = str(e)
        await asyncio.sleep(0.25)

    return None, last_err or "status timeout"


def parse_copy_actions(tx: dict, watched: set[str]) -> list[tuple[str, str]]:
    if not tx:
        return []
    meta = tx.get("meta") or {}
    logs = [str(l).lower() for l in (meta.get("logMessages") or [])]
    has_buy = any("instruction: buy" in l for l in logs)
    has_sell = any("instruction: sell" in l for l in logs)
    if not (has_buy or has_sell):
        return []

    message = (tx.get("transaction") or {}).get("message") or {}
    account_keys = message.get("accountKeys") or []
    key_set = {k.get("pubkey", "") if isinstance(k, dict) else str(k) for k in account_keys}
    if str(PUMP_PROGRAM) not in key_set:
        return []

    pre = {}
    post = {}
    for b in meta.get("preTokenBalances") or []:
        owner = b.get("owner")
        mint = b.get("mint")
        amt = int((b.get("uiTokenAmount") or {}).get("amount") or 0)
        if owner in watched and mint:
            pre[(owner, mint)] = amt
    for b in meta.get("postTokenBalances") or []:
        owner = b.get("owner")
        mint = b.get("mint")
        amt = int((b.get("uiTokenAmount") or {}).get("amount") or 0)
        if owner in watched and mint:
            post[(owner, mint)] = amt

    actions = []
    for key, after in post.items():
        before = pre.get(key, 0)
        _, mint = key
        if mint == SOL_MINT:
            continue
        if after > before and has_buy:
            actions.append(("buy", mint))
        if after < before and has_sell:
            actions.append(("sell", mint))

    # fallback by delta when logs don't clearly label side
    if not actions:
        for key, after in post.items():
            before = pre.get(key, 0)
            _, mint = key
            if mint == SOL_MINT:
                continue
            if after > before:
                actions.append(("buy", mint))
            elif after < before:
                actions.append(("sell", mint))

    dedup = []
    seen = set()
    for side, mint in actions:
        k = f"{side}:{mint}"
        if k in seen:
            continue
        seen.add(k)
        dedup.append((side, mint))
    return dedup


async def run():
    if not WATCH_WALLETS:
        raise ValueError("WATCH_WALLETS is empty in .env")

    watched_set = set(WATCH_WALLETS)
    log.info("=" * 60)
    log.info("Pump.fun Copy Bot (Helius RPC/WebSocket)")
    log.info(f"Mode: {'TEST' if TEST_MODE else 'LIVE'}")
    log.info(f"HTTP RPC: {RPC_URL}")
    log.info(f"WS RPC:   {WS_URL}")
    log.info(f"Execution RPC (Gatekeeper): {GATEKEEPER_RPC_URL or RPC_URL}")
    if not TEST_MODE:
        log.info(f"Trader wallet: {WALLET.pubkey()}")
    log.info(f"Watching {len(WATCH_WALLETS)} wallet(s)")
    log.info("=" * 60)

    sub_map = {}
    seen_sigs = set()
    seen_buy_mints = {}
    mint_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
    bg_tasks: set[asyncio.Task] = set()

    async def handle_copy_action(side: str, mint: str, src_sig: str):
        async with mint_locks[mint]:
            if TEST_MODE:
                log.info(f"[TEST] Copy {side.upper()} signal {mint} (sig {src_sig[:10]}...)")
                return
            tx_sig = await (direct_buy(mint) if side == "buy" else direct_sell_all(mint))
            if tx_sig:
                log.info(f"[LIVE] Copied {side.upper()} {mint} -> https://solscan.io/tx/{tx_sig}")
            else:
                log.warning(f"[LIVE] {side.upper()} failed for {mint}")

    async for ws in websockets.connect(WS_URL, ping_interval=20, ping_timeout=20, max_size=8 * 1024 * 1024):
        try:
            req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "transactionSubscribe",
                "params": [
                    {"accountInclude": WATCH_WALLETS},
                    {
                        "commitment": SUB_COMMITMENT,
                        "encoding": "jsonParsed",
                        "transactionDetails": "full",
                        "showRewards": False,
                        "maxSupportedTransactionVersion": 0,
                    },
                ],
            }
            await ws.send(json.dumps(req))
            conf = json.loads(await ws.recv())
            if "error" in conf:
                raise RuntimeError(f"subscription error: {conf['error']}")
            sub_map[conf.get("result")] = 1

            log.info("WebSocket subscriptions active.")

            async for raw in ws:
                msg = json.loads(raw)
                params = msg.get("params")
                if not params:
                    continue
                result = params.get("result") or {}
                txw = result.get("transaction") or {}
                meta = txw.get("meta") or {}
                txi = txw.get("transaction") or {}
                message = txi.get("message") or {}
                sig = (txi.get("signatures") or [None])[0] or result.get("signature")
                if not sig or sig in seen_sigs:
                    continue
                seen_sigs.add(sig)
                if len(seen_sigs) > 50_000:
                    seen_sigs.clear()

                tx = {"meta": meta, "transaction": {"message": message}}

                actions = parse_copy_actions(tx, watched_set)
                for side, mint in actions:
                    now = int(time.time())
                    if side == "buy":
                        if mint in seen_buy_mints and (now - seen_buy_mints[mint]) < MINT_COOLDOWN_SEC:
                            continue
                        seen_buy_mints[mint] = now

                    task = asyncio.create_task(handle_copy_action(side, mint, sig))
                    bg_tasks.add(task)
                    task.add_done_callback(lambda t: bg_tasks.discard(t))

        except websockets.ConnectionClosed as e:
            log.warning(f"WS closed: {e}. reconnecting in 3s...")
            await asyncio.sleep(3)
        except Exception as e:
            log.exception(f"Loop error: {e}")
            await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(run())
