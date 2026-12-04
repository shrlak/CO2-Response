"""Volts → engineering units (a straight line per channel), and the pneumotach's flow model."""

from __future__ import annotations

import math

NAN = float("nan")


def apply_calibration(cal: dict, v: float) -> float:
    """Volts → engineering units for one channel: value = gain × volts + offset."""
    return cal["gain"] * v + cal["offset"]


def invert_calibration(cal: dict, y: float) -> float:
    """Engineering units → volts (the simulator uses this to fake a sensor)."""
    return NAN if cal["gain"] == 0 else (y - cal["offset"]) / cal["gain"]


def two_point_linear(v1: float, y1: float, v2: float, y2: float) -> tuple[float, float]:
    """Straight line (gain, offset) through two (volts, value) points, e.g. a zero and a span reading."""
    if abs(v2 - v1) < 1e-9:
        raise ValueError("The two readings have the same voltage. Use reference values that are further apart.")
    gain = (y2 - y1) / (v2 - v1)
    return gain, y1 - gain * v1


def pneumo_flow(model: dict, pa: float) -> float:
    """Pneumotach flow (L/min) from differential pressure (Pa): k1·ΔP + k2·ΔP·|ΔP|."""
    return model["k1"] * pa + model["k2"] * pa * abs(pa)


_NO_PRESSURE = "No pressure was recorded during the stroke. Check the pneumotach tubing and push the syringe again."


def syringe_k(pa_seconds: float, volume_l: float) -> float:
    """Pneumotach constant k1 (L/min per Pa) from ∫ΔP dt over a calibration-syringe stroke (Pa·s)."""
    if abs(pa_seconds) < 1e-6:
        raise ValueError(_NO_PRESSURE)
    return (60 * volume_l) / abs(pa_seconds)


def syringe_k1(a1: float, a2: float, volume_l: float, k2: float) -> float:
    """k1 for the full flow model from one syringe stroke, holding k2.

    a1 = ∫ΔP dt (Pa·s), a2 = ∫ΔP·|ΔP| dt (Pa²·s).
    """
    if abs(a1) < 1e-6:
        raise ValueError(_NO_PRESSURE)
    return (60 * volume_l * math.copysign(1, a1) - k2 * a2) / a1
