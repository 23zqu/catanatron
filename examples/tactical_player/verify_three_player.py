"""Check the archived paired scores or replay selected games with the pinned Catanatron referee."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import os

from catanatron import Color, Game, Player
from catanatron.apply_action import reset_trading_state
from catanatron.game import GameObserver
from catanatron.models.actions import generate_playable_actions
from catanatron.models.decks import freqdeck_contains
from catanatron.models.enums import RESOURCES, ActionPrompt, ActionType
from catanatron.players.minimax import AlphaBetaPlayer
from catanatron.players.tree_search_utils import DETERMINISTIC_ACTIONS
from catanatron.players.value import ValueFunctionPlayer
from catanatron.serialization import action_record_to_json, action_to_json, map_to_json
from catanatron.state_functions import get_actual_victory_points, get_player_freqdeck, get_visible_victory_points

from agent import CatanAgent, Weights, action_order
from certified_finish_bot import CertifiedFinishPlayer, verify


HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / "artifacts" / "three-player-finish.json.gz"
COLORS = tuple(Color)
LINEUPS = {"mirror": ("incumbent", "incumbent"), "mixed": ("value", "negotiator"),
          "search": ("alphabeta", "incumbent")}
SCHEDULE = {"development": (2**189 + 20261127, 24), "holdout": (2**193 + 20261127, 144)}


class BaseGame(Game):
    def execute(self, action, validate_action=True, action_record=None):
        if validate_action and action.action_type == ActionType.OFFER_TRADE:
            slots = len(RESOURCES)
            if (
                action.color != self.state.current_color()
                or not isinstance(action.value, tuple)
                or len(action.value) != 2 * slots
                or any(type(count) is not int or count < 0 for count in action.value)
                or not freqdeck_contains(
                    get_player_freqdeck(self.state, action.color), action.value[:slots]
                )
                or not any(move.action_type == ActionType.END_TURN for move in self.playable_actions)
            ):
                raise ValueError(f"Invalid trade offer {action}")
        record = super().execute(action, validate_action, action_record)
        state = self.state
        if (
            state.current_prompt == ActionPrompt.DECIDE_TRADE
            and state.current_player_index == state.current_turn_index
        ):
            # The upstream response iterator can return to the proposer before
            # visiting the last opponents. Skip that seat without recording a reply.
            if state.current_turn_index + 1 < len(state.colors):
                state.current_player_index += 1
            elif any(state.acceptees):
                state.current_prompt = ActionPrompt.DECIDE_ACCEPTEES
            else:
                reset_trading_state(state)
                state.current_prompt = ActionPrompt.PLAY_TURN
            self.playable_actions = generate_playable_actions(state)
        return record

    def winning_color(self):
        # The game ends when the turn owner has enough points, even if a
        # different player is currently responding to a discard or trade.
        color = self.state.colors[self.state.current_turn_index]
        if get_actual_victory_points(self.state, color) >= self.vps_to_win:
            return color
        return None


class SearchOpponent(Player):
    def __init__(self, color, seed, engine):
        super().__init__(color)
        self.random = Random(seed)
        self.engine = engine(color)

    def decide(self, game, playable_actions):
        if len(playable_actions) == 1:
            return playable_actions[0]
        # The upstream search shares the state's RNG between copied positions.
        # Let it sample on an independent stream so it cannot move the real dice.
        position = game.copy()
        position.random = position.state.random = self.random
        position.playable_actions = sorted(playable_actions, key=action_order)
        return self.engine.decide(position, position.playable_actions)
    

def make_opponent(kind, color, seed):
    if isinstance(kind, Weights):
        return CatanAgent(color, kind, negotiate=True)
    if kind == "negotiator":
        return CatanAgent(color, negotiate=True)
    if kind == "value":
        return SearchOpponent(color, seed, ValueFunctionPlayer)
    if kind == "alphabeta":
        DETERMINISTIC_ACTIONS.update((ActionType.ACCEPT_TRADE, ActionType.REJECT_TRADE,
                                     ActionType.CONFIRM_TRADE, ActionType.CANCEL_TRADE))
        return SearchOpponent(color, seed, AlphaBetaPlayer)
    raise ValueError(kind)


def game_for(seed, seat, profile, reverse, subject, weights):
    colors = COLORS[:3]
    shift = (seed + seat) % 3
    colors = colors[shift:] + colors[:shift]
    styles = LINEUPS[profile][::-1] if reverse else LINEUPS[profile]
    players = [subject] + [make_opponent(weights if kind == "incumbent" else kind, color, seed ^ j)
                           for j, (color, kind) in enumerate(zip(colors[1:], styles), 1)]
    offset = Random(seed).sample(range(3), 3)[seat]
    if offset:
        players = players[-offset:] + players[:-offset]
    game = BaseGame(players, seed=seed, discard_limit=7, vps_to_win=10, friendly_robber=False,
                    number_placement="official_spiral")
    if game.state.colors[seat] != subject.color:
        raise RuntimeError("seat schedule mismatch")
    return game


def map_digest(game):
    data = json.dumps(map_to_json(game.state.board.map), sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def history_digest(records):
    encoded = [action_record_to_json(r) for r in records]
    return sha256(json.dumps(encoded, separators=(",", ":")).encode()).hexdigest()


class CertificateAudit(GameObserver):
    def __init__(self, player):
        self.player = player
        self.expected = ()
        self.random_before = None
        self.details = None

    def step(self, game, action):
        event = self.player.certificate_event
        if event is None:
            return
        s, c = game.state, self.player.color
        if self.details is None:
            line = (action,) + self.player.pending
            if verify(game, c, game.playable_actions, line, aggregate_seat=1) != line:
                raise RuntimeError("certificate depends on the hypothetical allocation of rival resources")
            self.random_before = s.random.getstate()
            self.expected = line
            self.details = {**event, "own_hand": get_player_freqdeck(s,c), "bank": list(s.resource_freqdeck),
                            "public_scores": {r.value: get_visible_victory_points(s,r) for r in s.colors},
                            "resource_order": ["WOOD", "BRICK", "SHEEP", "WHEAT", "ORE"],
                            "prior_actions_sha256": history_digest(s.action_records)}
        index = len(s.action_records) - event["offset"]
        if s.num_turns != event["turn"] or index >= len(self.expected) or action != self.expected[index]:
            raise RuntimeError("actual continuation differs from the certificate")

    def audit_end(self, game):
        if self.details:
            event = self.details
            past = game.state.action_records[event["offset"]:]
            if (game.winning_color() != self.player.color or game.state.num_turns != event["turn"]
                    or game.state.random.getstate() != self.random_before or
                    [action_to_json(r.action) for r in past] != event["line"]):
                raise RuntimeError("intervention did not finish exactly as certified")
            event["final_vp"] = get_actual_victory_points(game.state, self.player.color)
            if event["final_vp"] < 10:
                raise RuntimeError("insufficient terminal points")


def pair(task):
    stage, i, seat, lineup, weights = task
    board = SCHEDULE[stage][0] + i
    c = COLORS[(board+seat)%3]
    ordinary = CatanAgent(c, weights, negotiate=True)
    challenger = CertifiedFinishPlayer(c)
    first = game_for(board, seat, lineup, i%2, ordinary, weights)
    second = game_for(board, seat, lineup, i%2, challenger, weights)
    layout = map_digest(first)
    if layout != map_digest(second) or not challenger.standard:
        raise RuntimeError("paired standard map mismatch")
    audit = CertificateAudit(challenger)
    second.watch(audit)
    ordinary_actions = {}

    def record_decision(actor, game, options):
        action = actor.decide(game, options)
        if actor is ordinary:
            # Some referee records populate action.value with the card after an unknown draw.
            # The comparator is the action selected by the policy before referee resolution.
            ordinary_actions[len(game.state.action_records)] = action_to_json(action)
        return action

    original_winner = first.play(decide_fn=record_decision)
    winner = second.play()
    if original_winner is None or winner is None:
        raise RuntimeError("unfinished game")
    audit.audit_end(second)
    event = audit.details
    ref, actual = first.state.action_records, second.state.action_records
    if event:
        pivot = event["offset"]
        if ref[:pivot] != actual[:pivot] or ordinary_actions.get(pivot) != event["ordinary"]:
            mismatch = next((j for j, (u, v) in enumerate(zip(ref[:pivot], actual[:pivot])) if u != v), None)
            raise RuntimeError(f"baseline mismatch at {board}/{seat}/{lineup}: intervention={pivot}, first_difference={mismatch}, " 
                               f"baseline_action={ordinary_actions.get(pivot)}, expected={event['ordinary']}")
        event["ordinary_final_vp"] = get_actual_victory_points(first.state,c)
        event["ordinary_winner"] = original_winner.value
    elif ref != actual:
        raise RuntimeError("changed an action or chance result without a certificate")
    return {"board": str(board), "layout": layout, "seat": seat, "lineup": lineup, "color": c.value,
            "incumbent_won": int(original_winner == c), "candidate_won": int(winner == c),
            "certificate": event}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_split(name, split):
    first_seed, boards = SCHEDULE[name]
    require((int(split["first_seed"]), split["boards"]) == (first_seed, boards), "split schedule changed")
    rows = split["rows"]
    expected = {(str(first_seed + i), seat, lineup)
                for i in range(boards) for seat in range(3) for lineup in LINEUPS}
    observed = {(r["board"], r["seat"], r["lineup"]) for r in rows}
    require(observed == expected and len(rows) == len(expected), "missing or repeated match")
    layouts, returns = {}, Counter()
    incumbent = candidate = interventions = improved = regressed = 0
    for r in rows:
        seed, seat, layout = r["board"], r["seat"], r["layout"]
        require(layout == layouts.setdefault(seed, layout), "one seed generated different maps")
        require(r["color"] == COLORS[(int(seed) + seat) % 3].value, "player seat mismatch")
        old, new, event = r["incumbent_won"], r["candidate_won"], r["certificate"]
        require(old in (0, 1) and new in (0, 1), "invalid win indicator")
        if event is None:
            require(old == new, "win changed without a recorded certificate")
        else:
            require(new and event["start_vp"] in (8, 9) and event["final_vp"] >= 10, "invalid certified win")
            require(event["line"] and event["line"][0] != event["ordinary"], "missing changed decision")
            interventions += 1
        incumbent += old
        candidate += new
        improved += int(new > old)
        regressed += int(new < old)
        returns[seed] += new - old
    require(len(set(layouts.values())) == boards, "repeated map layout")
    rng = Random(5749112)
    delta = list(returns.values())
    draws = sorted(sum(rng.choices(delta, k=boards)) for _ in range(10000))
    summary = {"boards": boards, "pairs": len(rows), "incumbent_wins": incumbent,
               "candidate_wins": candidate, "interventions": interventions,
               "losses_to_wins": improved, "wins_to_losses": regressed,
               "delta_pp": 100 * (candidate - incumbent) / len(rows),
               "board_bootstrap_95pct_pp": [100 * draws[i] / len(rows) for i in (249, 9749)]}
    return summary, set(layouts.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", choices=("turnarounds", "all"),
                        help="Run matching games and compare their complete archived rows.")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.replay and os.environ.get("PYTHONHASHSEED") != "0":
        parser.error("set PYTHONHASHSEED=0 before launching a replay")
    with gzip.open(ARCHIVE, "rt", encoding="utf-8") as stream:
        data = json.load(stream)
    require(data["format_version"] == 1 and set(data["splits"]) == set(SCHEDULE), "unknown record format")
    for filename, expected in data["source_sha256"].items():
        require(sha256((HERE / filename).read_bytes()).hexdigest() == expected, f"changed source {filename}")
    seen_maps, cases = set(), []
    for name in SCHEDULE:
        split = data["splits"][name]
        summary, layouts = check_split(name, split)
        require(not (seen_maps & layouts), "development and holdout maps overlap")
        seen_maps.update(layouts)
        print(name, json.dumps(summary, sort_keys=True), flush=True)
        if args.replay:
            cases.extend((name, r) for r in split["rows"] if args.replay == "all" or
                         r["candidate_won"] > r["incumbent_won"])
    if not args.replay:
        return
    weights = Weights.load(HERE / "weights-3p-tactical.json")
    tasks = [(name, int(r["board"]) - SCHEDULE[name][0], r["seat"], r["lineup"], weights)
             for name, r in cases]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for i, (actual, (_, expected)) in enumerate(zip(pool.map(pair, tasks), cases, strict=True), 1):
            require(actual == expected, f"row mismatch at {expected['board']}/{expected['seat']}/{expected['lineup']}")
            if i % 108 == 0 or i == len(cases):
                print(f"Replayed and checked {i}/{len(cases)} pairs", flush=True)


if __name__ == "__main__":
    main()
