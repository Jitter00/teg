"""The MCP server, through an in-memory MCP client, against libvirt's test driver."""

import anyio
from mcp.client.client import Client

from teg.mcp_server import server

EXPECTED_TOOLS = {
    "list_vms",
    "get_vm",
    "list_device_types",
    "list_lab_networks",
    "create_vm",
    "start_vm",
    "stop_vm",
    "attach_network",
    "detach_network",
    "create_lab_network",
    "remove_lab_network",
    "remove_vm",
}


def run(coro_fn):
    return anyio.run(coro_fn)


async def _call(client, tool, **args):
    return await client.call_tool(tool, args)


def test_tools_and_annotations():
    async def main():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    tools = {t.name: t for t in run(main)}
    assert set(tools) == EXPECTED_TOOLS
    assert tools["list_vms"].annotations.read_only_hint is True
    assert tools["remove_vm"].annotations.destructive_hint is True
    assert tools["remove_lab_network"].annotations.destructive_hint is True
    assert tools["create_vm"].annotations.destructive_hint is False
    # No file-path parameters: the model can't make teg read arbitrary files.
    assert set(tools["create_vm"].input_schema["properties"]) == {"name", "device_type", "networks"}


def test_build_a_link_and_tear_it_down(lab):
    async def main():
        async with Client(server) as client:
            nets = await _call(client, "create_lab_network", count=1)
            assert nets.structured_content["result"][0]["name"] == "p2p_1"
            again = await _call(client, "create_lab_network", count=1)  # p2p_1 is still unused
            assert again.structured_content["result"][0] == {
                "name": "p2p_1",
                "bridge": "virbr1",
                "reused": True,
            }
            for name in ("srx1", "srx2"):
                created = await _call(client, "create_vm", name=name, device_type="srx", networks=["p2p_1"])
                assert not created.is_error, created.content
            link = await _call(client, "list_lab_networks")
            p2p = [n for n in link.structured_content["result"] if n["name"] == "p2p_1"][0]
            assert p2p["vms"] == ["srx1", "srx2"]

            info = await _call(client, "get_vm", name="srx1")
            assert info.structured_content["networks"] == ["default", "p2p_1"]

            stopped = await _call(client, "stop_vm", names=["srx1", "nope"])
            results = stopped.structured_content["result"]
            assert results[0]["result"] in ("stopped gracefully", "forced off")
            assert "not found" in results[1]["error"]

            removed = await _call(client, "remove_vm", names=["srx1", "srx2", "test"])
            results = removed.structured_content["result"]
            assert [r.get("undefined") for r in results[:2]] == [True, True]
            assert "not created by teg" in results[2]["error"]

            gone = await _call(client, "remove_lab_network", name="p2p_1")
            assert not gone.is_error

    run(main)


def test_errors_reach_the_model_as_tool_errors(lab):
    async def main():
        async with Client(server) as client:
            bad_name = await _call(client, "create_vm", name="../../etc/x", device_type="srx")
            no_names = await _call(client, "stop_vm", names=[])
            return bad_name, no_names

    bad_name, no_names = run(main)
    assert bad_name.is_error and "invalid VM name" in bad_name.content[0].text
    assert no_names.is_error and "at least one VM name" in no_names.content[0].text
