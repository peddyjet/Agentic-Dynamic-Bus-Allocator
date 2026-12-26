from typing import Callable, Optional
from camel.agents import ChatAgent

MAX_TOOL_ROUNDS = 15

class ToolLimitedChatAgent(ChatAgent):
    """
    A ChatAgent which can only use its tools for a limited number of rounds per step. After this, the tools are withheld,
    so the model has to answer using the information it already has, instead of calling tools forever.
    """
    def __init__(self, *args, max_tool_rounds : int = MAX_TOOL_ROUNDS, **kwargs):
        # max_iteration is a backstop, in case the model still requests tools after they are withheld.
        kwargs.setdefault("max_iteration", max_tool_rounds + 3)

        # Camel's step timeout cannot interrupt a step. It only discards the answer once the step has finished, so it is
        # disabled. Each model request still has its own timeout.
        kwargs.setdefault("step_timeout", None)

        super().__init__(*args, **kwargs)
        self._max_tool_rounds = max_tool_rounds
        self.on_tool_limit : Optional[Callable[[], None]] = None

    def _get_model_response(self, *args, current_iteration : int = 0, tool_schemas=None, **kwargs):
        if current_iteration >= self._max_tool_rounds:
            tool_schemas = []
            if current_iteration == self._max_tool_rounds and self.on_tool_limit is not None:
                self.on_tool_limit()

        return super()._get_model_response(*args, current_iteration=current_iteration, tool_schemas=tool_schemas, **kwargs)
