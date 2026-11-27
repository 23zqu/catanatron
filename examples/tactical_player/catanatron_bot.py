"""Catanatron player loaded with --bot TRADE3=./catanatron_bot.py."""

from pathlib import Path

from catanatron.models.enums import ActionPrompt, ActionType
from catanatron.sources import load_module


PROJECT = Path(__file__).resolve().parent
# Catanatron loads bot files by absolute path without adding their directory
# to Python's import path. Resolve the sibling policy from the same location.
policy = load_module(str(PROJECT / "agent.py"))


class TrainedTradePlayer(policy.CatanAgent):
    """Three-player policy trained on the base board with domestic trading."""

    LABEL = "Three-player trader"

    def __init__(self, color, params=None):
        weights = policy.Weights.load(PROJECT / "weights-3p-tactical.json")
        super().__init__(color, weights, negotiate=True)

    def decide(self, game, playable_actions):
        state = game.state
        if (
            state.current_prompt == ActionPrompt.DECIDE_TRADE
            and state.colors[state.current_turn_index] == self.color
        ):
            # The pinned stock referee can ask the proposer to answer its own
            # offer. Reject that spurious prompt so only opponents can accept.
            return next(a for a in playable_actions if a.action_type == ActionType.REJECT_TRADE)
        return super().decide(game, playable_actions)
