# NBA picks

Predicts the winner, score and total for NBA games. It learns from every game since 2014-15 and checks the NBA's injury report. You can use it two ways:

- **As a website** that updates itself on GitHub.
- **On your computer**, by running a command.

These are estimates from past results, not betting advice.

# The website

## Put it online

It is free, but the repository has to be public, so anyone can see the site and the code.

1. On GitHub, press **+**, then **New repository**. Name it `nba-picks`, choose **Public**, tick **Add a README file** and create it.
2. Open **Settings**, then **Pages**. Under **Build and deployment**, set **Source** to **GitHub Actions**.
3. Go back to **Code**. Press **Add file**, then **Upload files**. Open this folder on your computer, select everything inside it and drag it in. On a Mac, press Cmd+Shift+. first, or you will miss the hidden `.github` folder. Then press **Commit changes**.
4. Open **Actions**. A run called **Update picks** should be going. It takes about two minutes. If it is not there, choose **Update picks** on the left and press **Run workflow**.

Your site is at `https://YOUR-NAME.github.io/nba-picks/`.

If there is no **Update picks** in Actions, the `.github` folder did not upload. Press **Add file**, then **Create new file**, type `.github/workflows/update.yml` as the name, and paste in what is in that file on your computer.

## Add late news

When someone is ruled out just before a game, for example on @UnderdogNBA:

1. Press **Add late news** on the site. It opens the right page on GitHub.
2. Press **Run workflow**.
3. Type who is out, or paste the tweet. There is a second box for players who are cleared to play.
4. Press the green **Run workflow** button. The site changes in about two minutes.

What you type counts until the NBA's report says he is out or available, or until the game starts. If a name could not be matched, the run shows a red cross and tells you why. To undo a mistake, run it again with **Forget the late news I added earlier** ticked.

## What it does by itself

- **Every 15 minutes** from 10 am to midnight New York time, it reads the NBA's newest injury report and redoes the picks. GitHub sometimes starts these late or skips one. The site shows when it last checked.
- **At tip-off**, a pick locks. Nothing can change it afterwards, and the repository's history shows when each one was saved.
- **Once a day**, at about 7:40 am New York time, final scores come in and past predictions are marked right or wrong.

Games with no pick from before tip-off are **replayed**: worked out afterwards, using only what was known before the game plus who ended up playing. They are counted separately.

## Past predictions

Every past pick is listed next to the real winner and score. You can narrow the list by date, team, right or wrong, and how sure the pick was, in steps of 5 from 50%. Each step shows how often those picks were right, so you can check that picks around 70% come in about 70% of the time. For one day, set **From** and **To** to the same date.

## Sportsbet odds

The site can show Sportsbet's decimal odds next to each pick and update them while the page is open. It is off until you add a key:

1. Sign up at https://the-odds-api.com/ with your email. The free plan gives 500 checks a month. They email you a key.
2. On the site, press **Show Sportsbet odds** and paste the key.

The key stays in that browser. It is not saved to GitHub, so only you see the odds, and you add it once on each device.

- **How often:** on the free plan, about every 4 minutes when a game is within half an hour, every 7 minutes in the few hours before, and less often earlier in the day. It slows down or speeds up to make the month's checks last. The US$30 plan checks every minute.
- **When a price moves,** it flashes orange and the old one is shown beside it. Odds stop at tip-off.
- **No Sportsbet odds right now** means Sportsbet has not priced the game yet, or has taken its price down. That can happen when big news breaks.
- **Big gap** means the odds and the pick are 10 or more points apart. There were 646 games like that in the last seven seasons. The model gave its side 52% on average, the bookmakers gave it 39%, and it won 39%. So treat a big gap as a sign the model is missing something.

The odds never change the picks.

## In the off-season

GitHub pauses scheduled runs if nothing changes in a repository for 60 days, which can happen over the summer. If it does, open **Actions**, choose **Update picks** and switch it back on.

## What is not on it

- **Kalshi's prices.** Its developer agreement does not allow sharing them without written permission. They still show when you run the program on your computer.
- **Live scores.** The results come from a free archive that updates once a day.

# On your computer

## Set up

Unzip the folder first (on Windows: right-click, Extract All). You also need Python 3.11 or newer from https://www.python.org/downloads/. On Windows, tick **Add python.exe to PATH** in the installer.

- **Windows:** double-click `run_windows.bat`. It sets everything up the first time, then shows the next day of games.
- **Mac:** open Terminal, type `bash ` with a space after it, drag `run_mac.command` into the window and press Enter.

The first run takes a few minutes because it installs packages and downloads about 25 MB of game data. After that, each run takes about 15 seconds.

To type commands yourself, open PowerShell or Terminal in this folder and run `pip install -r requirements.txt` once.

## Commands

| Command | What it does |
|---|---|
| `python -m nba today` | Predicts the next day of games |
| `python -m nba today --date 2026-12-28` | Predicts another day. Past days also show the result |
| `python -m nba show TOR GSW` | Predicts one game. Home team first |
| `python -m nba show TOR GSW --out "Stephen Curry"` | Same, with a player ruled out. Use `--in` for the opposite |
| `python -m nba injuries` | Prints the current injury list |
| `python -m nba today --no-odds` | Hides the market prices |
| `python -m nba backtest` | Tests the model on the last three seasons |

Dates are US dates. Tip-off times are shown in your computer's own time zone.

## Reading a prediction

- **Pick:** each team's chance of winning.
- **Score:** the most likely score. Each team's score is off by about 9 points on average, and the total lands in the range shown about 8 times in 10.
- **Market:** what the bookmaker shown on ESPN and the prediction market Kalshi expect. Percentages have the bookmaker's cut removed. They are only a yardstick and never change the pick. "Disagrees" means the market favours the other team.
- **Out / Unsure:** regulars who are out or in doubt, from the injury report.
- **Back?:** regulars who missed their team's last game but are not on the injury list now. They are counted as playing, so check these. Use `--out` if one is wrong.
- **Swing:** how far the home team's chance moves if the players in doubt all play or all sit.

## Injury report

The program looks for injuries in this order:

1. The NBA's official report, which is a new PDF every 15 minutes: https://www.nba.com/players/injury-report
2. A report you saved to your Downloads folder in the last 12 hours. Only files named `Injury-Report_...pdf` are looked at.
3. ESPN's injury feed. This also fills in for teams that have not filed with the NBA yet.

If the NBA's site refuses the automatic download, open the page above, save the newest PDF to Downloads and run the program again. You can also point to a file: `python -m nba today --report "C:\path\to\report.pdf"`.

"Doubtful", "questionable" and "probable" are treated as a 25%, 50% and 75% chance of playing. These are rules of thumb. You can change them near the top of `nba/injuries.py`.

Run it close to tip-off for the most reliable line-ups.

## Market prices

These only show on your computer, not on the website. They come from ESPN's scoreboard and from Kalshi's public price feed. Neither needs an account. If one cannot be reached, the program says so and carries on.

The Kalshi part has been checked against real Kalshi prices for eight games, though not yet through the program's own connection.

# About the model

## How it works

1. **Team ratings** (`nba/features.py`). Attack and defence per 100 possessions, adjusted for opponents, so a fast team does not look better just for playing fast. A Kalman filter keeps a second rating from final margins.
2. **Shot quality.** A second team rating uses the points each shot usually brings from that spot, so a hot or cold shooting night counts less. Garbage time is left out.
3. **Players.** Each player gets two values: one from his box scores, and one from how his team does while he is on court (`nba/impact.py`). If a regular is out, the next man up takes his minutes.
4. **Schedule.** Rest days, back-to-backs, games in the past week and neutral venues.
5. **Ensemble** (`nba/model.py`). Ridge regression, boosted decision trees and logistic regression are blended into one answer.

Each prediction uses only what was known before that game.

## How good is it?

Each season was predicted by a model trained only on earlier seasons. Settings were chosen on seasons up to 2024-25.

| Season | Games | Winners picked | Bookmakers' favourite won | Average miss on margin |
|---|---|---|---|---|
| Last seven seasons | 8,228 | 67.0% | 67.7% | 10.7 points |
| 2025-26 | 1,322 | 68.2% | 68.6% | 11.1 points |
| 2026-27 to 25 December | 458 | 65.5% | 65.9% | 11.1 points |

- When the model said about 75%, it was right 75% of the time.
- These tests used the line-ups that actually played. With only each team's previous line-up, it picked 66.0% over the seven seasons.
- The model and the bookmakers pick different winners in about 8% of games. In those, the bookmakers were right 54% of the time.
- It does not know about trades until a player appears for his new team or on its injury list.

## Data

Box scores, schedules and play-by-play come from the public [sportsdataverse](https://github.com/sportsdataverse) archive of ESPN data. The NBA and ESPN set the terms for using their sites, so keep this personal and non-commercial. ESPN's terms do not allow automatic tools without permission, so the website never contacts ESPN. The program on your computer does when you run it, for the bookmaker's line and as a backup for injuries. Past seasons' play-by-play is already packed into `nba/history`, which saves a download of about 300 MB.
