"""Run the three-seat BID3 policy with physical road connectivity checked at the native boundary."""

from copy import copy
from pathlib import Path

from catanatron.models.board import Board
from catanatron.models.enums import ActionType
from catanatron.sources import load_module

bid = load_module(str(Path(__file__).with_name("closing_offer_bot.py")))


def valid_road(board, owner, edge):
    left, right = edge
    if not board.buildable_subgraph.has_edge(left, right) or edge in board.roads:
        return False
    for node in edge:
        building = board.buildings.get(node)
        if building is not None:
            if building[0] == owner:
                return True
        elif any(board.roads.get((node, other)) == owner for other in board.buildable_subgraph[node]):
            return True
    return False


class RoadCheckedBoard(Board):
    """Preserve the stock road network and title calculations on hypothetical moves."""

    @staticmethod
    def from_copy(board):
        checked = RoadCheckedBoard(initialize=False)
        checked.__dict__.update(board.__dict__)
        return checked

    def copy(self):
        return self.from_copy(super().copy())

    def buildable_edges(self, color):
        return [edge for edge in super().buildable_edges(color) if valid_road(self, color, edge)]


def legal_position(game, color, actions):
    """Repair only a decision copy if a cached connection runs through a rival's building."""
    board = game.state.board
    illegal = {a for a in actions if a.action_type == ActionType.BUILD_ROAD and not valid_road(board, color, a.value)}
    blocked = {n for component in board.connected_components[color] for n in component
               if board.is_enemy_node(n, color)}
    if not illegal and not blocked:
        return game, actions
    menu = [a for a in actions if a not in illegal]
    if not menu:
        raise ValueError("The referee offered only physically disconnected roads")
    corrected = copy(game)
    corrected.state = copy(game.state)
    corrected.state.board = RoadCheckedBoard.from_copy(board.copy())
    corrected.playable_actions = menu
    return corrected, menu


class StandardClosingOfferPlayer(bid.ClosingOfferPlayer):
    LABEL = "Three-seat closing trader with physical road checks"

    def decide(self, game, playable_actions):
        if getattr(self, "standard", False) and not game.state.is_initial_build_phase:
            game, playable_actions = legal_position(game, self.color, playable_actions)
        return super().decide(game, playable_actions)
