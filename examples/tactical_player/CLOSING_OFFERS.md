# Three-player trader with closing offers

BID3 is a native three-player base-game player. It inherits the certified FINISH3 trader and its trained parameters. At eight or nine points, just before passing the turn, it can propose a trade that pays for a winning sequence of builds. The proposal names the cards and quantities. It can pay up to five spare cards and ask for up to three missing cards. It never assumes a rival will accept. If a rival accepts, it confirms the exact terms and executes the verified builds. The underlying referee uses the public board and bank and the player's own hand.

## Run the player

Use Python 3.12. From this directory install the dependencies and run three games against FINISH3 and the stock value-function opponent.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/catanatron-play --bot BID3=./closing_offer_bot.py --bot FINISH3=./certified_finish_bot.py --players BID3,FINISH3,F --num 3 --config-map base --config-vps-to-win 10 --config-discard-limit 7 --config-number-placement official_spiral
```

## Training and held-out results

On 24 development boards in three seats against each of three lineups, the model selected a maximum price of five surplus cards. It closed 12 winning trades. Caps of two and five tied on wins; the five-card cap closed one more game immediately. The cap was fixed for the separate 112-board evaluation.

BID3 won **529/1008** held-out games. The previously released FINISH3 won **525/1008** on the same boards and seats. The paired difference was +0.40 percentage points (95% whole-board bootstrap interval +0.10 to +0.79). 4 losses turned into wins and 0 wins turned into losses. Of 179 extra closing offers, 35 were confirmed and all those games ended in the stated build sequence on that turn. Ordinary, earlier-round domestic offers are excluded from this count.

| Holdout opponents | FINISH3 wins | BID3 wins | Paired games |
| --- | ---: | ---: | ---: |
| Two frozen traders | 118 | 120 | 336 |
| Stock value function and a bargaining bot | 237 | 238 | 336 |
| Depth-two search and a frozen trader | 170 | 171 | 336 |

In one held-out game the player offered 2 wool + 3 grain for 2 brick, then played BUILD_ROAD [7, 24], BUILD_ROAD [0, 1] to win that turn. The old strategy lost the paired game.

The native three-seat trial uses the same comparison referee and stock-search adapters as the previous release. The official hosted practice server supports only bank and port trades. The recorded online games and the upstream two-player leaderboard submission are separate evaluations.

## Verify the games

The archive contains both training caps, the frozen held-out cap and the full schedule. The default check validates source identities, recomputes the aggregate win counts and paired whole-board bootstrap interval, and verifies the evidence for every confirmed closing offer. Replays run from initial placement to a terminal position and compare the scores, offer counts, terms and certified builds with the archived row.

```sh
.venv/bin/python verify_closing_offers.py
PYTHONHASHSEED=0 .venv/bin/python verify_closing_offers.py --replay changed --jobs 4
PYTHONHASHSEED=0 .venv/bin/python verify_closing_offers.py --replay all --jobs 4
```

[Prior FINISH3 results](THREE_PLAYER.md) · [Full closing-offer results](artifacts/three-player-closing-offers.json.gz)
