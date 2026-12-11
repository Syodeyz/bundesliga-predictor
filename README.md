# Bundesliga Tippspiel bot

Sends a score tip for every Bundesliga match about 25–35 minutes before kickoff
(after lineups are out) to a Telegram group, optimised for CHECK24 Tippspiel
scoring (4 exact / 3 goal difference / 2 winner).

## How it picks the tip
1. Reads the latest bookmaker odds (1X2 and over/under 2.5) shortly before kickoff.
   Odds at that point already include lineup news and are the best public forecast.
2. Removes the bookmaker margin and fits a Dixon-Coles score model, which gives a
   probability for every score.
3. Picks the tip with the **highest expected points** under CHECK24 rules. This is
   not the same as the most likely score.

Runs free on GitHub Actions every 10 minutes. It only does real work when a kickoff is near.

## One-time setup (about 15 minutes)

### 1. Telegram bot
1. Install Telegram on your phone and create an account.
2. Open a chat with **@BotFather**, send `/newbot`, and pick a name and username.
   BotFather replies with a **token** (looks like `123456:ABC-...`). Keep it secret.
3. Create a Telegram **group** with your friends and add your bot to it.
4. Send any message in the group (for example `hi`).
5. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and find
   `"chat":{"id":-100...}`. That negative number is the **chat id**.

### 2. Odds API key (free)
Sign up at https://the-odds-api.com (free plan, 500 credits/month). The bot uses
about 2 credits per kickoff slot, roughly 40–60 per month.

### 3. GitHub
1. Create a **public** repository (public = unlimited free Actions minutes).
   Secrets stay private even in a public repo.
2. Push this folder to it.
3. Repo → Settings → Secrets and variables → Actions → **New repository secret**:
   - `TELEGRAM_BOT_TOKEN` = token from BotFather
   - `TELEGRAM_CHAT_IDS` = the group chat id (comma separated if several)
   - `ODDS_API_KEY` = your Odds API key
   - optional `CALLMEBOT_RECIPIENTS` = `+49170...:apikey,+49151...:apikey` (WhatsApp via CallMeBot)
4. Actions tab → enable workflows.
5. Actions → **Send Bundesliga tips** → Run workflow → mode `test`. You should get a
   message in the group.
6. Actions → **Backtest strategies** → Run workflow. The report shows how many
   points per match each strategy would have scored in past seasons.

## Run locally
```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m tipper.main --next --demo --dry-run   # preview, invented odds
.venv\Scripts\python -m backtest.backtest --synthetic         # self-test of the backtest
```

## Notes
- GitHub's scheduler can start runs a few minutes late. The 8–35 minute window
  absorbs that. Change it with the `LEAD_MIN` / `LEAD_MAX` env vars in the workflow.
- `state/sent.json` records sent matches so nobody gets a tip twice. The bot also
  commits a monthly heartbeat so GitHub doesn't pause the schedule over the summer break.
- If no odds can be fetched, the message says **⚠️ NO ODDS** and you should tip manually.
