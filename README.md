# Pump.fun Copy Bot (Helius-only)

Open-source wersja bota do kopiowania transakcji Pump.fun na podstawie obserwowanego walleta.

## Szybki start

```powershell
python -m pip install -r requirements.txt
python main.py --setup
python main.py
```

## Co wpisac w setup
- RPC URL
- WS URL
- Gatekeeper RPC URL
- Wallety do obserwowania (comma-separated)
- Parametry BUY/fee/slippage
- `TEST_MODE` = true (paper) albo false (live)

## Paper mode
- `TEST_MODE=true` nie wysyla transakcji.
- `TEST_MODE=false` wysyla realne BUY/SELL.

## Prompt do AI (do dalszych modyfikacji)
Skopiuj ponizej i wklej do AI:

```text
Jestes asystentem kodu. Mamy projekt bota do kopiowania transakcji Pump.fun na Solanie, Helius-only. Folder projektu zawiera main.py, bot_core.py, config_app.py i requirements.txt. Zalezy mi na bezpieczenstwie: repo nie moze zawierac prywatnych kluczy, adresow RPC/WS, ani walletow. Prosze:
1) Zidentyfikuj miejsca gdzie konfiguruje sie RPC/WS/Gatekeeper i watch wallets.
2) Dodaj lub popraw tryb paper (TEST_MODE) tak, aby nie wysylac transakcji.
3) Zaproponuj testy i checklisty przed uruchomieniem live.
4) Nie wprowadzaj zadnych danych wrazliwych.
```

## Bezpieczenstwo
Repo nie zawiera Twoich kluczy, walletow ani URLi RPC/WS. Wszystko ustawiasz lokalnie przez `main.py --setup`.
