"""Whether gimp-agent can run from the page, with which models, and whether they fit the GPU.

No Streamlit in here (the box in live_view.py draws this). The models are whatever
.env names, read fresh each time; Ollama is asked through gimp_agent.model_check (its
one door), the graphics card through gpu.py. Nothing gets loaded or run.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import httpx2

from gimp_agent.model_check import ModelMemory, check_model, model_memory, models_from_env
from gimp_agent.settings import SettingsError, fresh_settings, ollama_url_from_env
from gimp_viewer.gpu import GpuMemory, read_gpu_memory

GIB = 1024**3


class Fit(StrEnum):
    """Whether the models fit in the graphics memory that's free."""

    FITS = "fits"
    TIGHT = "tight"  # doesn't fit: Ollama puts part on the CPU, a run gets much slower
    UNKNOWN = "unknown"  # no GPU reading, or no size from Ollama


@dataclass(frozen=True)
class Readiness:
    """What the box over the play-by-play shows before a run."""

    models: list[str]  # the drawing model, plus the judge if .env names another
    problem: str | None  # why Draw it is off (no .env, not set up, no Ollama); None: ready
    memory: list[ModelMemory]  # what Ollama could tell about each model's size
    gpu: GpuMemory | None

    @property
    def needed(self) -> int | None:
        """Bytes the models take together; None when a size is unknown."""
        if len(self.memory) != len(self.models):
            return None
        return sum(model.size for model in self.memory)

    @property
    def fit(self) -> Fit:
        """Does it fit? Models already loaded are counted as free: they're in use for us."""
        needed = self.needed
        if needed is None or self.gpu is None:
            return Fit.UNKNOWN
        loaded = sum(model.size for model in self.memory if model.loaded)
        return Fit.FITS if needed <= self.gpu.free + loaded else Fit.TIGHT


def gigabytes(size: int) -> str:
    """Bytes as Task Manager shows them, e.g. "7.9 GB"."""
    return f"{size / GIB:.1f} GB"


def gpu_text(gpu: GpuMemory | None) -> str:
    """The graphics memory line, e.g. "GPU: 9.3 / 15.9 GB used"."""
    if gpu is None:
        return "GPU use unknown (no reading on this computer)"
    what = "Shared memory (GPU and computer)" if gpu.shared else "GPU"
    return f"{what}: {gigabytes(gpu.used)} / {gigabytes(gpu.total)} used"


def need_text(readiness: Readiness) -> str:
    """What the models need, e.g. "needs ≈ 8.0 GB" or "uses 7.9 GB (loaded)"."""
    needed = readiness.needed
    if needed is None:
        return "size unknown"
    if all(model.loaded for model in readiness.memory):
        return f"uses {gigabytes(needed)} (loaded now)"
    return f"needs ≈ {gigabytes(needed)}"


def check_readiness(
    *,
    env_file: Path | None = None,
    transport: httpx2.BaseTransport | None = None,
    gpu_reader: Callable[[], GpuMemory | None] = read_gpu_memory,
) -> Readiness:
    """Read .env, ask Ollama about its models, read the graphics card.

    Args:
        env_file: The settings file; None means the repo's .env (tests pass a temp one).
        transport: Tests pass a fake Ollama; None means real requests.
        gpu_reader: Reads the graphics card; tests pass a fake.
    """
    gpu = gpu_reader()
    try:
        settings = fresh_settings(env_file)
    except SettingsError as error:
        return Readiness([], str(error), [], gpu)
    url = ollama_url_from_env(settings)
    wanted = models_from_env(settings)
    names = [model for model, _ in wanted]
    for model, needs in wanted:
        check = check_model(model, ollama_url=url, transport=transport, needs=needs)
        if not check.ok:
            return Readiness(names, check.message, [], gpu)
    sizes = [model_memory(model, ollama_url=url, transport=transport) for model in names]
    return Readiness(names, None, [size for size in sizes if size is not None], gpu)
