# Bundesliga Tippspiel bot

Sends a score tip for every Bundesliga match about 20–30 minutes before kickoff
(after lineups are out) to a Telegram group, optimised for CHECK24 Tippspiel
scoring (4 exact / 3 goal difference / 2 winner). About 19 and 9 minutes before
kickoff it re-checks the odds and sends a 🔄 UPDATE if the best tip clearly changed.

## How it picks the tip
1. Reads the latest odds (1X2 and over/under 2.5) shortly before kickoff: the average
   of Pinnacle and Betfair Exchange, the two sharpest sources (median of all
   bookmakers if neither is available). Odds at that point already include lineup news.
2. Removes the bookmaker margin and fits a Dixon-Coles score model, which gives a
   probability for every score.
3. Picks the tip with the **highest expected points** under CHECK24 rules. This is
   not the same as the most likely score.

## When messages arrive
| Time before kickoff | What happens |
|---|---|
| ~29 min | First tip for each match (one message per kickoff time): aligned list of tips, "or x:y" when a second score is almost as good, ⚖️ for close games, details folded away |
| ~19 and ~9 min | Fresh odds. 🔄 UPDATE only if the best tip changes and the new one is worth ≥ 0.03 more expected points, or a 1/X/2 probability moved ≥ 8 percentage points (then: "tip stays") |
| < 5 min | Nothing more is sent |
| After the week's last game | 📊 Weekly review (calendar week): tip vs. result and points per game, week total, expected points, the "favourite wins 2:1" comparison, effect of late updates, season total |
| When a matchday is booked | 🗓 Short note listing the kickoffs and review time the timer has booked |
| If booking fails | ⚠️ Warning; then run mode `plan` again or mode `run` before each kickoff |

Runs free on GitHub Actions, started by cron-job.org (GitHub's own scheduler was too
unreliable). The bot books its own cron-job.org runs from the fixture list, so it only
runs when something is due:
- per kickoff time: exactly 30, 20 and 10 minutes before kickoff
- per calendar week: 115, 125, 135 and 150 minutes after the last kickoff (the first run
  that finds all results sends the review)
- a planner job, Mon + Thu 09:00, books the next 9 days and removes old or moved runs

That is about 25 runs in a matchday week and 2 in a break week, with nothing to pause.
Odds credits: up to 6 per kickoff time, about 170–220 a month.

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
Sign up at https://the-odds-api.com (free plan, 500 credits/month).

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
5. Actions → **Send Bundesliga tips** → Run workflow → mode `test`. You should get a hello and a layout preview (invented odds)
   in the group.
6. Actions → **Backtest strategies** → Run workflow. The report shows how many
   points per match each strategy would have scored in past seasons.

### 4. Timer (cron-job.org)
1. GitHub → Settings → Developer settings → Fine-grained token: only this repo,
   permission **Actions: Read and write**.
2. cron-job.org → Create cronjob titled **`BL-template`**, **disabled**, `POST` to
   `https://api.github.com/repos/<owner>/<repo>/actions/workflows/tips.yml/dispatches`
   with headers `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
   `Content-Type: application/json` and body `{"ref":"main","inputs":{"mode":"scheduled"}}`.
   A test run returns status 204. The bot copies this job (URL, headers, body) for every
   run it books, so the GitHub token is stored only here.
3. cron-job.org → Settings → **API** → create an API key, with **no IP restriction**
   (GitHub's addresses change). Add it as the GitHub secret `CRONJOB_API_KEY`.
4. Actions → **Send Bundesliga tips** → Run workflow → mode `plan`. This creates the
   jobs for the next days plus the `BL-auto planner` job; from then on it plans itself.

The bot only touches jobs whose title starts with `BL-auto`. Deleting them is safe: the
next `plan` run creates them again.

A manual run (mode `run`) tips every match starting in the next 55 minutes.
Mode `review` sends the latest week's review on demand.

## Run locally
```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m tipper.main --next --demo --dry-run   # preview, invented odds
.venv\Scripts\python -m backtest.backtest --synthetic         # self-test of the backtest
```

## Notes
- The window is set with the `LEAD_MIN` / `LEAD_MAX` env vars (default 5 / 30 minutes).
  Update thresholds are `MIN_GAIN` and `SWING` in `tipper/main.py`.
- `state/sent.json` records the tip and probabilities sent for each match, so nobody
  gets a tip twice and updates are compared with what you actually received.
- If no odds can be fetched, the message says **⚠️ NO ODDS** and you should tip manually.
