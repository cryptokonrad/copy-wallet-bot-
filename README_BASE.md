# Pump.fun Copy Bot (Helius-only)

This bot watches selected wallets and copies Pump.fun BUY and SELL transactions.

## Setup

```powershell
python -m pip install -r requirements.txt
python main.py --setup
```

## Run

```powershell
python main.py
```

## Notes

- In `TEST_MODE=true`, no transactions are sent.
- In `TEST_MODE=false`, bot sends direct Pump.fun buy transaction.
- Uses Gatekeeper RPC URL for sending tx by default.
