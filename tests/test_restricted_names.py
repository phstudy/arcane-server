"""Names the client's own filter refuses are refused by the server too (USERNAME_IS_RESTRICTED)."""

from __future__ import annotations

import pytest

from arcane_server.profanity import Filter, normalize
from arcane_server.proto import serverproto_pb2 as pb


def test_normalize_reads_look_alikes_and_drops_accents():
    assert normalize("B4D!") == "badi"
    assert normalize("Bád") == "bad"
    assert normalize("a-b.c") == "a b c"


def test_fuzzy_exact_and_white_listed_words():
    f = Filter(fuzzy=["bad"], exact=["x@y"], white=["badge"])
    assert f.restricted("so bad") and f.restricted("BAAAD") and f.restricted("b a d") and f.restricted("8@d")
    assert not f.restricted("my badge")  # a white-listed word covers the match
    assert f.restricted("my x@y") and f.restricted("X@Y")
    assert not f.restricted("ax@yz")  # exact words only as whole words
    assert not f.restricted("good name")


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.app[GAME]


def _a_fuzzy_word(game) -> str:
    return game.gamedata.single("constants")["profanityBlackListFuzzy"][0]


async def test_restricted_player_and_club_names(client, game):
    word = _a_fuzzy_word(game)
    res = await client.call_raw("update_player_profile", pb.UpdatePlayerProfileRequest(new_username=f"x{word}x"))
    assert res.response_code == pb.USERNAME_IS_RESTRICTED
    await client.call("update_player_profile", pb.UpdatePlayerProfileRequest(new_username="Fine Name"),
                      pb.UpdatePlayerProfileResponse)
    res = await client.call_raw("create_club", pb.CreateClubRequest(name=f"The {word.upper()} club",
                                                                    settings=pb.ClubSettings()))
    assert res.response_code == pb.USERNAME_IS_RESTRICTED
