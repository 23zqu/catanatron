"""Opt-in Catanatron three-player bot. Override the frozen trader only with a verified 10 VP line."""

from collections import defaultdict
from itertools import product
from pathlib import Path

from catanatron import Game
from catanatron.models.actions import generate_playable_actions
from catanatron.models.decks import CITY_COST_FREQDECK, ROAD_COST_FREQDECK, SETTLEMENT_COST_FREQDECK
from catanatron.models.enums import RESOURCES, ROAD, SETTLEMENT, Action, ActionPrompt, ActionType
from catanatron.models.map import BASE_MAP_TEMPLATE
from catanatron.models.player import Player
from catanatron.serialization import action_to_json
from catanatron.sources import load_module
from catanatron.state import PLAYER_INITIAL_STATE, State
from catanatron.state_functions import get_actual_victory_points, get_largest_army, get_longest_road_color


base = load_module(str(Path(__file__).with_name("catanatron_bot.py")))
A = ActionType
SAFE = {A.BUILD_CITY, A.BUILD_SETTLEMENT, A.BUILD_ROAD, A.MARITIME_TRADE, A.PLAY_MONOPOLY,
        A.PLAY_YEAR_OF_PLENTY, A.PLAY_ROAD_BUILDING, A.PLAY_KNIGHT_CARD}


class NoChance:
    def __getattr__(self, name):
        raise RuntimeError(f"randomness forbidden in deterministic certificate: {name}")


def masked_referee(game, color, *, aggregate_seat=0):
    """Construct a new referee using public board/bank and own data. Never copy the real game."""
    src = game.state
    g = Game([Player(c) for c in src.colors], seed=0, catan_map=src.board.map,
             discard_limit=src.discard_limit, friendly_robber=src.friendly_robber, vps_to_win=10)
    s = g.state
    s.colors = tuple(src.colors)
    s.players = [Player(c) for c in s.colors]
    s.color_to_index = {c: i for i, c in enumerate(s.colors)}
    s.board = src.board.copy()
    s.resource_freqdeck, s.development_listdeck = list(src.resource_freqdeck), []
    s.random = g.random = NoChance()
    s.current_prompt = src.current_prompt
    s.current_player_index, s.current_turn_index = src.current_player_index, src.current_turn_index
    s.num_turns = src.num_turns
    s.is_initial_build_phase = False
    s.is_road_building, s.free_roads_available = src.is_road_building, src.free_roads_available
    s.buildings_by_color = {c: defaultdict(list) for c in s.colors}
    for n, (owner, kind) in s.board.buildings.items():
        s.buildings_by_color[owner][kind].append(n)
    for (a, b), owner in s.board.roads.items():
        if a < b:
            s.buildings_by_color[owner][ROAD].append((a, b))
    fields = ("VICTORY_POINTS", "HAS_ROAD", "HAS_ARMY", "LONGEST_ROAD_LENGTH", "PLAYED_KNIGHT",
              "ROADS_AVAILABLE", "SETTLEMENTS_AVAILABLE", "CITIES_AVAILABLE")
    own = s.color_to_index[color]
    for i in range(3):
        for key in (PLAYER_INITIAL_STATE if i == own else fields):
            name = f"P{i}_{key}"
            s.player_state[name] = src.player_state[name]
        if i != own:
            s.player_state[f"P{i}_ACTUAL_VICTORY_POINTS"] = s.player_state[f"P{i}_VICTORY_POINTS"]
    # On the standard base board the bank + own holdings determine the TOTAL taken
    # by monopoly. No other allowed action depends on which rival held the cards.
    other = [i for i in range(3) if i != own][aggregate_seat]
    for j, resource in enumerate(RESOURCES):
        count = 19 - s.resource_freqdeck[j] - s.player_state[f"P{own}_{resource}_IN_HAND"]
        if not 0 <= count <= 19:
            raise ValueError("non-base resource inventory")
        s.player_state[f"P{other}_{resource}_IN_HAND"] = count
    g.playable_actions = generate_playable_actions(s)
    return g


def public_road_length(board, color):
    """Longest edge-simple trail. A rival building can terminate a road but cannot be crossed."""
    graph = defaultdict(list)
    edges = [(a, b) for (a, b), owner in board.roads.items() if a < b and owner == color]
    for i, (a, b) in enumerate(edges):
        bit = 1 << i
        graph[a].append((b, bit))
        graph[b].append((a, bit))

    def longest(node, used):
        if used and board.is_enemy_node(node, color):
            return 0
        return max((1 + longest(other, used | bit) for other, bit in graph[node] if not used & bit), default=0)

    return max((longest(n, 0) for n in graph), default=0)


def verify(game, color, legal, line, *, aggregate_seat=0):
    if not line or line[0] not in legal or any(a.action_type not in SAFE or a.color != color for a in line):
        return ()
    g = masked_referee(game, color, aggregate_seat=aggregate_seat)
    result = []
    for action in line:
        s = g.state
        if s.current_color() != color or action not in g.playable_actions:
            return ()
        old_road_owner = get_longest_road_color(s)
        g.execute(action)
        new_road_owner = get_longest_road_color(s)
        if old_road_owner != new_road_owner:
            # Skip a split-road transfer, including ambiguous tie semantics. A road title
            # counts only when a newly placed road strictly beats every rival and reaches five.
            if action.action_type != A.BUILD_ROAD or new_road_owner != color:
                return ()
            length = public_road_length(s.board, color)
            if length < 5 or any(length <= public_road_length(s.board, c) for c in s.colors if c != color):
                return ()
        result.append(action)
        if get_actual_victory_points(s, color) >= 10:
            return tuple(result)
    return ()


def bank_payment(color, hand, bank, rates, cost):
    short = [j for j in range(5) for _ in range(max(0, cost[j] - hand[j]))]
    if not short:
        return ()
    if len(short) > 2 or any(cost[j] - hand[j] > bank[j] for j in short):
        return None
    extra = [max(0, h - n) for h, n in zip(hand, cost)]
    donors = sorted((j for j in range(5) if extra[j] >= rates[j]), key=lambda j: (rates[j], j))
    for gives in product(donors, repeat=len(short)):
        if any(gives.count(j) * rates[j] > extra[j] for j in set(gives)):
            continue
        return tuple(Action(color, A.MARITIME_TRADE, tuple([RESOURCES[g]] * rates[g] +
                            [None] * (4 - rates[g]) + [RESOURCES[w]])) for g, w in zip(gives, short))
    return None


def resource_options(position, legal):
    hand, bank = list(position.hand), list(position.state.resource_freqdeck)
    yield (), hand, bank
    for a in sorted(legal, key=base.policy.action_order):
        h, b = hand.copy(), bank.copy()
        if a.action_type == A.PLAY_YEAR_OF_PLENTY:
            for r in a.value:
                j = RESOURCES.index(r)
                h[j] += 1
                b[j] -= 1
        elif a.action_type == A.PLAY_MONOPOLY:
            j = RESOURCES.index(a.value)
            gain = 19 - bank[j] - hand[j]
            if not gain:
                continue
            h[j] += gain
        else:
            continue
        yield (a,), h, b


def build_suffix(board, c, cities, villages, cities_left, villages_left):
    if not cities and not villages:
        return ()
    if cities and cities_left:
        for n, owner in sorted(board.buildings.items()):
            if owner == (c, SETTLEMENT):
                b = board.copy()
                b.build_city(c, n)
                tail = build_suffix(b, c, cities - 1, villages, cities_left - 1, villages_left + 1)
                if tail is not None:
                    return (Action(c, A.BUILD_CITY, n),) + tail
    if villages and villages_left:
        for n in sorted(board.buildable_node_ids(c)):
            b = board.copy()
            old, new, _ = b.build_settlement(c, n)
            if old != new:
                continue
            tail = build_suffix(b, c, cities, villages - 1, cities_left, villages_left - 1)
            if tail is not None:
                return (Action(c, A.BUILD_SETTLEMENT, n),) + tail
    return None


def road_routes(board, color, count, title):
    """Bounded public geometry search. Lower branching affects recall, never certificate validity."""
    frontier = [((), board)]
    for depth in range(count):
        new, seen = [], set()
        for path, b in frontier:
            for edge in sorted(b.buildable_edges(color)):
                edges = frozenset([*path, edge])
                if edges in seen:
                    continue
                seen.add(edges)
                next_board = b.copy()
                next_board.build_road(color, edge)
                path2 = path + (edge,)
                if title and next_board.road_color == color:
                    yield path2, next_board
                    continue
                if not title and depth == count - 1:
                    if next_board.buildable_node_ids(color):
                        yield path2, next_board
                else:
                    rating = (next_board.road_lengths.get(color, 0), len(next_board.buildable_node_ids(color)))
                    new.append((rating, path2, next_board))
        new.sort(key=lambda item: item[0], reverse=True)
        frontier = [(p, b) for _, p, b in new[:8]]
    if count == 0 and not title:
        yield (), board


def find_certificate(game, color, legal, ordinary):
    s = game.state
    if not isinstance(game, Game) or not isinstance(s, State):
        return ()
    pos = base.policy.Position(game, color, ordinary.weights)
    wanted = 10 - pos.points
    if wanted not in (1, 2):
        return ()
    if (s.current_prompt != ActionPrompt.PLAY_TURN or s.is_initial_build_phase or s.current_color() != color
            or s.colors[s.current_turn_index] != color):
        return ()
    key, board = pos.key, s.board
    flag = lambda name: s.player_state[f"{key}_{name}"]
    knight = Action(color, A.PLAY_KNIGHT_CARD, None)
    if knight in legal:
        owner, size = get_largest_army(s)
        if owner != color and flag("PLAYED_KNIGHT") + 1 >= max(3, (size or 0) + 1):
            return verify(game, color, legal, (knight,))
    if not flag("HAS_ROLLED"):
        return ()
    ports = pos.ports
    rates = [2 if r in ports else 3 if None in ports else 4 for r in RESOURCES]
    plies = list(resource_options(pos, legal))
    available = flag("ROADS_AVAILABLE")
    rb = Action(color, A.PLAY_ROAD_BUILDING, None)
    in_progress = s.free_roads_available if s.is_road_building else 0
    goal_types = [(False, cities, wanted - cities, r) for r in range(3) for cities in range(wanted + 1)
                  if not r or wanted - cities]
    if board.road_color != color:
        road_goal = max(5, max((board.road_lengths.get(c, 0) for c in s.colors if c != color), default=0) + 1)
        goal_types.extend((True, 0, 0, r) for r in range(1, 4) if 15 - available + r >= road_goal)
    goal_types.sort(key=lambda g: (g[1] + g[2] + g[3], g[3]))
    for title, cities, villages, roads in goal_types:
        if (roads > available or cities > flag("CITIES_AVAILABLE") or
                villages > flag("SETTLEMENTS_AVAILABLE") + cities):
            continue
        fundings = []
        modes = [(tuple(), in_progress)] if in_progress else [(tuple(), 0)]
        if rb in legal and roads:
            modes.append(((rb,), 2))
        for road_card, free in modes:
            if free and not title and roads < min(free, available):
                continue  # cannot build or trade until the free-road prompt ends
            paid = max(0, roads - free)
            cost = [paid * r + cities * t + villages * v for r, t, v in
                    zip(ROAD_COST_FREQDECK, CITY_COST_FREQDECK, SETTLEMENT_COST_FREQDECK)]
            for gain, hand, bank in plies:
                if (road_card or in_progress) and gain:
                    continue
                trades = bank_payment(color, hand, bank, rates, cost)
                if trades is not None:
                    fundings.append((gain, road_card, trades))
        if not fundings:
            continue
        # For a fixed geometry all these payments cover the same known cost.
        fundings.sort(key=lambda f: sum(map(len, f)))
        for edges, after in road_routes(board, color, roads, title):
            suffix = () if title else build_suffix(after, color, cities, villages,
                                                   flag("CITIES_AVAILABLE"), flag("SETTLEMENTS_AVAILABLE"))
            if suffix is None:
                continue
            steps = tuple(Action(color, A.BUILD_ROAD, e) for e in edges)
            for gain, road_card, trades in fundings:
                if in_progress:
                    line = steps[:in_progress] + trades + steps[in_progress:] + suffix
                else:
                    line = gain + trades + road_card + steps + suffix
                proof = verify(game, color, legal, line)
                if proof:
                    return proof
    return ()


class CertifiedFinishPlayer(base.TrainedTradePlayer):
    LABEL = "Three-player trader with certified finishes"

    def __init__(self, color, params=None):
        super().__init__(color, params)
        self.hosted_fallback = base.policy.CatanAgent(color, self.weights, negotiate=False)

    def before(self, game):
        super().before(game)
        self.hosted_fallback.before(game)
        self.pending = ()
        self.certificate_event = None
        self.certificate_turn = None
        # The hosted adapter estimates the bank; it deliberately cannot enter this native-only path.
        self.standard = (isinstance(game, Game) and isinstance(game.state, State) and len(game.state.colors) == 3 and
                         game.vps_to_win == 10 and
                         set(game.state.board.map.tiles) == set(BASE_MAP_TEMPLATE.topology))

    def decide(self, game, playable_actions):
        s = game.state
        if not isinstance(game, Game) or not isinstance(s, State):
            # Projected website views lack the stock referee's trade prompt and use an
            # estimated bank. Their existing strategy is the common CatanAgent.
            return self.hosted_fallback.decide(game, playable_actions)
        fallback = super().decide(game, playable_actions)
        if not getattr(self, "standard", False) or get_actual_victory_points(s, self.color) not in (8, 9):
            return fallback
        if self.pending and (self.certificate_turn != s.num_turns or self.pending[0] not in playable_actions):
            raise RuntimeError("a previously certified deterministic continuation no longer matches")
        if not self.pending:
            # Any direct building already wins at nine, and a drawn/hidden card is never a proof.
            if (fallback.action_type in (A.BUILD_CITY, A.BUILD_SETTLEMENT)
                    and get_actual_victory_points(s, self.color) == 9):
                return fallback
            self.pending = find_certificate(game, self.color, playable_actions, self)
            self.certificate_turn = s.num_turns
        if not self.pending:
            return fallback
        chosen = self.pending[0]
        if chosen != fallback and self.certificate_event is None:
            self.certificate_event = {"turn": s.num_turns, "offset": len(s.action_records),
                                      "start_vp": get_actual_victory_points(s, self.color),
                                      "ordinary": action_to_json(fallback),
                                      "line": [action_to_json(a) for a in self.pending]}
        self.pending = self.pending[1:]
        return chosen
