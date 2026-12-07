"""The devices the development simulator can stand in for.

Kept apart from simulator.py, which pulls in the Modbus stack, so the
config flow can list them without importing it.
"""

from __future__ import annotations

from dataclasses import dataclass

FAMILY_HYBRID = "hybrid"
FAMILY_HALO = "halo"


@dataclass(frozen=True)
class SimulatedModel:
    """A device the simulator can stand in for."""

    name: str
    family: str
    rated_w: int


SIMULATED_MODELS: tuple[SimulatedModel, ...] = (
    *(
        SimulatedModel(f"HYX-H{kw}K-HT", FAMILY_HYBRID, kw * 1000)
        for kw in (5, 6, 8, 10, 12, 15, 20, 25)
    ),
    *(
        SimulatedModel(f"HYX-H{kw}K-HTA", FAMILY_HYBRID, kw * 1000)
        for kw in (6, 8, 10, 12, 15)
    ),
    *(
        SimulatedModel(f"HYX-H{kw}K-HTAC", FAMILY_HYBRID, kw * 1000)
        for kw in (6, 8, 10, 12, 15)
    ),
    SimulatedModel("HYX-MS3000AC", FAMILY_HALO, 3000),
)
SIMULATED_MODELS_BY_NAME = {model.name: model for model in SIMULATED_MODELS}
DEFAULT_SIMULATED_MODEL = "HYX-H10K-HT"


def simulated_model(name: str | None) -> SimulatedModel:
    """The model called `name`, or the default for an unknown one."""
    return SIMULATED_MODELS_BY_NAME.get(
        name or "", SIMULATED_MODELS_BY_NAME[DEFAULT_SIMULATED_MODEL]
    )
