from collections.abc import Generator
from contextlib import contextmanager

from blunder.analysis.core.pipeline import PipelineContext, PipelineStep
from blunder.shared.analysis.stockfish import StockfishConfig
from blunder.stockfish.core.stockfish import Stockfish


class StockfishStep(PipelineStep):
    def __init__(self, config: StockfishConfig) -> None:
        self.stockfish = Stockfish(config.depth)

    @contextmanager
    def open(self) -> Generator[None]:
        with self.stockfish.open():
            yield

    def run(self, ctx: PipelineContext) -> None:
        ctx.merge(self.stockfish.features(ctx.games))
