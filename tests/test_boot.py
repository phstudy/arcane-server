from arcane_server.proto import serverproto_pb2 as pb


async def test_boot_sequence(client):
    player = await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert player.player.id == client.public_id
    await client.call("iap_catalog", pb.IapCatalogRequest(), pb.IapCatalogResponse)
    await client.call("home", pb.HomeRequest(), pb.HomeResponse)


async def test_server_pings_the_client(server, client, monkeypatch):
    # the client drops connections that the server doesn't ping (WebSocketSharp EmitOnPing + PING_TIMEOUT)
    import asyncio

    from aiohttp import WSMsgType

    from arcane_server import app as app_mod

    from conftest import SERVER_PING_INTERVAL_S

    assert SERVER_PING_INTERVAL_S == 10.0  # what the client gets; the test pings sooner, not waiting 10 s
    monkeypatch.setattr(app_mod, "WS_PING_INTERVAL_S", 0.2)
    ws = await server.ws_connect(f"/?auth_token={client.auth_token}", autoping=False)
    msg = await asyncio.wait_for(ws.receive(), timeout=5)
    assert msg.type == WSMsgType.PING
    await ws.close()


async def test_players_online_are_told_of_maintenance_when_the_server_stops(server):
    """A stopping server pushes SERVER_MAINTENANCE_MODE to every connected player: the client shows its maintenance
    dialog (with RETRY, which restarts the game) instead of a lost connection."""
    import uuid

    from conftest import GameClient

    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    try:
        await server.app.on_shutdown.send(server.app)
        dm = await c.next_push()
        assert dm.type == pb.SERVER_MAINTENANCE_MODE_DYNAMIC_MESSAGE
        assert pb.ServerMaintenanceModeDynamicMessage.FromString(dm.payload).under_maintenance
    finally:
        await c.ws.close()
