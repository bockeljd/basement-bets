# Basement Bets Auto-Sync Chrome Extension

Automatically syncs DraftKings and FanDuel open/settled bets, deposits/withdrawals, and wallet cash balances into Basement Bets without opening extra tabs or copying files.

## 2-Computer Setup (1 Minute Per Computer)

1. Open Chrome on **Computer 1 (Primary)** and go to `chrome://extensions`.
2. Turn on **Developer mode** (top right), click **Load unpacked**, and select this `chrome-extension/` folder.
3. Click the **Basement Bets Auto-Sync** extension icon, select **Primary**, enter your Basement Bets password, and click **Save Settings**.
4. Repeat steps 1–3 on **Computer 2 (Secondary)** and select **Secondary** instead.

## How It Works
- Whenever you visit **DraftKings My Bets / Transaction History** or **FanDuel**, the extension automatically sends new/updated slips and your current cash balance directly to Basement Bets (with a small confirmation banner in the top-right corner).
- While a DraftKings or FanDuel tab stays open, the extension also re-checks every **15 minutes** in the background, or you can click **Sync Open Tab Now** in the popup anytime.
