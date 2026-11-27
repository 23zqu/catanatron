"""Verify domestic closing-bid trials or replay their two policies through terminal positions."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random

from catanatron.serialization import action_to_json
from catanatron.state_functions import get_actual_victory_points
from closing_offer_bot import ClosingOfferPlayer
from verify_three_player import CertifiedFinishPlayer, COLORS, LINEUPS, Weights, game_for, map_digest, require


HERE = Path(__file__).resolve().parent
SPLITS = {"development": (2**218 + 27112026, 24), "holdout": (2**222 + 27112026, 112)}


def replay(task):
    name, row = task
    board, seat = int(row["board"]), row["seat"]
    color = COLORS[(board + seat) % 3]
    weights = Weights.load(HERE / "weights-3p-tactical.json")
    for key, archived in row["results"].items():
        cap = int(key)
        subject = ClosingOfferPlayer(color) if cap else CertifiedFinishPlayer(color)
        if cap:
            subject.price_cap = cap
        game = game_for(board, seat, row["lineup"], (board - SPLITS[name][0]) % 2, subject, weights)
        require(map_digest(game) == row["layout"], "initial map differs")
        winner = game.play()
        require(winner is not None, "unfinished replay")
        event = None
        if cap and subject.closed:
            turn, offset, terms, line = subject.closed
            suffix = game.state.action_records[offset:]
            require(tuple(r.action for r in suffix[1:]) == line and game.state.num_turns == turn and winner == color,
                    "accepted proposal did not win exactly as planned")
            require(tuple(suffix[0].action.value[:10]) == terms, "contract terms changed")
            event = {"turn":turn, "offset":offset, "confirmed_action":action_to_json(suffix[0].action),
                     "builds":[action_to_json(a) for a in line]}
        readback = {"won":int(winner == color), "offers":subject.closing_offers if cap else 0,
                    "closed":int(event is not None), "final_vp":get_actual_victory_points(game.state, color),
                    "evidence":event}
        require(json.loads(json.dumps(readback)) == archived, f"mismatch {name}, {board}, {seat}, {row['lineup']}, {key}")
    return len(row["results"])


def audit(name, report):
    start, boards = SPLITS[name]
    rows = report["rows"]
    expected = {(str(start + i), s, l) for i in range(boards) for s in range(3) for l in LINEUPS}
    require(len(rows) == len(expected) and {(r["board"],r["seat"],r["lineup"]) for r in rows} == expected,
            "missing or repeated schedule entries")
    layouts = {}
    for row in rows:
        require(row["layout"] == layouts.setdefault(row["board"], row["layout"]), "map changed between seats")
    require(len(set(layouts.values())) == boards, "repeated map")
    for k, metrics in report["overall"].items():
        delta = Counter()
        for row in rows:
            delta[row["board"]] += row["results"][k]["won"] - row["results"]["0"]["won"]
        for cap, label in (("0","incumbent"),(k,"learned")):
            require(sum(r["results"][cap]["won"] for r in rows) == metrics[label]["won"], "win total mismatch")
        pairs = [(r["results"]["0"], r["results"][k]) for r in rows]
        require(sum(int(n["won"] > o["won"]) for o,n in pairs) == metrics["turnarounds"], "turnaround count mismatch")
        require(sum(int(n["won"] < o["won"]) for o,n in pairs) == metrics["regressions"], "regression count mismatch")
        for _, new in pairs:
            require(bool(new["evidence"]) == bool(new["closed"]), "missing trading proof")
            if new["closed"]:
                require(new["won"] and new["final_vp"] >= 10 and new["evidence"]["builds"], "invalid trading proof")
        require(sum(n["closed"] for _,n in pairs) == metrics["same_turn_confirmed"], "closing count mismatch")
        require(sum(n["offers"] for _,n in pairs) == metrics["closing_offers"], "bid count mismatch")
        rng = Random(5749112)
        groups = list(delta.values())
        draws = sorted(sum(rng.choices(groups, k=boards)) for _ in range(10000))
        require([100*draws[i]/len(rows) for i in (249,9749)] == metrics["board_bootstrap_95pct_pp"],
                "whole-board bootstrap mismatch")
    return set(layouts.values())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--replay", choices=("changed", "all"))
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()
    if args.replay and os.getenv("PYTHONHASHSEED") != "0":
        ap.error("set PYTHONHASHSEED=0 to replay")
    path = HERE / "artifacts/three-player-closing-offers.json.gz"
    archive = json.loads(gzip.decompress(path.read_bytes()))
    seen = set()
    tasks = []
    for name, data in archive.items():
        for f in ("agent.py","certified_finish_bot.py","closing_offer_bot.py","catanatron_bot.py","weights-3p-tactical.json","requirements.txt"):
            body = (HERE/f).read_bytes()
            if f == "requirements.txt":
                # The training workspace ended this file with an additional blank line.
                body = body.rstrip(b"\n") + b"\n\n"
            require(sha256(body).hexdigest() == data["files"][f], "source identity: " + f)
        maps = audit(name, data)
        require(not seen.intersection(maps), "overlap between training and holdout")
        seen.update(maps)
        print(name, data["overall"], flush=True)
        for row in data["rows"]:
            changed = len({r["won"] for r in row["results"].values()}) > 1
            if args.replay == "all" or (args.replay == "changed" and changed):
                tasks.append((name, row))
    if tasks:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            print("Independently replayed", sum(pool.map(replay, tasks)), "complete games.")


if __name__ == "__main__":
    main()
