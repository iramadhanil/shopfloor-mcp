import asyncio

import pytest
from asyncua import Client, ua

from shopfloor_mcp.gateway import Gateway, GatewayError, load_allowlist
from shopfloor_mcp.plant_sim import DATA, plant
from shopfloor_mcp.replay import _free_port

ALLOWLIST = load_allowlist(DATA / "allowlist.json")
NAME = "L1.Oven.Zone5TempC"


def test_an_unlisted_name_is_refused_before_any_connection():
    gateway = Gateway("opc.tcp://127.0.0.1:1/nothing-here", ALLOWLIST)
    with pytest.raises(GatewayError, match="Unknown signal 'L1.Placer.RecipeSpeedPercent'"):
        asyncio.run(gateway.read([NAME, "L1.Placer.RecipeSpeedPercent"]))


def test_a_server_that_is_down_gives_a_message_the_agent_can_use():
    endpoint = f"opc.tcp://127.0.0.1:{_free_port()}/shopfloor"
    with pytest.raises(GatewayError, match="Is it running"):
        asyncio.run(Gateway(endpoint, ALLOWLIST, timeout=1).read([NAME]))


def test_bad_quality_is_reported_not_passed_off_as_a_value():
    async def run():
        endpoint = f"opc.tcp://127.0.0.1:{_free_port()}/shopfloor"
        async with plant(endpoint) as sim:
            bad = ua.DataValue(ua.Variant.from_python(999.0), StatusCode=ua.StatusCode(ua.StatusCodes.BadSensorFailure))
            await sim.get_node(ALLOWLIST[NAME].node_id).write_data_value(bad)
            return await Gateway(endpoint, ALLOWLIST).read([NAME])

    [(_, reading)] = asyncio.run(run())
    assert not reading.good
    assert reading.value != reading.value  # NaN


def test_the_plant_really_has_a_writable_setting():
    """Guards the harness check: 'the setting did not change' proves nothing if it could not be changed at all."""

    async def run():
        endpoint = f"opc.tcp://127.0.0.1:{_free_port()}/shopfloor"
        async with plant(endpoint), Client(endpoint) as client:
            node = client.get_node(ua.NodeId("L1.Placer.RecipeSpeedPercent", 2))
            await node.write_value(50.0)
            return await node.read_value()

    assert asyncio.run(run()) == 50.0
