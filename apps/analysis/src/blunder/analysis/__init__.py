from collections import deque
from pathlib import Path

import typer

from blunder.analysis.core.pipeline import Pipeline
from blunder.analysis.core.sampler import Sampler
from blunder.shared.analysis import PipelineConfig
from blunder.shared.core.records import Records


def analyse() -> None:
    def _command(config: Path, input: Path, output: Path | None = None) -> None:
        pipeline = Pipeline.build(PipelineConfig.load(config))
        records = pipeline.run(Records.load(input), total=Records.count(input))
        if output is not None:
            Records.save(records, output)
        else:
            deque(records, maxlen=0)

    typer.run(_command)


def sample() -> None:
    def _command(input: Path, output: Path, limit: int = 10_000) -> None:
        Records.save(Sampler(limit).sample(input), output)

    typer.run(_command)
