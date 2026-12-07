"""Simulated HYXI devices on an in-memory Modbus unit, for development.

Each simulator serves its family's register map from modbus_connection's
MockModbusUnit, so the real client (HyxiHybridModbusClient for HYX-H,
HyxiModbusClient for HALO) reads and writes it exactly as it would a device
on the bus: every decode, scale and control write runs unchanged.

The plant behind the registers is a simple model, advanced on each read
from the wall clock:

- Solar follows the sun between 07:00 and 19:00 local time, up to the
  configured peak, with slow passing clouds.
- The house draws a base load, a morning and an evening peak, and a short
  kettle-sized spike every 40 minutes.
- The battery follows the device's own control registers while Modbus
  control is on (HYX-H: scheduling 3000 and setpoint 3015; HALO: VPP
  dispatch 4146-4151). Otherwise it runs self-use: it charges from surplus
  and covers the house's shortfall, down to the self-use SOC.
- The grid takes the rest: positive exports, negative imports.

Energy counters, daily counters (reset at local midnight) and the SOC
integrate the powers over time. Free of Home Assistant imports.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

from modbus_connection.mock import MockModbusConnection, MockModbusUnit
from modbus_connection.model import Component
from modbus_connection.model.fields import RegisterField

from .client import VPP_CHARGE, VPP_DISCHARGE, VPP_IDLE, HyxiModbusClient
from .client_hybrid import HyxiHybridModbusClient
from .registers import (
    HaloBackup,
    HaloBattery,
    HaloDispatchState,
    HaloEnergy,
    HaloGrid,
    HaloIdentity,
    HaloSettings,
    HaloStatus,
    HaloWorkModeSetting,
)
from .registers_hybrid import (
    HybridBackup,
    HybridBattery,
    HybridEnergy,
    HybridGrid,
    HybridIdentity,
    HybridPv,
    HybridSettings,
    HybridStatus,
)
from .sim_models import FAMILY_HALO, SimulatedModel, simulated_model

SIMULATED_SERIAL = 0x1099000000000001
CHARGE_EFFICIENCY = 0.95
# The longest gap integrated in one step, so a long pause (a stopped
# Home Assistant, a laptop asleep) doesn't drain or fill the battery at once.
MAX_STEP_S = 300.0
PHASE_VOLTAGE = 230.0

_ENERGY_KEYS = ("pv", "load", "charge", "discharge", "buy", "sell", "output", "input")


@dataclass(frozen=True)
class Plant:
    """The size of what sits around the simulated device, and its start SOC."""

    pv_peak_w: float = 6000
    battery_kwh: float = 10
    base_load_w: float = 400
    soc: float = 60.0


def _bump(hour: float, centre: float, width: float) -> float:
    """A smooth 0..1 peak around `centre` hours, `width` hours wide."""
    return math.exp(-(((hour - centre) / width) ** 2))


def _hours(when: datetime) -> float:
    return when.hour + when.minute / 60 + when.second / 3600


class _Simulator(ABC):
    """The plant model and register plumbing both families share."""

    def __init__(
        self,
        *,
        model: SimulatedModel,
        now: Callable[[], datetime],
        unit_id: int,
        plant: Plant,
    ) -> None:
        self.model = model
        self._now = now
        self.unit_id = unit_id
        self.pv_peak_w = float(plant.pv_peak_w)
        self.battery_kwh = float(plant.battery_kwh)
        self.base_load_w = float(plant.base_load_w)
        self.soc = float(plant.soc)
        # One C, and never more than the inverter is rated for.
        self.max_battery_w = min(float(model.rated_w), self.battery_kwh * 1000)

        self.connection = MockModbusConnection()
        self.unit: MockModbusUnit = self.connection.for_unit(unit_id)

        self.pv_w = 0.0
        self.load_w = 0.0
        self.battery_w = 0.0
        self.grid_w = 0.0
        self.totals = dict.fromkeys(_ENERGY_KEYS, 0.0)
        self.today = dict.fromkeys(_ENERGY_KEYS, 0.0)
        self._day: date | None = None
        self._last: datetime | None = None
        self._words: dict[int, list[int]] = {}

    # --- registers ----------------------------------------------------------

    @staticmethod
    def _encode(component: Component, field: str, value: Any) -> tuple[int, list[int]]:
        resolved = component.resolved_fields[field]
        # Every field the simulators write is a register field.
        register_field = cast(RegisterField[Any], resolved.field)
        return resolved.address, register_field.encode(value)

    def _put(self, space: dict, component: Component, values: dict) -> None:
        """Write fixed values into a register space, one word per address."""
        for field, value in values.items():
            address, words = self._encode(component, field, value)
            for offset, word in enumerate(words):
                space[address + offset] = word

    def _install_live_registers(self) -> None:
        """Serve every live register from the model, advanced on read."""
        for component, values in self._live_values().items():
            for field in values:
                address = component.resolved_fields[field].address
                self.unit.input[address] = self._reader(address)
        self.advance()

    def _reader(self, address: int) -> Callable[[], list[int]]:
        def read() -> list[int]:
            self.advance()
            return self._words[address]

        return read

    def _holding(self, address: int) -> int:
        return int(self.unit.holding.get(address, 0))  # type: ignore[arg-type]

    def _holding32(self, address: int, *, signed: bool) -> int:
        value = (self._holding(address + 1) << 16) | self._holding(address)
        if signed and value & 0x80000000:
            value -= 1 << 32
        return value

    # --- the model ----------------------------------------------------------

    def solar_w(self, when: datetime) -> float:
        """Solar output at `when`: a sine from 07:00 to 19:00, with clouds."""
        hour = _hours(when)
        if not 7 <= hour <= 19:
            return 0.0
        sun = math.sin(math.pi * (hour - 7) / 12) ** 1.5
        clouds = 0.8 + 0.2 * math.sin(when.timestamp() / 900)
        return self.pv_peak_w * sun * clouds

    def house_w(self, when: datetime) -> float:
        """The house's draw at `when`."""
        hour = _hours(when)
        load = (
            self.base_load_w
            + 700 * _bump(hour, 7.5, 1.0)
            + 1600 * _bump(hour, 18.5, 1.5)
            + 100 * math.sin(when.timestamp() / 120)
        )
        if (int(when.timestamp()) // 60) % 40 < 3:
            load += 2000  # a kettle
        return max(load, 0.0)

    @abstractmethod
    def control(self) -> tuple[float | None, float]:
        """(setpoint, floor SOC): the commanded battery power, positive
        discharging, or None for self-use; and the SOC discharge stops at."""

    def _battery_target_w(self) -> float:
        setpoint, floor = self.control()
        target = self.load_w - self.pv_w if setpoint is None else setpoint
        target = max(-self.max_battery_w, min(self.max_battery_w, target))
        if target > 0 and self.soc <= floor:
            return 0.0
        if target < 0 and self.soc >= 100:
            return 0.0
        return target

    def advance(self) -> None:
        """Bring the plant up to now and re-encode every live register."""
        now = self._now()
        if self._last is not None and (now - self._last).total_seconds() < 1:
            return
        step_s = (
            0.0
            if self._last is None
            else min(max((now - self._last).total_seconds(), 0.0), MAX_STEP_S)
        )
        self._last = now
        if self._day != now.date():
            self._day = now.date()
            self.today = dict.fromkeys(_ENERGY_KEYS, 0.0)

        self.pv_w = self.solar_w(now)
        self.load_w = self.house_w(now)
        self.battery_w = self._battery_target_w()
        self.grid_w = self.pv_w + self.battery_w - self.load_w

        hours = step_s / 3600
        efficiency = CHARGE_EFFICIENCY if self.battery_w < 0 else 1.0
        stored_wh = -self.battery_w * efficiency * hours
        self.soc = max(0.0, min(100.0, self.soc + stored_wh / self.battery_kwh / 10))
        for key, watts in (
            ("pv", self.pv_w),
            ("load", self.load_w),
            ("charge", max(-self.battery_w, 0.0)),
            ("discharge", max(self.battery_w, 0.0)),
            ("buy", max(-self.grid_w, 0.0)),
            ("sell", max(self.grid_w, 0.0)),
            ("output", max(self.pv_w + self.battery_w, 0.0)),
            ("input", max(-(self.pv_w + self.battery_w), 0.0)),
        ):
            self.totals[key] += watts * hours / 1000
            self.today[key] += watts * hours / 1000

        self._words = {}
        for component, values in self._live_values().items():
            for field, value in values.items():
                address, words = self._encode(component, field, value)
                self._words[address] = words

    @abstractmethod
    def _live_values(self) -> dict[Component, dict[str, Any]]:
        """Every live register's value, from the plant's current state."""

    @abstractmethod
    def client(self) -> HyxiHybridModbusClient | HyxiModbusClient:
        """The real client for this family, reading this simulator."""


class HybridSimulator(_Simulator):
    """A HYX-H hybrid inverter (three phase) with a battery."""

    # HybridStatus.current_operating_mode
    MODE_SELF_USE = 1
    MODE_IDLE = 13
    MODE_CHARGING = 14
    MODE_DISCHARGING = 15
    SCHEDULED_MIN_SOC = 5.0

    def __init__(self, **kwargs: Any) -> None:
        """Build the device; see build_simulator for the arguments."""
        super().__init__(**kwargs)
        self._identity = HybridIdentity(self.unit)
        self._status = HybridStatus(self.unit)
        self._grid = HybridGrid(self.unit)
        self._backup = HybridBackup(self.unit)
        self._pv = HybridPv(self.unit)
        self._battery = HybridBattery(self.unit)
        self._energy = HybridEnergy(self.unit)

        self._put(
            self.unit.input,
            self._identity,
            {
                "protocol_version": 1,
                "main_dsp_version": 0x01020304,
                "main_program_version": 0x01020305,
                "serial_number": SIMULATED_SERIAL,
                # Each character pair swapped, as a real HYX-H stores it;
                # the client swaps them back to SIMBAT0001.
                "battery_serial_number": "ISBMTA0010",
            },
        )
        self._put(
            self.unit.holding,
            HybridSettings(self.unit),
            {
                "scheduling_enabled": 0,
                "power_command": 0,
                "control_mode": 0,
                "battery_power": 0,
                "max_charge_current": 25.0,
                "max_discharge_current": 25.0,
                "feed_in_enable": 0,
                "feed_in_power": self.model.rated_w,
                "anti_starvation_protection": 1,
                "self_use_soc": 10,
                "backup_soc": 15,
                "forced_charge_soc": 10,
                "feed_in_soc": 90,
                "off_grid_soc": 15,
            },
        )
        self._install_live_registers()

    @property
    def scheduling_enabled(self) -> bool:
        """Whether Modbus scheduling (3000) drives the battery."""
        return self._holding(3000) == 1

    def control(self) -> tuple[float | None, float]:
        """Scheduling's setpoint (3015) while on, else self-use (1102)."""
        if self.scheduling_enabled:
            return float(self._holding32(3015, signed=True)), self.SCHEDULED_MIN_SOC
        return None, float(self._holding(1102))

    def _operating_mode(self) -> int:
        if not self.scheduling_enabled:
            return self.MODE_SELF_USE
        if self.battery_w > 0:
            return self.MODE_DISCHARGING
        if self.battery_w < 0:
            return self.MODE_CHARGING
        return self.MODE_IDLE

    def client(self) -> HyxiHybridModbusClient:
        """The real HYX-H client on this simulator."""
        return _SimulatedHybridClient(self)

    def _live_values(self) -> dict[Component, dict[str, Any]]:
        grid_phase_w = round(self.grid_w / 3)
        load_phase_w = round(self.load_w / 3)
        pv1_w = self.pv_w * 0.55
        pv2_w = self.pv_w - pv1_w
        battery_v = 380 + self.soc * 0.5
        battery_a = self.battery_w / battery_v
        grid_a = abs(grid_phase_w) / PHASE_VOLTAGE
        today, totals, third = self.today, self.totals, 1 / 3
        return {
            self._status: {
                "inverter_temperature": 30 + self.pv_w / 600,
                "boost_temperature": 28 + self.pv_w / 800,
                "dsp_temperature": 35.0,
                "operation_status": 6,
                "self_test_status": 9,
                "grid_mode": 1,
                "run_command": 1,
                "grid_connected": 1,
                "current_operating_mode": self._operating_mode(),
            },
            self._grid: {
                "voltage_a": PHASE_VOLTAGE,
                "voltage_b": PHASE_VOLTAGE + 0.4,
                "voltage_c": PHASE_VOLTAGE - 0.3,
                "frequency": 50.0,
                "current_a": grid_a,
                "current_b": grid_a,
                "current_c": grid_a,
                "active_power": round(self.grid_w),
                "reactive_power": 0,
                "apparent_power": abs(round(self.grid_w)),
                "phase_a_power": grid_phase_w,
                "phase_b_power": grid_phase_w,
                "phase_c_power": grid_phase_w,
            },
            self._backup: {
                "voltage_a": PHASE_VOLTAGE,
                "voltage_b": PHASE_VOLTAGE,
                "voltage_c": PHASE_VOLTAGE,
                "frequency": 50.0,
                "active_power": round(self.load_w),
                "phase_a_power": load_phase_w,
                "phase_b_power": load_phase_w,
                "phase_c_power": load_phase_w,
            },
            self._pv: {
                "bus_voltage": 650.0,
                "pv1_voltage": 380.0 if pv1_w else 0.0,
                "pv1_current": pv1_w / 380,
                "pv1_power": round(pv1_w),
                "pv2_voltage": 360.0 if pv2_w else 0.0,
                "pv2_current": pv2_w / 360,
                "pv2_power": round(pv2_w),
            },
            self._battery: {
                "llc_bus_voltage": 400.0,
                "discharge_voltage": battery_v,
                "discharge_current": max(battery_a, 0.0),
                "discharge_power": round(max(self.battery_w, 0.0)),
                "charge_voltage": battery_v,
                "charge_current": max(-battery_a, 0.0),
                "charge_power": round(max(-self.battery_w, 0.0)),
                "operating_status": 1,
                "voltage": battery_v,
                "current": battery_a,
                "soc": round(self.soc),
                "soh": 99,
                "temperature": 24,
                "max_cell_voltage": 3.30 + self.soc / 1000,
                "min_cell_voltage": 3.28 + self.soc / 1000,
                "max_cell_temperature": 25,
                "min_cell_temperature": 23,
                "power": round(self.battery_w),
                "nominal_capacity": round(self.battery_kwh),
            },
            self._energy: {
                **{f"daily_output_{p}": today["output"] * third for p in "abc"},
                **{f"daily_input_{p}": today["input"] * third for p in "abc"},
                **{f"daily_consumption_{p}": today["load"] * third for p in "abc"},
                "daily_charge": today["charge"],
                "daily_discharge": today["discharge"],
                **{f"daily_sell_{p}": today["sell"] * third for p in "abc"},
                **{f"daily_buy_{p}": today["buy"] * third for p in "abc"},
                "daily_pv_1": today["pv"] * 0.55,
                "daily_pv_2": today["pv"] * 0.45,
                **{f"output_{p}": totals["output"] * third for p in "abc"},
                "charge_total": totals["charge"],
                "discharge_total": totals["discharge"],
            },
        }


class HaloSimulator(_Simulator):
    """A HALO micro storage all-in-one (single phase)."""

    # HaloStatus.work_mode
    WORK_MODE_SELF_USE = 1
    WORK_MODE_VPP = 11

    def __init__(self, **kwargs: Any) -> None:
        """Build the device; see build_simulator for the arguments."""
        super().__init__(**kwargs)
        self._status = HaloStatus(self.unit)
        self._grid = HaloGrid(self.unit)
        self._backup = HaloBackup(self.unit)
        self._energy = HaloEnergy(self.unit)
        self._battery = HaloBattery(self.unit)

        self._put(
            self.unit.input,
            HaloIdentity(self.unit),
            {
                "serial_number": SIMULATED_SERIAL,
                "arm_version": 0x01020304,
                "dsp_version": 0x01020305,
                "hardware_version": 0x0100,
                "rated_power": self.model.rated_w,
                "rated_frequency": 50.0,
                "rated_voltage": PHASE_VOLTAGE,
                "battery_serial_number": 0x5100000000000001,
            },
        )
        self._put(
            self.unit.holding,
            HaloSettings(self.unit),
            {
                "dispatch_mode": 2,
                "active_power_setpoint": 0,
                "anti_starvation": 1,
                "force_charge_start_soc": 10,
                "off_grid_min_soc": 15,
                "self_use_soc": 10,
                "force_charge_stop_soc": 20,
                "discharge_min_soc": 10,
                "vpp_charge_power": 0,
                "vpp_discharge_power": 0,
                "vpp_min_soc": 10,
                "feed_in_enable": 0,
                "feed_in_power_limit": self.model.rated_w,
            },
        )
        self._put(self.unit.holding, HaloWorkModeSetting(self.unit), {"mode": 1})
        self._put(
            self.unit.holding,
            HaloDispatchState(self.unit),
            {"vpp_enable": 0, "vpp_mode": 3},
        )
        self._install_live_registers()

    @property
    def vpp_enabled(self) -> bool:
        """Whether VPP dispatch (4146) drives the battery."""
        return self._holding(4146) == 1

    def control(self) -> tuple[float | None, float]:
        """The VPP mode (4147) and powers (4148, 4150) while dispatch is on,
        else self-use (4134)."""
        if not self.vpp_enabled:
            return None, float(self._holding(4134))
        floor = float(self._holding(4152))
        mode = self._holding(4147)
        if mode == VPP_IDLE:
            return 0.0, floor
        if mode == VPP_CHARGE:
            return -float(self._holding32(4148, signed=False)), floor
        if mode == VPP_DISCHARGE:
            return float(self._holding32(4150, signed=False)), floor
        return None, floor

    def client(self) -> HyxiModbusClient:
        """The real HALO client on this simulator."""
        return _SimulatedHaloClient(self)

    def _live_values(self) -> dict[Component, dict[str, Any]]:
        grid_kw = self.grid_w / 1000
        load_kw = self.load_w / 1000
        return {
            self._status: {
                "switch_status": 1,
                "work_state": 3,
                "work_mode": (
                    self.WORK_MODE_VPP if self.vpp_enabled else self.WORK_MODE_SELF_USE
                ),
                "grid_state": 1,
                "insulation_resistance": 2000,
                "leakage_current": 0,
                "bus_voltage": 380.0,
                "ambient_temperature": 22.0,
                "ac_temperature": 30 + self.pv_w / 300,
                "dc_temperature": 28.0,
                "meter_online": 1,
            },
            self._grid: {
                "frequency": 50.0,
                "active_power": grid_kw,
                "reactive_power": 0,
                "apparent_power": abs(grid_kw),
                "power_factor": 1.0,
                "voltage": PHASE_VOLTAGE,
                "current": abs(self.grid_w) / PHASE_VOLTAGE,
                "phase_power": grid_kw,
            },
            self._backup: {
                "frequency": 50.0,
                "active_power": load_kw,
                "voltage": PHASE_VOLTAGE,
                "current": self.load_w / PHASE_VOLTAGE,
                "phase_power": load_kw,
            },
            self._energy: {
                "output_today": self.today["output"],
                "output_total": self.totals["output"],
                "battery_charged_total": self.totals["charge"],
                "battery_discharged_total": self.totals["discharge"],
                "input_today": self.today["input"],
                "input_total": self.totals["input"],
            },
            self._battery: {
                "pack_count": 1,
                "bms_state": 1,
                "soc": self.soc,
                "soh": 99.0,
                "temperature": 24.0,
                "power": self.battery_w / 1000,
                "cell_voltage_max": 3.30 + self.soc / 1000,
                "cell_voltage_min": 3.28 + self.soc / 1000,
                "cell_temperature_max": 25.0,
                "cell_temperature_min": 23.0,
                "capacity_ah": round(self.battery_kwh * 1000 / 51.2),
                "max_discharge_power": self.max_battery_w / 1000,
                "max_charge_power": self.max_battery_w / 1000,
            },
        }


def _simulated_device(device: dict, simulator: _Simulator) -> dict:
    """Name the simulated model, and add the grid power the way a P1 meter
    shows it (W, import positive) for the Energy Manager to read."""
    device["model"] = simulator.model.name
    grid_kw = device["metrics"].get("gridP")
    if grid_kw is not None:
        device["metrics"]["sim_p1_power"] = round(-grid_kw * 1000)
    return device


class _SimulatedHybridClient(HyxiHybridModbusClient):
    """The real HYX-H client, reporting the simulated model's name."""

    def __init__(self, simulator: _Simulator) -> None:
        super().__init__(simulator.unit, simulator.unit_id)
        self.simulator = simulator

    def _build_device(self) -> dict:
        return _simulated_device(super()._build_device(), self.simulator)


class _SimulatedHaloClient(HyxiModbusClient):
    """The real HALO client, reporting the simulated model's name."""

    def __init__(self, simulator: _Simulator) -> None:
        super().__init__(simulator.unit, simulator.unit_id)
        self.simulator = simulator

    def _build_device(self) -> dict:
        return _simulated_device(super()._build_device(), self.simulator)


def build_simulator(
    model_name: str | None,
    *,
    now: Callable[[], datetime],
    plant: Plant | None = None,
    unit_id: int = 1,
) -> HybridSimulator | HaloSimulator:
    """Build the simulator for `model_name` (the default for an unknown one).

    `now` returns the local, timezone-aware time the plant runs on.
    """
    model = simulated_model(model_name)
    simulator_class = HaloSimulator if model.family == FAMILY_HALO else HybridSimulator
    return simulator_class(
        model=model, now=now, unit_id=unit_id, plant=plant or Plant()
    )
