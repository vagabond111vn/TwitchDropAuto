import asyncio
import unittest
from datetime import timedelta
from unittest import mock

from app import main as m
from app.twitch import AuthError, Twitch, TwitchDown, TwitchError, now


def iso(hours):
    return (now() + timedelta(hours=hours)).isoformat()


def camp(cid, gid, end=50):
    drop = {"id": "d" + cid, "name": "d", "req": 60, "cur": 0, "claimed": False, "claim_id": None}
    drop |= {"start": iso(-5), "end": iso(end), "image": "", "rewards": []}
    game = {"id": gid, "name": gid, "slug": gid, "box": ""}
    c = {"id": cid, "name": cid, "status": "ACTIVE", "start": iso(-5), "end": iso(end), "linked": True}
    return c | {"link_url": "", "game": game, "allow": [], "drops": [drop]}


def stream(login, gid, viewers=5):
    s = {"id": login, "login": login, "name": login, "viewers": viewers, "game_id": gid, "game": gid}
    return s | {"broadcast_id": "1", "title": ""}


class Response:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def json(self, content_type=None):
        return self.body


class CoreTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.t = 1_000_000.0
        for p in (mock.patch.object(m.time, "time", lambda: self.t),):
            p.start()
            self.addCleanup(p.stop)
        c = self.c = m.Core()
        await c.db.open(":memory:")
        self.addAsyncCleanup(c.db.c.close)
        c.tw.token, c.tw.uid = "x", "1"
        c.next_val = c.next_ref = c.next_link = 1e12
        c.camps = [camp("A", "gA"), camp("B", "gB", 60)]  # gA ends first, so it is farmed first
        self.watched = []
        self.unwatchable = set()

        async def directory(slug, limit=30):
            return [stream(f"{slug}_{i}", slug, 100 - i) for i in range(20)]

        async def watch(ch):
            self.watched.append(ch["login"])
            return ch["login"] not in self.unwatchable

        async def streams(logins):
            return [stream(x, x.split("_")[0]) for x in logins]

        async def nothing(*a):
            return None

        tw = c.tw
        tw.directory, tw.watch, tw.streams = directory, watch, streams
        tw.spade = tw.inventory = tw.current = nothing

    async def run_ticks(self, seconds):
        end = self.t + seconds
        while self.t < end:
            self.t += await self.c.tick()

    async def test_unwatchable_channel_is_not_picked_again(self):
        self.unwatchable = {"gA_0"}
        await self.c.tick()
        await self.c.tick()
        self.assertEqual(self.watched, ["gA_0", "gA_1"])

    async def test_skip_moves_to_another_channel(self):
        await self.c.tick()
        with mock.patch.object(m, "core", self.c):
            await m.mining("skip")
        await self.c.tick()
        self.assertEqual(self.watched, ["gA_0", "gA_1"])

    async def test_game_without_progress_gives_way_to_next_game(self):
        await self.run_ticks(3600)
        self.assertTrue(any(x.startswith("gB") for x in self.watched), set(self.watched))

    async def test_progress_keeps_the_game(self):
        async def inventory():
            return {"dA": (int(self.t - 1_000_000) // 900, None, False)}

        self.c.tw.inventory = inventory
        self.c.camps = [camp("A", "gA"), camp("B", "gB", 60)]
        self.c.camps[0]["drops"][0]["req"] = 600
        await self.run_ticks(7200)
        self.assertFalse(any(x.startswith("gB") for x in self.watched), set(self.watched))

    async def test_directory_error_of_one_game_does_not_block_others(self):
        good = self.c.tw.directory

        async def directory(slug, limit=30):
            if slug == "gA":
                raise TwitchError("bad slug")
            return await good(slug)

        self.c.tw.directory = directory
        await self.c.tick()
        self.assertEqual(self.watched, ["gB_0"])

    async def test_failed_refresh_keeps_farming_old_list(self):
        async def campaigns():
            raise TwitchError("hash changed")

        self.c.tw.campaigns = campaigns
        self.c.next_ref = 0
        await self.c.tick()
        self.assertEqual(self.watched, ["gA_0"])
        self.assertEqual(self.c.next_ref, self.t + 300)

    async def test_refresh_requested_during_refresh_is_kept(self):
        async def campaigns():
            self.c.next_ref = 0
            return self.c.camps

        self.c.tw.campaigns = campaigns
        self.c.next_ref = 0
        await self.c.tick()
        self.assertEqual(self.c.next_ref, 0)

    async def test_seen_list_drops_oldest_not_active(self):
        active = [camp(f"n{i}", "gP") for i in range(170)]
        await self.c.db.set("seen", [c["id"] for c in active] + [f"o{i}" for i in range(1900)])

        async def campaigns():
            return active

        self.c.tw.campaigns = campaigns
        await self.c.refresh()
        seen = await self.c.db.get("seen")
        self.assertEqual(len(seen), 2000)
        self.assertLessEqual({c["id"] for c in active}, set(seen))
        self.assertNotIn("o0", seen)

    async def run_loop(self, tick):
        self.c.tick = tick
        task = asyncio.create_task(self.c.loop())
        await asyncio.sleep(0.1)
        task.cancel()

    async def test_wake_during_tick_is_not_lost(self):
        ticks = []

        async def tick():
            ticks.append(1)
            if len(ticks) == 1:
                self.c.wake.set()
            return 60

        await self.run_loop(tick)
        self.assertEqual(len(ticks), 2)

    async def auth_error_with(self, validate):
        async def tick():
            raise AuthError("currentUser null")

        self.c.tw.validate = validate
        await self.c.db.set("auth", {"token": "x"})
        await self.run_loop(tick)
        return await self.c.db.get("auth")

    async def test_auth_error_keeps_token_that_is_still_valid(self):
        async def validate(tok):
            return {"user_id": "1"}

        self.assertIsNotNone(await self.auth_error_with(validate))

    async def test_auth_error_keeps_token_when_twitch_cannot_answer(self):
        async def validate(tok):
            raise TwitchError("validate 503")

        self.assertIsNotNone(await self.auth_error_with(validate))

    async def test_auth_error_logs_out_when_token_is_revoked(self):
        async def validate(tok):
            return None

        self.assertIsNone(await self.auth_error_with(validate))
        self.assertIsNone(self.c.tw.token)


class TwitchTest(unittest.IsolatedAsyncioTestCase):
    async def test_json_503_is_an_outage_not_a_dead_session(self):
        t = Twitch()
        t.http = mock.Mock(post=lambda *a, **k: Response(503, {"error": "Service Unavailable", "status": 503}))
        with mock.patch("app.twitch.asyncio.sleep", mock.AsyncMock()):
            with self.assertRaises(TwitchDown):
                await t.campaigns()


class OriginTest(unittest.TestCase):
    def test_only_own_pages_and_non_browsers_may_write(self):
        host = {"host": "localhost:7900"}
        self.assertTrue(m.same_origin(host))
        self.assertTrue(m.same_origin(host | {"origin": "http://localhost:7900"}))
        self.assertFalse(m.same_origin(host | {"origin": "https://evil.example"}))
        self.assertFalse(m.same_origin(host | {"origin": "null"}))


if __name__ == "__main__":
    unittest.main()
