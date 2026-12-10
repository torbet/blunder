import math
import random
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from itertools import batched, chain
from types import SimpleNamespace
from typing import NamedTuple
from uuid import UUID

import chess
import torch
from maia3.dataset import get_historical_tokens, tokenize_board
from maia3.model_registry import resolve_checkpoint_path, resolve_model_spec
from maia3.uci import load_model
from maia3.utils import get_all_possible_moves, mirror_move

from blunder.shared.core.records import GameRecord, MoveRecord
from blunder.shared.models.analysis import MaiaFeature


class Input(NamedTuple):
    tokens: torch.Tensor
    white: bool
    legal: list[str]
    elos: tuple[int, int]
    played: str | None


class State(NamedTuple):
    board: chess.Board
    history: deque[torch.Tensor]
    clocks: list[float]


type Assessment = tuple[dict[str, float], MaiaFeature]


class Maia:
    def __init__(self, model: str, batch: int) -> None:
        torch.set_float32_matmul_precision("high")
        spec = resolve_model_spec(model)
        self.config = SimpleNamespace(
            **spec.config,
            device=str(torch.accelerator.current_accelerator() or "cpu"),
            checkpoint_path=resolve_checkpoint_path(spec),
        )
        self.model = load_model(self.config)
        self.indices = {uci: index for index, uci in enumerate(get_all_possible_moves())}
        self.batch = batch
        self.states: dict[UUID, State] = {}

    def features(self, games: Sequence[GameRecord]) -> list[MaiaFeature]:
        """The features of every move played in the games."""
        inputs = chain.from_iterable(self._inputs(game) for game in games)
        return [feature for _, feature in self._assess(inputs)]

    def play(self, games: Sequence[GameRecord]) -> list[tuple[MoveRecord, MaiaFeature]]:
        """Each game's next move, sampled from the policy and labelled fair, with the features of its position."""
        inputs = [self._advance(game) for game in games]
        self.states = {game.id: self.states[game.id] for game in games}
        assessments = self._assess(inputs)
        moves = []

        for game, (policy, feature) in zip(games, assessments, strict=True):
            uci = random.choices(list(policy), list(policy.values()))[0]
            moves.append((MoveRecord(ply=len(game.moves), uci=uci, label=False), feature))

        return moves

    def _advance(self, game: GameRecord) -> Input:
        state = self.states.get(game.id)
        if state is None or len(state.board.move_stack) > len(game.moves):
            board = chess.Board()
            state = State(board, deque([tokenize_board(board)], maxlen=self.config.history), [game.control.base] * 2)
            self.states[game.id] = state

        for move in game.moves[len(state.board.move_stack) :]:
            state.clocks[move.ply % 2] += game.control.increment - (move.time or 0)
            state.board.push_uci(move.uci)
            state.history.append(tokenize_board(state.board))

        return self._input(game, state.board, state.history, state.clocks[len(game.moves) % 2], None)

    def _inputs(self, game: GameRecord) -> Iterator[Input]:
        """The model input before each ply, tokenising each board once."""
        board, history = chess.Board(), deque(maxlen=self.config.history)

        for move, clock in zip(game.moves, game.clocks(), strict=True):
            history.append(tokenize_board(board))
            yield self._input(game, board, history, clock, move.uci)
            board.push_uci(move.uci)

    def _input(
        self,
        game: GameRecord,
        board: chess.Board,
        history: deque[torch.Tensor],
        clock: float,
        played: str | None,
    ) -> Input:
        tokens = get_historical_tokens(
            list(history),
            self.config,
            base=game.control.base,
            inc=game.control.increment,
            clk_left_before=clock,
            clk_ponder=0.0,
        )
        elos = (game.elos.white, game.elos.black) if board.turn else (game.elos.black, game.elos.white)
        return Input(tokens, board.turn, [move.uci() for move in board.legal_moves], elos, played)

    @torch.inference_mode()
    def _assess(self, inputs: Iterable[Input]) -> list[Assessment]:
        return [assessment for batch in batched(inputs, self.batch) for assessment in self._batch(batch)]

    def _batch(self, batch: tuple[Input, ...]) -> list[Assessment]:
        tokens = torch.stack([item.tokens for item in batch]).to(self.config.device)
        mover, opponent = torch.tensor([item.elos for item in batch]).T.to(self.config.device)

        logits, values, ponders = self.model(tokens, mover, opponent)
        logits, values, ponders = logits.cpu(), values.softmax(-1).tolist(), ponders.tolist()

        assessments = []

        for item, row, (loss, draw, win), ponder in zip(batch, logits, values, ponders, strict=True):
            if not item.white:
                win, loss = loss, win

            indices = [self.indices[uci if item.white else mirror_move(uci)] for uci in item.legal]
            probabilities = row[indices].softmax(-1).tolist()
            policy = dict(zip(item.legal, probabilities))
            feature = MaiaFeature(
                probability=policy[item.played] if item.played else None,
                entropy=-sum(p * math.log(p) for p in probabilities if p),
                ponder=ponder if self.config.include_time_info else None,
                win=win,
                draw=draw,
                loss=loss,
            )
            assessments.append((policy, feature))

        return assessments
