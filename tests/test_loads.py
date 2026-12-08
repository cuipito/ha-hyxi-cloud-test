"""Tests for the managed-load allocator."""

from custom_components.hyxi_cloud_dev.loads import (
    STARTS_WINDOW_S,
    Allocation,
    LoadAction,
    LoadMode,
    LoadPolicy,
    LoadRuntime,
    LoadState,
    ManagedLoad,
    SiteLimits,
    TickInput,
    allocate,
    battery_share_w,
    commit,
    managed_draw_w,
)

BOILER = ManagedLoad("boiler", min_power_w=2000, priority=2)
EV = ManagedLoad(
    "ev", min_power_w=1380, max_power_w=3680, step_w=230, priority=3, phases=(1,)
)


def tick(**kwargs) -> TickInput:
    """A tick at t=10000 s with the battery full, so loads get the surplus."""
    base = {
        "now": 10_000.0,
        "p1_w": 0.0,
        "battery_w": 0.0,
        "soc": 100.0,
        "max_charge_w": 5000.0,
        "ticks_needed": 1,
    }
    base.update(kwargs)
    return TickInput(**base)


def run(loads, runtime, t):
    return allocate(loads, runtime, t)


# ── Building blocks ───────────────────────────────────────────────────


def test_fit_power_on_off_and_modulating():
    assert BOILER.fit_power(500) == 2000
    assert not BOILER.modulating
    assert BOILER.top_power_w == 2000
    assert EV.modulating
    assert EV.top_power_w == 3680
    assert EV.fit_power(100) == 1380
    assert EV.fit_power(9999) == 3680
    # Rounded down to whole steps above the minimum.
    assert EV.fit_power(2000) == 1380 + 2 * 230
    no_step = ManagedLoad("x", min_power_w=1000, max_power_w=2000)
    assert no_step.fit_power(1234.5) == 1234.5


def test_draw_prefers_measured_power():
    assert LoadRuntime(on=True, power_w=1500).draw_w == 1500
    assert LoadRuntime(on=False, power_w=1500).draw_w == 0
    assert LoadRuntime(on=True, power_w=1500, measured_w=1200).draw_w == 1200
    assert LoadRuntime(on=True, measured_w=-5).draw_w == 0


def test_managed_draw_leaves_out_forced_and_unknown_loads():
    forced = ManagedLoad("plug", min_power_w=100, mode=LoadMode.FORCE_ON)
    runtime = {
        "boiler": LoadRuntime(on=True, power_w=2000),
        "plug": LoadRuntime(on=True, power_w=100),
    }
    assert managed_draw_w([BOILER, forced, EV], runtime) == 2000


def test_battery_share_by_policy():
    assert battery_share_w(tick(soc=50), 3000) == 3000
    assert battery_share_w(tick(soc=50, max_charge_w=1000), 3000) == 1000
    assert battery_share_w(tick(soc=50), -100) == 0
    assert battery_share_w(tick(soc=90), 3000) == 0
    load_first = tick(soc=50, policy=LoadPolicy.LOAD_FIRST)
    assert battery_share_w(load_first, 3000) == 0
    balanced = {"policy": LoadPolicy.BALANCED, "night_soc_target": 40}
    assert battery_share_w(tick(soc=30, **balanced), 3000) == 3000
    assert battery_share_w(tick(soc=50, **balanced), 3000) == 0


# ── Starting and stopping on surplus ──────────────────────────────────


def test_budget_counts_export_loads_and_battery_charge():
    runtime = {"boiler": LoadRuntime(on=True, power_w=2000)}
    result = run(
        [BOILER], runtime, tick(p1_w=-1000, battery_w=500, policy=LoadPolicy.LOAD_FIRST)
    )
    assert result.budget_w == 1000 + 2000 + 500 - 150


def test_starts_when_surplus_covers_minimum_plus_margin():
    result = run([BOILER], {}, tick(p1_w=-2400))
    assert result.actions["boiler"] == LoadAction(
        "boiler", True, 2000, LoadState.RUNNING, 0, 0
    )
    short = run([BOILER], {}, tick(p1_w=-2300))
    assert short.actions["boiler"].state is LoadState.WAITING_SURPLUS


def test_start_needs_consecutive_ticks():
    t = tick(p1_w=-3000, ticks_needed=2)
    first = run([BOILER], {}, t)
    assert first.actions["boiler"].state is LoadState.WAITING_START
    assert first.actions["boiler"].surplus_ticks == 1
    runtime = commit({}, first, t.now)
    second = run([BOILER], runtime, t)
    assert second.actions["boiler"].on


def test_only_one_start_per_tick_and_priority_first():
    pump = ManagedLoad("pump", min_power_w=500, priority=9)
    result = run([pump, BOILER], {}, tick(p1_w=-6000))
    assert result.actions["boiler"].on
    assert result.actions["pump"].state is LoadState.WAITING_START


def test_modulating_load_takes_what_is_left():
    result = run([EV], {}, tick(p1_w=-3000))
    # 3000 - 150 margin - 200 start margin = 2650 -> 1380 + 5 * 230 = 2530.
    assert result.actions["ev"].power_w == 2530
    runtime = {"ev": LoadRuntime(on=True, power_w=2530, last_on=0)}
    more = run([EV], runtime, tick(p1_w=-1000))
    assert more.actions["ev"].power_w == 1380 + 8 * 230
    assert more.actions["ev"].state is LoadState.RUNNING


def test_running_load_stops_after_sustained_deficit():
    runtime = {"boiler": LoadRuntime(on=True, power_w=2000, last_on=0)}
    t = tick(p1_w=500, ticks_needed=2)
    first = run([BOILER], runtime, t)
    assert first.actions["boiler"].on
    assert first.actions["boiler"].deficit_ticks == 1
    runtime = commit(runtime, first, t.now)
    second = run([BOILER], runtime, t)
    assert not second.actions["boiler"].on
    assert second.actions["boiler"].state is LoadState.WAITING_SURPLUS


def test_min_on_time_keeps_load_running_through_deficit():
    runtime = {"boiler": LoadRuntime(on=True, power_w=2000, last_on=9_900)}
    result = run([BOILER], runtime, tick(p1_w=1500))
    assert result.actions["boiler"].on
    assert result.actions["boiler"].state is LoadState.MIN_ON


def test_min_off_and_starts_cap_block_a_start():
    t = tick(p1_w=-5000)
    min_off = {"boiler": LoadRuntime(last_off=9_900)}
    assert run([BOILER], min_off, t).actions["boiler"].state is LoadState.MIN_OFF
    capped = {"boiler": LoadRuntime(starts=(9_000.0, 9_100.0, 9_200.0, 9_300.0))}
    assert run([BOILER], capped, t).actions["boiler"].state is LoadState.STARTS_CAPPED
    old = {"boiler": LoadRuntime(starts=(1.0, 2.0, 3.0, 4.0))}
    assert run([BOILER], old, t).actions["boiler"].on


def test_lowest_priority_gives_way_first():
    pump = ManagedLoad("pump", min_power_w=1000, priority=9)
    runtime = {
        "boiler": LoadRuntime(on=True, power_w=2000, last_on=0),
        "pump": LoadRuntime(on=True, power_w=1000, last_on=0),
    }
    # 2500 W of surplus covers the boiler but not both.
    result = run([BOILER, pump], runtime, tick(p1_w=650))
    assert result.actions["boiler"].on
    assert not result.actions["pump"].on


def test_battery_first_holds_surplus_for_battery():
    result = run([BOILER], {}, tick(p1_w=-3000, soc=50))
    assert not result.actions["boiler"].on
    assert result.battery_target_w == 2850
    full = run([BOILER], {}, tick(p1_w=-3000, soc=50, max_charge_w=500))
    assert full.actions["boiler"].on
    assert full.battery_target_w == 500


def test_load_first_gives_battery_the_rest():
    result = run([BOILER], {}, tick(p1_w=-3000, soc=50, policy=LoadPolicy.LOAD_FIRST))
    assert result.actions["boiler"].on
    assert result.battery_target_w == 850


# ── Modes ─────────────────────────────────────────────────────────────


def test_off_force_and_not_ready():
    off = ManagedLoad("a", min_power_w=100, mode=LoadMode.OFF)
    forced = ManagedLoad("b", min_power_w=100, max_power_w=300, mode=LoadMode.FORCE_ON)
    runtime = {"ev": LoadRuntime(ready=False, on=True, power_w=2000)}
    result = run([off, forced, EV], runtime, tick(p1_w=-9000))
    assert result.actions["a"].state is LoadState.OFF
    assert result.actions["b"] == LoadAction("b", True, 300, LoadState.FORCED)
    assert result.actions["ev"].state is LoadState.NOT_READY
    assert not result.actions["ev"].on


def test_battery_mode_may_run_from_battery():
    load = ManagedLoad("hp", min_power_w=1500, mode=LoadMode.SOLAR_BATTERY)
    result = run([load], {}, tick(p1_w=0, battery_feed_w=2000))
    assert result.actions["hp"].on
    solar_only = ManagedLoad("hp", min_power_w=1500)
    assert not run([solar_only], {}, tick(p1_w=0, battery_feed_w=2000)).actions["hp"].on


def test_cheap_grid_needs_import_limit_and_slot():
    load = ManagedLoad("ev", min_power_w=1400, mode=LoadMode.SOLAR_CHEAP_GRID)
    in_slot = {"ev": LoadRuntime(grid_allowed=True)}
    no_limit = run([load], in_slot, tick(p1_w=300))
    assert not no_limit.actions["ev"].on
    limits = SiteLimits(import_limit_w=10_000)
    assert run([load], in_slot, tick(p1_w=300, limits=limits)).actions["ev"].on
    assert not run([load], {}, tick(p1_w=300, limits=limits)).actions["ev"].on


def test_safety_stop_sheds_and_blocks_starts():
    runtime = {"boiler": LoadRuntime(on=True, power_w=2000, last_on=9_990)}
    result = run([BOILER], runtime, tick(p1_w=-5000, safety_stop=True))
    assert result.actions["boiler"].state is LoadState.SHED_SAFETY
    idle = run([BOILER], {}, tick(p1_w=-5000, safety_stop=True))
    assert idle.actions["boiler"].state is LoadState.SHED_SAFETY
    # Battery-mode loads are shed too: a safety stop withholds the battery.
    hp = ManagedLoad("hp", min_power_w=1500, mode=LoadMode.SOLAR_BATTERY)
    hp_rt = {"hp": LoadRuntime(on=True, power_w=1500, last_on=0)}
    shed = run([hp], hp_rt, tick(safety_stop=True, battery_feed_w=3000))
    assert shed.actions["hp"].state is LoadState.SHED_SAFETY


def test_external_follows_target_within_timers():
    load = ManagedLoad(
        "ev", min_power_w=1380, max_power_w=11000, step_w=230, mode=LoadMode.EXTERNAL
    )
    t = tick(p1_w=2000)
    start = run([load], {"ev": LoadRuntime(external_target_w=4000)}, t)
    assert start.actions["ev"] == LoadAction("ev", True, 3910, LoadState.RUNNING)
    running = {
        "ev": LoadRuntime(on=True, power_w=3910, last_on=0, external_target_w=6000)
    }
    assert run([load], running, t).actions["ev"].power_w == 5980
    stop = {"ev": LoadRuntime(on=True, power_w=3910, last_on=0, external_target_w=0)}
    assert run([load], stop, t).actions["ev"].state is LoadState.EXTERNAL_OFF
    hold = {
        "ev": LoadRuntime(on=True, power_w=3910, last_on=9_990, external_target_w=0)
    }
    assert run([load], hold, t).actions["ev"] == LoadAction(
        "ev", True, 3910, LoadState.MIN_ON
    )
    hold_default = {"ev": LoadRuntime(on=True, last_on=9_990, external_target_w=0)}
    assert run([load], hold_default, t).actions["ev"].power_w == 1380
    min_off = {"ev": LoadRuntime(last_off=9_990, external_target_w=4000)}
    assert run([load], min_off, t).actions["ev"].state is LoadState.MIN_OFF
    capped = {"ev": LoadRuntime(starts=(9_990.0,) * 4, external_target_w=4000)}
    assert run([load], capped, t).actions["ev"].state is LoadState.STARTS_CAPPED


def test_external_without_target_falls_back_to_solar():
    load = ManagedLoad("b", min_power_w=2000, mode=LoadMode.EXTERNAL)
    assert run([load], {}, tick(p1_w=-3000)).actions["b"].on


def test_external_waits_its_turn_to_start():
    ext = ManagedLoad("z", min_power_w=1000, mode=LoadMode.EXTERNAL, priority=9)
    runtime = {"z": LoadRuntime(external_target_w=1000)}
    result = run([BOILER, ext], runtime, tick(p1_w=-3000))
    assert result.actions["boiler"].on
    assert result.actions["z"].state is LoadState.WAITING_START


# ── Grid limits ───────────────────────────────────────────────────────


def test_phase_limit_refuses_start():
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(15, 0, 0))
    result = run([BOILER], {}, tick(p1_w=-5000, limits=limits))
    assert result.actions["boiler"].state is LoadState.LIMITED_PHASE
    other_phase = ManagedLoad("boiler", min_power_w=2000, phases=(2,))
    assert run([other_phase], {}, tick(p1_w=-5000, limits=limits)).actions["boiler"].on


def test_phase_limit_caps_modulating_start_and_increase():
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(10, 0, 0))
    # 10 A of room on L1 = 2300 W.
    result = run([EV], {}, tick(p1_w=-9000, limits=limits))
    assert result.actions["ev"].power_w == 2300
    # Running at 1380 W with 6 A (1380 W) left on L1.
    runtime = {"ev": LoadRuntime(on=True, power_w=1380, last_on=0)}
    tight = SiteLimits(phase_limit_a=20, phase_current_a=(14, 0, 0))
    more = run([EV], runtime, tick(p1_w=-9000, limits=tight))
    assert more.actions["ev"].power_w == 1380 + 1380


def test_phase_overload_sheds_lowest_priority_first():
    pump = ManagedLoad("pump", min_power_w=1150, priority=9)
    runtime = {
        "boiler": LoadRuntime(on=True, power_w=2000, last_on=9_990),
        "pump": LoadRuntime(on=True, power_w=1150, last_on=9_990),
    }
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(22, 0, 0))
    result = run([BOILER, pump], runtime, tick(p1_w=-9000, limits=limits))
    assert result.actions["pump"].state is LoadState.LIMITED_PHASE
    assert not result.actions["pump"].on
    assert result.actions["boiler"].on


def test_phase_overload_throttles_modulating_load():
    runtime = {"ev": LoadRuntime(on=True, power_w=3680, last_on=9_990)}
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(24, 0, 0))
    result = run([EV], runtime, tick(p1_w=-9000, limits=limits))
    # 4 A over: 3680 - 920 = 2760.
    assert result.actions["ev"] == LoadAction("ev", True, 2760, LoadState.LIMITED_PHASE)


def test_phase_overload_ignores_forced_and_unaffected_loads():
    forced = ManagedLoad("f", min_power_w=1000, mode=LoadMode.FORCE_ON)
    other = ManagedLoad("o", min_power_w=1000, phases=(2,))
    runtime = {
        "f": LoadRuntime(on=True, power_w=1000),
        "o": LoadRuntime(on=True, power_w=1000, last_on=0),
    }
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(25, 0, 0))
    result = run([forced, other], runtime, tick(p1_w=-9000, limits=limits))
    assert result.actions["f"].state is LoadState.FORCED
    assert result.actions["o"].state is LoadState.RUNNING


def test_external_refused_by_phase_limit():
    load = ManagedLoad("ev", min_power_w=1380, mode=LoadMode.EXTERNAL)
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(19, 0, 0))
    runtime = {"ev": LoadRuntime(external_target_w=1380)}
    result = run([load], runtime, tick(limits=limits))
    assert result.actions["ev"].state is LoadState.LIMITED_PHASE


def test_external_increase_capped_by_phase():
    load = ManagedLoad(
        "ev", min_power_w=1380, max_power_w=3680, step_w=230, mode=LoadMode.EXTERNAL
    )
    limits = SiteLimits(phase_limit_a=20, phase_current_a=(14, 0, 0))
    runtime = {
        "ev": LoadRuntime(on=True, power_w=1380, last_on=0, external_target_w=3680)
    }
    result = run([load], runtime, tick(limits=limits))
    assert result.actions["ev"].power_w == 1380 + 1380
    onoff = ManagedLoad("p", min_power_w=1000, mode=LoadMode.EXTERNAL)
    on_rt = {"p": LoadRuntime(on=True, power_w=500, last_on=0, external_target_w=1000)}
    assert run([onoff], on_rt, tick(limits=limits)).actions["p"].power_w == 1000


def test_import_peak_overrun_makes_loads_give_way():
    runtime = {"boiler": LoadRuntime(on=True, power_w=2000, last_on=0)}
    limits = SiteLimits(peak_limit_w=2500, peak_projected_w=4000)
    result = run([BOILER], runtime, tick(p1_w=0, limits=limits))
    assert result.actions["boiler"].state is LoadState.LIMITED_PEAK
    idle = run([BOILER], {}, tick(p1_w=-2400, limits=limits))
    assert idle.actions["boiler"].state is LoadState.LIMITED_PEAK


def test_peak_headroom_limits_grid_feeding():
    load = ManagedLoad("ev", min_power_w=1400, mode=LoadMode.SOLAR_CHEAP_GRID)
    runtime = {"ev": LoadRuntime(grid_allowed=True)}
    limits = SiteLimits(import_limit_w=10_000, peak_limit_w=2500, peak_projected_w=1500)
    assert not run([load], runtime, tick(p1_w=300, limits=limits)).actions["ev"].on
    roomy = SiteLimits(import_limit_w=10_000, peak_limit_w=5000, peak_projected_w=1500)
    assert run([load], runtime, tick(p1_w=300, limits=roomy)).actions["ev"].on


# ── Recording an allocation ───────────────────────────────────────────


def test_commit_records_starts_stops_and_counters():
    runtime = {
        "a": LoadRuntime(on=True, power_w=1000, last_on=1.0, starts=(1.0,)),
        "b": LoadRuntime(starts=(10_000.0 - STARTS_WINDOW_S - 1,)),
    }
    allocation = Allocation(
        0,
        0,
        {
            "a": LoadAction("a", False, 0, LoadState.WAITING_SURPLUS),
            "b": LoadAction("b", True, 500, LoadState.RUNNING, 3, 0),
            "c": LoadAction("c", False, 0, LoadState.WAITING_START, 1, 0),
        },
    )
    new = commit(runtime, allocation, 10_000.0)
    assert not new["a"].on
    assert new["a"].last_off == 10_000.0
    assert new["a"].power_w == 0
    assert new["b"].on
    assert new["b"].last_on == 10_000.0
    assert new["b"].starts == (10_000.0,)
    assert new["b"].power_w == 500
    assert new["b"].surplus_ticks == 3
    assert new["c"].surplus_ticks == 1
    assert new["c"].last_on is None


def test_grid_allowance_comes_on_top_of_the_surplus():
    """A grid allowance adds to the surplus, and a house import doesn't eat
    into it; the battery's share comes from the surplus only, and what the
    loads leave of the allowance isn't battery charge."""
    importing = run([EV], {}, tick(p1_w=1000, grid_allowance_w=2000))
    assert importing.actions["ev"].on
    assert importing.actions["ev"].power_w == 1380 + 2 * 230 - 230

    battery_first = run(
        [EV], {}, tick(p1_w=-1000, soc=50, battery_first_soc=80, grid_allowance_w=2000)
    )
    assert battery_first.battery_target_w == 850
    assert battery_first.actions["ev"].power_w == 1380 + 230

    unused = run([], {}, tick(p1_w=-1000, grid_allowance_w=2000))
    assert unused.battery_target_w == 850
