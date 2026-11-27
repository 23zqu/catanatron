"""Audit and optionally replay the three-player physical-road holdout from its initial maps."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random

import catanatron
from catanatron.models.enums import ActionType
from catanatron.serialization import action_to_json
from catanatron.state_functions import get_actual_victory_points

from standard_closing_offer_bot import StandardClosingOfferPlayer, legal_position, valid_road
from verify_closing_offers import SPLITS, audit as audit_stock_schedule
from verify_three_player import COLORS, CertifiedFinishPlayer, Weights, game_for, map_digest, require


HERE = Path(__file__).resolve().parent
STRICT = HERE / "artifacts" / "three-player-standard-roads.json.gz"
STOCK = HERE / "artifacts" / "three-player-closing-offers.json.gz"
MANIFEST = HERE / "STANDARD_ROADS.sha256"
ENGINE_SHA = "d17c64ace107eae861082e75fdeda02c8f18b9f029e377881987ab768f89e7b2"
ARMS = (("incumbent", "0"), ("learned", "5"))
COUNT_FIELDS = ("menus_with_extra_edges", "removed_edges", "paid_or_free_roads_checked")


def verify_files():
    for entry in MANIFEST.read_text().splitlines():
        expected, relative = entry.split("  ", 1)
        require(sha256((HERE / relative).read_bytes()).hexdigest() == expected, f"changed package file: {relative}")
    package = Path(catanatron.__file__).resolve().parent
    computed = sha256()
    for file in sorted(package.rglob("*.py")):
        computed.update(file.relative_to(package).as_posix().encode() + b"\0")
        computed.update(file.read_bytes() + b"\0")
    require(computed.hexdigest() == ENGINE_SHA, "installed Catanatron sources differ from requirements.txt")


def changed(row):
    return (any(row[arm + "_changed_vs_archived"] for arm, _ in ARMS)
            or row["incumbent"]["won"] != row["learned"]["won"])


def audit(report, stock):
    audit_stock_schedule("holdout", stock)
    raw_stock = (json.dumps(stock, separators=(",", ":")) + "\n").encode()
    require(sha256(raw_stock).hexdigest() == report["stock_archive_sha256"], "different stock holdout")
    for file in ("standard_closing_offer_bot.py", "closing_offer_bot.py", "certified_finish_bot.py"):
        require(sha256((HERE / file).read_bytes()).hexdigest() == report["files"][file], f"model identity: {file}")
    key = lambda r: (r["board"], r["seat"], r["lineup"])
    prior = {key(r): r for r in stock["rows"]}
    rows = report["rows"]
    require(len(rows) == len(prior) == 1008 and {key(r) for r in rows} == set(prior), "different holdout seats")
    delta = defaultdict(int)
    scores = {arm: Counter() for arm, _ in ARMS}
    for row in rows:
        old = prior[key(row)]
        require(old["layout"] == row["layout"], f"map mismatch: {key(row)}")
        for arm, cap in ARMS:
            current = row[arm]
            previous = old["results"][cap]
            require(row[arm + "_stock_won"] == previous["won"]
                    and row[arm + "_changed_vs_archived"] == (current != previous), "stock comparison mismatch")
            require(current["won"] in (0, 1) and current["closed"] in (0, 1), "invalid outcome")
            proof = current["evidence"]
            require(bool(proof) == bool(current["closed"]), "missing closing proof")
            if proof:
                require(current["won"] and current["final_vp"] >= 10 and proof["builds"]
                        and proof["confirmed_action"][1] == "CONFIRM_TRADE", "invalid closing proof")
            s = scores[arm]
            s["wins"] += current["won"]
            s["confirmed"] += current["closed"]
            s["offers"] += current["offers"]
            s["rows_differing_from_stock"] += current != previous
            checks = row[arm + "_road_checks"]
            require(set(checks) <= set(COUNT_FIELDS) and all(isinstance(v, int) and v >= 0 for v in checks.values()),
                    "invalid road check count")
            require(checks.get("menus_with_extra_edges", 0) <= checks.get("removed_edges", 0), "illegal menu totals")
            for name in COUNT_FIELDS:
                s[name] += checks.get(name, 0)
        delta[row["board"]] += row["learned"]["won"] - row["incumbent"]["won"]
    for arm, _ in ARMS:
        require(scores[arm]["wins"] == report["summary"][arm]["won"], "win total mismatch")
        for field in (*COUNT_FIELDS, "rows_differing_from_stock"):
            require(scores[arm][field] == report["geometry"][arm].get(field, 0), f"geometry total: {field}")
    boards = list(delta.values())
    rng = Random(5749112)
    draws = sorted(sum(rng.choices(boards, k=len(boards))) for _ in range(10000))
    summary = report["summary"]
    require(len(boards) == 112 and summary["games_per_policy"] == len(rows), "invalid schedule size")
    require(100 * sum(boards) / len(rows) == summary["win_diff_pp"], "win difference mismatch")
    require([100 * draws[i] / len(rows) for i in (249, 9749)] == summary["board_bootstrap_95pct_pp"],
            "paired whole-board bootstrap interval mismatch")
    return scores


def replay(row):
    board, seat = int(row["board"]), row["seat"]
    color = COLORS[(board + seat) % 3]
    reverse = (board - SPLITS["holdout"][0]) % 2
    weights = Weights.load(HERE / "weights-3p-tactical.json")
    for arm, cap in ARMS:
        player = StandardClosingOfferPlayer(color) if cap == "5" else CertifiedFinishPlayer(color)
        game = game_for(board, seat, row["lineup"], reverse, player, weights)
        require(map_digest(game) == row["layout"], "replay starting map differs")
        counts = Counter()

        def decide(actor, referee, actions):
            if referee.state.is_initial_build_phase:
                return actor.decide(referee, actions)
            view, clean = legal_position(referee, actor.color, actions)
            counts["menus_with_extra_edges"] += len(clean) < len(actions)
            counts["removed_edges"] += len(actions) - len(clean)
            selected = actor.decide(view, clean)
            if selected.action_type == ActionType.BUILD_ROAD:
                require(selected in clean and valid_road(referee.state.board, actor.color, selected.value),
                        "actor selected a disconnected road")
                counts["paid_or_free_roads_checked"] += 1
            return selected

        winner = game.play(decide_fn=decide)
        require(winner is not None, "unfinished replay")
        event = None
        if cap == "5" and player.closed:
            turn, offset, terms, plan = player.closed
            suffix = game.state.action_records[offset:]
            require(winner == color and turn == game.state.num_turns and tuple(r.action for r in suffix[1:]) == plan,
                    "confirmed build sequence diverged")
            require(tuple(suffix[0].action.value[:10]) == terms, "confirmed terms diverged")
            event = {"turn": turn, "offset": offset, "confirmed_action": action_to_json(suffix[0].action),
                     "builds": [action_to_json(a) for a in plan]}
        result = {"won": int(winner == color), "offers": player.closing_offers if cap == "5" else 0,
                  "closed": int(event is not None), "final_vp": get_actual_victory_points(game.state, color),
                  "evidence": event}
        label = f"{row['board']}/{seat}/{row['lineup']}/{arm}"
        require(json.loads(json.dumps(result)) == row[arm], "terminal state mismatch at " + label)
        require(dict(counts) == row[arm + "_road_checks"], "road checks mismatch at " + label)
    return 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", choices=("changed", "all"), help="Replay selected board, seat and opponent combinations.")
    p.add_argument("--jobs", type=int, default=3)
    opts = p.parse_args()
    if opts.jobs < 1 or (opts.replay and os.environ.get("PYTHONHASHSEED") != "0"):
        p.error("use positive --jobs and PYTHONHASHSEED=0 for replays")
    verify_files()
    with gzip.open(STOCK, "rt") as f:
        stock = json.load(f)["holdout"]
    with gzip.open(STRICT, "rt") as f:
        report = json.load(f)
    summary = audit(report, stock)
    print(json.dumps(summary, sort_keys=True), flush=True)
    rows = report["rows"]
    if opts.replay:
        selected = rows if opts.replay == "all" else [r for r in rows if changed(r)]
        with ProcessPoolExecutor(opts.jobs) as pool:
            print("Replayed and verified", sum(pool.map(replay, selected)), "complete games on",
                  len(selected), "board, seat and opponent combinations.", flush=True)


if __name__ == "__main__":
    main()
