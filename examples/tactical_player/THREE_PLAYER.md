# Three-player trader with certified finishes

FINISH3 plays three-player base CATAN to 10 points. It uses the original trader for opening placement, construction and domestic negotiation. At 8 or 9 points, it can change an action when it proves a win in the current turn. The check uses the public board, exact bank counts and the player's own cards. It can combine roads, settlements, cities, bank or port trades and playable development cards. It never needs a future roll, card draw, theft outcome or rival reply to complete a certificate.

## Play locally

Use Python 3.12 and Git. From this directory, install the pinned dependencies and play against the original trader and Catanatron's value-function player.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/catanatron-play --bot FINISH3=./certified_finish_bot.py --bot TRADE3=./catanatron_bot.py --players FINISH3,TRADE3,F --num 3 --config-map base --config-vps-to-win 10 --config-discard-limit 7 --config-number-placement official_spiral
```

The native referee can supply the exact bank and verify resource conservation. The hosted practice site's estimated-bank view falls back to its original strategy. The bounded search may miss a winning line.

## Paired results

On 144 independent holdout boards, FINISH3 won **670/1,296 games (51.70%)** and the original trader won **658/1,296 (50.77%)**. The paired difference was +0.93 percentage points, with a 95% whole-board bootstrap interval of +0.46 to +1.47. Each board was used in all three seats against all three lineups. Both players used the same board, seat and initial random state within a pair.

| Holdout lineup | Paired games | Original wins | FINISH3 wins |
| --- | ---: | ---: | ---: |
| Two frozen original traders | 432 | 151 | 158 |
| Value-function player and default negotiator | 432 | 312 | 313 |
| Depth-2 AlphaBeta and frozen original trader | 432 | 195 | 199 |

All 245 holdout interventions ended the game on the same turn with the certified sequence and unchanged referee random state. Twelve baseline losses became wins. Zero baseline wins became losses. In the other 1,051 pairs the full action and chance histories matched. Development used 24 separate boards and 216 pairs, with 106 wins for FINISH3 and 104 for the original trader.

For example, the third seat on holdout board index 71 (zero-based) had 8 total points. The bank held 13 wheat and the player held one. Monopoly therefore collected exactly five wheat in total. The player traded three brick and three wheat for two ore, built road (3, 4), upgraded node 5 and settled node 3. The original trader played Road Building and eventually finished with 6 points. Both continuations began from the same position.

## Check the record

The archive contains one row per board, seat and lineup, including the actual decisions and final points for each intervention. The default command verifies file identities, checks the two disjoint map schedules and recalculates the paired totals and bootstrap intervals. Replay mode runs both policies using the pinned referee and verifies the selected rows against the archive. All commands run offline once dependencies are installed.

```sh
.venv/bin/python verify_three_player.py
PYTHONHASHSEED=0 .venv/bin/python verify_three_player.py --replay turnarounds --jobs 3
PYTHONHASHSEED=0 .venv/bin/python verify_three_player.py --replay all --jobs 3
```

The turnaround replay covers 14 pairs across development and holdout. Full replay covers all 1,512 pairs. The comparison harness checks domestic offer affordability, skips an erroneous prompt for a player to answer its own offer and recognizes terminal points on the turn owner's turn. The search opponents have separate random streams and explicit deterministic transitions for domestic trade replies. The CLI example above uses the native CLI referee. [Compressed match records](artifacts/three-player-finish.json.gz) · [Verification and replay script](verify_three_player.py)
