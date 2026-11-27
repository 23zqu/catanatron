"""Offer a final domestic trade when accepting it would fund a verified same-turn win."""

from pathlib import Path

from catanatron.models.actions import generate_playable_actions
from catanatron.models.decks import CITY_COST_FREQDECK, ROAD_COST_FREQDECK, SETTLEMENT_COST_FREQDECK
from catanatron.models.enums import Action, ActionPrompt, ActionType
from catanatron.sources import load_module
from catanatron.state_functions import get_actual_victory_points, player_freqdeck_add, player_freqdeck_subtract


finish = load_module(str(Path(__file__).with_name("certified_finish_bot.py")))
A = ActionType


def winning_projects(position, points_needed):
    state, board, color = position.state, position.board, position.color
    remaining = lambda name: state.player_state[f"{position.key}_{name}_AVAILABLE"]
    for roads in range(min(remaining("ROADS"), 2) + 1):
        for cities in range(min(remaining("CITIES"), points_needed) + 1):
            villages = points_needed - cities
            if villages > remaining("SETTLEMENTS") + cities or (roads and not villages):
                continue
            yield False, cities, villages, roads
    if board.road_color != color:
        required = max(5, max(board.road_lengths.get(c, 0) for c in state.colors if c != color) + 1)
        for roads in range(1, min(remaining("ROADS"), 3) + 1):
            if 15 - remaining("ROADS") + roads >= required:
                yield True, 0, 0, roads


def covering_offer(hand, cost, outside, price_cap):
    ask = tuple(max(0, c - h) for h, c in zip(hand, cost))
    if not 1 <= sum(ask) <= 3 or any(a > n for a, n in zip(ask, outside)):
        return None
    surplus = [max(0, h - c) for h, c in zip(hand, cost)]
    # Offer from the largest surplus stack, diversifying on ties.
    give = [0] * len(hand)
    for _ in range(min(price_cap, sum(surplus))):
        j = max(range(len(hand)), key=lambda i: (surplus[i] - give[i], -give[i], -i))
        give[j] += 1
    if not any(give):
        return None
    return tuple(give) + ask


def hypothetical_close(game, color, terms):
    """All rival cards in this artificial referee are aggregate public supply."""
    hypothetical = finish.masked_referee(game, color)
    state = hypothetical.state
    aggregate = next(other for other in state.colors if other != color)
    give, ask = terms[:5], terms[5:]
    player_freqdeck_subtract(state, color, give)
    player_freqdeck_add(state, color, ask)
    player_freqdeck_subtract(state, aggregate, ask)
    player_freqdeck_add(state, aggregate, give)
    hypothetical.playable_actions = generate_playable_actions(state)
    return hypothetical


def closing_offer(game, player, excluded):
    color = player.color
    pos = finish.base.policy.Position(game, color, player.weights)
    options = []
    for title, cities, villages, roads in winning_projects(pos, 10 - pos.points):
        cost = [roads * r + cities * c + villages * v for r, c, v in
                zip(ROAD_COST_FREQDECK, CITY_COST_FREQDECK, SETTLEMENT_COST_FREQDECK)]
        terms = covering_offer(pos.hand, cost, pos.other_resources, player.price_cap)
        if terms is None or terms in excluded:
            continue
        give, ask = terms[:5], terms[5:]
        required = sum(ask)
        availability = min(total / needed for needed, total in zip(ask, pos.other_resources) if needed)
        rank = (sum(give) / required, -required, min(availability, 6), -roads, -cities)
        options.append((rank, terms, title, cities, villages, roads))
    for _, terms, title, cities, villages, roads in sorted(options, reverse=True):
        for edges, board in finish.road_routes(pos.board, color, roads, title):
            suffix = () if title else finish.build_suffix(
                board, color, cities, villages, pos.state.player_state[f"{pos.key}_CITIES_AVAILABLE"],
                pos.state.player_state[f"{pos.key}_SETTLEMENTS_AVAILABLE"])
            if suffix is None:
                continue
            hypothesis = hypothetical_close(game, color, terms)
            line = tuple(Action(color, A.BUILD_ROAD, edge) for edge in edges) + suffix
            proof = finish.verify(hypothesis, color, hypothesis.playable_actions, line)
            if proof:
                return terms, proof
    return None


class ClosingOfferPlayer(finish.CertifiedFinishPlayer):
    LABEL = "Three-player trader with verified closing offers"
    price_cap = 5

    def before(self, game):
        super().before(game)
        self.closing_turn = None
        self.attempted = set()
        self.proposal = None
        self.after_close = ()
        self.closing_offers = 0
        self.closed = None

    def decide(self, game, playable_actions):
        state = game.state
        if not getattr(self, "standard", False):
            return super().decide(game, playable_actions)
        if self.closing_turn != state.num_turns:
            self.closing_turn = state.num_turns
            self.attempted.clear()
            self.proposal = None
        if self.after_close:
            action = self.after_close[0]
            if state.num_turns != self.closed[0] or action not in playable_actions:
                raise RuntimeError("referee diverged after accepting the winning offer")
            self.after_close = self.after_close[1:]
            return action
        if self.proposal and state.current_prompt == ActionPrompt.DECIDE_ACCEPTEES:
            terms, line = self.proposal
            matching = [a for a in playable_actions if a.action_type == A.CONFIRM_TRADE and
                        a.value[10] != self.color and tuple(a.value[:10]) == terms]
            if matching:
                chosen = min(matching, key=lambda a: a.value[10].value)
                self.closed = (state.num_turns, len(state.action_records), terms, line)
                self.after_close = line
                self.proposal = None
                return chosen
        fallback = super().decide(game, playable_actions)
        if (fallback.action_type != A.END_TURN or state.current_prompt != ActionPrompt.PLAY_TURN
                or get_actual_victory_points(state, self.color) not in (8, 9) or len(self.attempted) >= 2):
            return fallback
        self.proposal = closing_offer(game, self, self.attempted | self.offers)
        if self.proposal is None:
            return fallback
        terms, _ = self.proposal
        self.attempted.add(terms)
        self.closing_offers += 1
        return Action(self.color, A.OFFER_TRADE, terms)
