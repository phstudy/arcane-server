"""A leaderboard's rank rewards as the client reads them: the one place that builds LeaderboardChallengeRankedRewards.

Tables on this side list (best rank of the band, items as a row shows them, left to right). The client reads a band's
`min_rank` as its *last* rank (the band starts one after the band before it) and draws a row's items from the last to
the first, so both are turned around here.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from arcane_server.proto import serverproto_pb2 as pb

Items = Iterable[tuple[int, int]]


def ranked_rewards(bands: Sequence[tuple[int, Items]], last: int, table_id: int = 0) -> pb.LeaderboardChallengeRankedRewards:
    """`bands` for a board that pays ranks 1..`last`."""
    out = pb.LeaderboardChallengeRankedRewards(id=table_id)
    ends = [best - 1 for best, _ in bands[1:]] + [last]
    for (best, items), end in zip(bands, ends, strict=True):
        if best <= last:
            out.rewards.add(min_rank=min(end, last), rewards=[  # not guaranteed: the client tags it CHANCE
                pb.ItemCount(item_id=i, count=c, guaranteed=True) for i, c in reversed(list(items))])
    return out
