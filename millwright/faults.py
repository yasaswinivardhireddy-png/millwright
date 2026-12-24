"""The faults Millwright knows, and how each one shows up in the sensors."""

from __future__ import annotations

from dataclasses import dataclass

# metric: (normal value, standard deviation)
BASELINES = {"vibration": (2.8, 0.3), "temperature": (61.0, 2.0), "pressure": (6.2, 0.25), "current": (14.0, 0.8)}


@dataclass(frozen=True)
class Fault:
    signs: dict[str, float]  # in standard deviations from normal; metrics not named stay normal
    stops_machine: bool
    quantity: int
    kinds: tuple[str, ...]
    describe: str


FAULTS = {
    "bearing_wear": Fault({"vibration": 9, "temperature": 3}, True, 2, ("pump", "conveyor", "compressor", "motor"),
                          "vibration very high, temperature a little high. Replace 2 bearings. The machine has to stop."),
    "belt_slip": Fault({"current": -7, "vibration": 3}, True, 1, ("conveyor",),
                       "current very low, vibration a little high. Replace 1 belt. The machine has to stop."),
    "winding_fault": Fault({"current": 8, "temperature": 7}, True, 1, ("pump", "conveyor", "motor"),
                           "current and temperature both very high. Replace 1 winding. The machine has to stop."),
    "seal_leak": Fault({"pressure": -7}, False, 1, ("pump", "compressor"),
                       "pressure very low, the rest normal. Replace 1 seal. The machine can keep running."),
    "clogged_filter": Fault({"pressure": 6, "current": 3}, False, 1, ("pump", "compressor"),
                            "pressure very high, current a little high. Replace 1 filter. The machine can keep running."),
    "coolant_loss": Fault({"temperature": 8}, False, 1, ("compressor", "motor"),
                          "temperature very high, the rest normal. Refill with 1 can of coolant. The machine can keep running."),
}


def likely_fault(sensors: dict[str, float], kind: str) -> str:
    """The fault whose signs are closest to what the sensors show."""
    def distance(name: str) -> float:
        return sum((sensors.get(metric, 0) - FAULTS[name].signs.get(metric, 0)) ** 2 for metric in BASELINES)

    return min((name for name, fault in FAULTS.items() if kind in fault.kinds), key=distance)
