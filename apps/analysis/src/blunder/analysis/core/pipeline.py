from abc import ABC, abstractmethod
from collections.abc import Generator, Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from itertools import batched

from rich import progress

from blunder.shared.analysis import PipelineConfig
from blunder.shared.core.records import AnalysisRecord, GameRecord, MoveRecord, Record
from blunder.shared.models.analysis import FeatureBase, MaiaFeature, StockfishFeature


class PipelineContext:
    def __init__(self, analysis: AnalysisRecord, records: Iterable[Record]) -> None:
        self.analysis = analysis
        self.records = list(records)

    @property
    def games(self) -> list[GameRecord]:
        return [r for r in self.records if r.type == "game"]

    @property
    def moves(self) -> list[MoveRecord]:
        return [move for game in self.games for move in game.moves]

    def merge(self, parts: Sequence[StockfishFeature | MaiaFeature]) -> None:
        """Merge one feature per move, in game order, into the moves' features of this analysis."""
        for move, part in zip(self.moves, parts, strict=True):
            feature = next((f for f in move.features if f.analysis_id == self.analysis.id), None)

            if feature is None:
                feature = FeatureBase(analysis_id=self.analysis.id)
                move.features.append(feature)

            for name, value in part:
                setattr(feature, name, value)


class PipelineStep(ABC):
    @contextmanager
    def open(self) -> Generator[None]:
        yield

    @abstractmethod
    def run(self, ctx: PipelineContext) -> None: ...


class Pipeline:
    def __init__(self, config: PipelineConfig, steps: list[PipelineStep]) -> None:
        self.config = config
        self.steps = steps

    def run(self, records: Iterable[Record], total: int | None = None) -> Iterator[Record]:
        analysis = AnalysisRecord(config=self.config)
        yield analysis

        with ExitStack() as stack:
            bars = stack.enter_context(progress.Progress())
            tasks = [bars.add_task(config.type.capitalize(), total=total) for config in self.config.steps]

            for step in self.steps:
                stack.enter_context(step.open())

            for chunk in batched(records, self.config.chunk):
                ctx = PipelineContext(analysis, chunk)
                for task, step in zip(tasks, self.steps, strict=True):
                    step.run(ctx)
                    bars.advance(task, len(chunk))
                yield from ctx.records

    @classmethod
    def build(cls, config: PipelineConfig) -> Pipeline:
        from blunder.analysis.maia.step import MaiaStep
        from blunder.analysis.predict.step import PredictStep
        from blunder.analysis.stockfish.step import StockfishStep
        from blunder.analysis.train.step import TrainStep

        steps: list[PipelineStep] = []

        for step in config.steps:
            match step.type:
                case "stockfish":
                    steps.append(StockfishStep(step))
                case "maia":
                    steps.append(MaiaStep(step))
                case "train":
                    steps.append(TrainStep(step))
                case "predict":
                    steps.append(PredictStep(step))

        return cls(config, steps)
