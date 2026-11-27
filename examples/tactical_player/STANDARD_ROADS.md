# Three-player closing trader with physical road checks

Use `StandardClosingOfferPlayer` for the native three-player base game at 10 points. It runs BID3 with the same trained weights and price limit. Before placing a paid or free road outside setup, a valid edge must be vacant and connect to the player's building or one of their roads through an endpoint free of a rival building. A player may end a road at a rival building when the other endpoint supplies a legal connection. The decision wrapper intersects these checks with the referee's offered choices and applies them to hypothetical road continuations when needed.

The native Catanatron referee executes each move, prices construction, moves resources, resolves domestic offers and confirmations, and awards victory points. The wrapper acts on its own seat. The held-out benchmark also applies the same road check to both opponent seats and the FINISH3 comparator. Setup follows the pinned referee.

## Run the player

With Python 3.12, run these commands in `examples/tactical_player`. Dependency installation needs access to the pinned upstream commit or a local installation of that commit. After installation, gameplay and verification run offline.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/catanatron-play --bot STRICT3=./standard_closing_offer_bot.py --bot FINISH3=./certified_finish_bot.py --players STRICT3,FINISH3,F --num 1 --config-map base --config-vps-to-win 10 --config-discard-limit 7 --config-number-placement official_spiral
```

## Held-out results

Each row below covers the same 112 maps, three seats and three opponent lineups, for 1,008 games per policy. These are local paired win counts. The public upstream leaderboard uses a separate two-player comparison. This package records no league placement.

| Table | FINISH3 wins | Closing-trader wins | Confirmed closing offers |
|---|---:|---:|---:|
| Original pinned comparison (BID3) | 525 | 529 | 35 |
| Physical road check for every seat (STRICT3) | 525 | 529 | 35 |

On the checked table the closing trader proposed 179 closing offers. Each of the 35 confirmed offers ended in a win on that same turn. Compared with FINISH3 on that table, 4 paired losses became wins and 0 wins became losses. The win-rate difference was +0.40 percentage points, with a 95% interval of +0.10 to +0.79 from resampling entire maps.

| Checked table arm | Paid or free roads played outside setup | Decision menus with excluded edges | Excluded edge appearances | Paired rows differing from that arm's original record | Win indicators differing from original |
|---|---:|---:|---:|---:|---:|
| FINISH3 | 15006 | 31 | 31 | 0 | 0 |
| STRICT3 | 14966 | 31 | 31 | 0 | 0 |

An edge can appear in several decision menus. A changed row can differ in final points, offers or its certified sequence while retaining the same winner.

## Verify the package

The default command checks the source and data hashes, the original schedule, all paired scores, the individual closing records, the road-check totals and the whole-map bootstrap interval. `--replay changed` runs both arms whenever either arm's recorded outcome or certificate differs from its published stock run or the two arms have different win indicators (4 paired rows). `--replay all` replays all 2,016 games and compares the actual counters and terminal records. All replays begin with initial placement.

```sh
.venv/bin/python verify_standard_roads.py
PYTHONHASHSEED=0 .venv/bin/python verify_standard_roads.py --replay changed --jobs 4
PYTHONHASHSEED=0 .venv/bin/python verify_standard_roads.py --replay all --jobs 4
```

The benchmark used Catanatron commit `ecf931181b9a65bb4116a2153fb78c16f1438e00`. The strict wrapper has SHA-256 `874fc5f87c7606df811a84866b89181c4685ce38f7f12031e82ad29b64ec306a`. The uncompressed strict report has SHA-256 `7361b83aef4b5e33a57e7dead53ee6cbe396c70bd6581823abf42fdf1ef5eace`. The package manifest lists every shipped source and both earlier reports. [File checksums](STANDARD_ROADS.sha256) · [Strict numeric report](artifacts/three-player-standard-roads.json.gz) · [Original BID3 trial](CLOSING_OFFERS.md) · [Original FINISH3 trial](THREE_PLAYER.md)
