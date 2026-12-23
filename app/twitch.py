import aiohttp, asyncio, re, json, base64, secrets
from datetime import datetime, timezone

WEB = "kimne78kx3ncx6brgo4mv6wki5h1ko"
CLIENTS = {
    "ue6666qo983tsx6so1t0vnawi233wa": (
        "https://android.tv.twitch.tv",
        "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36",
    ),
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": (
        "https://m.twitch.tv",
        "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.8078.54 Mobile Safari/537.36",
    ),
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": (
        "https://www.twitch.tv",
        "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) tv.twitch.android.app/31.8.0/3108006",
    ),
    WEB: (
        "https://www.twitch.tv",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36",
    ),
}
DEFAULT = "ue6666qo983tsx6so1t0vnawi233wa"
Q = {
    "GetStreamInfo": (
        "VideoPlayerStreamInfoOverlayChannel",
        ["198492e0857f6aedead9665c81c5a06d67b25b58034649687124083ff288597d"],
    ),
    "ClaimCommunityPoints": (
        "ClaimCommunityPoints",
        ["46aaeebe02c99afdf4fc97c7c0cba964124bf6b0af229395f1f6d1feed05b3d0"],
    ),
    "ClaimDrop": ("DropsPage_ClaimDropRewards", ["a455deea71bdc9015b78eb49f4acfbce8baa7ccbedd28e549bb025bd0f751930"]),
    "ChannelPointsContext": (
        "ChannelPointsContext",
        ["374314de591e69925fce3ddc2bcf085796f56ebb8cad67a0daa3165c03adc345"],
    ),
    "Inventory": (
        "Inventory",
        [
            "8337eb8541b314040b0edde0c09c5c7a2783ba1960aa9edfbf3bac16d0fec404",
            "d86775d0ef16a63a33ad52e80eaff963b2d5b72fada7c991504a57496e1d8e4b",
        ],
    ),
    "CurrentDrop": ("DropCurrentSessionContext", ["4d06b702d25d652afb9ef835d2a550031f1cf762b193523a92166f40ea3d142b"]),
    "Campaigns": (
        "ViewerDropsDashboard",
        [
            "c16bb890cc8ce7647a96ee69cd313d423a378a3dedadf630a1017cde18975feb",
            "d9cae7761dafab85908c85e6683cb4201b449e66ac3bb5e894f15ff12aeafaa7",
        ],
    ),
    "CampaignDetails": ("DropCampaignDetails", ["039277bf98f3130929262cc7c6efd9c141ca3749cb6dca442fc8ead9a53f77c1"]),
    "PlaybackAccessToken": (
        "PlaybackAccessToken",
        ["ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9"],
    ),
    "GameDirectory": (
        "DirectoryPage_Game",
        [
            "86bcceb4e8b1a51256ff8eed8bd8aae4acacf80d737efe904f84f3aeadf8cafd",
            "cb5dc816e139dcb8a118f14b4b677d59abc224a4b016c4bc2bb00a47fe0ddec4",
        ],
    ),
}
RETRY = (
    "service error",
    "service timeout",
    "service unavailable",
    "context deadline exceeded",
    "PersistedQueryNotFound",
)


class AuthError(Exception):
    pass


class TwitchError(Exception):
    pass


class TwitchDown(TwitchError):
    """Twitch as a whole is not answering, as opposed to one refused query."""


def ts(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def now():
    return datetime.now(timezone.utc)


def box(u):
    return re.sub(r"\{width\}x\{height\}|\d+x\d+(?=\.\w+$)", "144x192", u or "")


def slug(n):
    return re.sub(r"[^a-z0-9]+", "-", (n or "").lower()).strip("-")


class Twitch:
    def __init__(s):
        s.http = None
        s.token = None
        s.cid = DEFAULT
        s.uid = None
        s.device = secrets.token_hex(16)
        s.sid = secrets.token_hex(8)
        s.hidx = {}
        s.spade_url = None

    async def start(s):
        s.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))

    def hdr(s, auth=True):
        u, a = CLIENTS.get(s.cid, CLIENTS[DEFAULT])
        h = {
            "Client-Id": s.cid,
            "User-Agent": a,
            "X-Device-Id": s.device,
            "Client-Session-Id": s.sid,
            "Origin": u,
            "Referer": u + "/",
            "Accept-Language": "en-US",
        }
        if auth and s.token:
            h["Authorization"] = f"OAuth {s.token}"
        return h

    def op(s, n, v):
        o, h = Q[n]
        return {
            "operationName": o,
            "variables": v or {},
            "extensions": {"persistedQuery": {"version": 1, "sha256Hash": h[s.hidx.get(n, 0)]}},
        }

    async def gqlm(s, items):
        err = ""
        for a in range(4):
            async with s.http.post(
                "https://gql.twitch.tv/gql", json=[s.op(n, v) for n, v in items], headers=s.hdr()
            ) as r:
                if r.status == 401:
                    raise AuthError("401")
                bad = r.status >= 400
                j = None if bad else await r.json(content_type=None)
            if bad:
                err = f"HTTP {r.status}"
                await asyncio.sleep(2 + a * 3)
                continue
            if isinstance(j, dict):
                j = [j]
            retry = False
            for (n, _), x in zip(items, j):
                for e in x.get("errors") or []:
                    m = e.get("message", "")
                    err = m
                    if m == "PersistedQueryNotFound" and len(Q[n][1]) > s.hidx.get(n, 0) + 1:
                        s.hidx[n] = s.hidx.get(n, 0) + 1
                    if m in RETRY:
                        retry = True
                    elif "unauthorized" in m.lower() or "unauthenticated" in m.lower():
                        raise AuthError(m)
                    elif not x.get("data"):
                        raise TwitchError(f"{n}: {m}")
            if not retry:
                return [x.get("data") or {} for x in j]
            await asyncio.sleep(2 + a * 3)
        raise TwitchDown(f"GQL: {err}")

    async def gql(s, n, v=None):
        return (await s.gqlm([(n, v)]))[0]

    async def device_start(s):
        async with s.http.post(
            "https://id.twitch.tv/oauth2/device", headers=s.hdr(False), data={"client_id": s.cid, "scopes": ""}
        ) as r:
            j = await r.json(content_type=None)
        if "device_code" not in j:
            raise TwitchError(j.get("message", "device"))
        return j

    async def device_poll(s, code):
        async with s.http.post(
            "https://id.twitch.tv/oauth2/token",
            headers=s.hdr(False),
            data={
                "client_id": s.cid,
                "device_code": code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
        ) as r:
            return await r.json(content_type=None) if r.status == 200 else None

    async def validate(s, tok):
        async with s.http.get("https://id.twitch.tv/oauth2/validate", headers={"Authorization": f"OAuth {tok}"}) as r:
            if r.status == 401:
                return None
            if r.status != 200:
                raise TwitchError(f"validate {r.status}")
            return await r.json(content_type=None)

    async def profile(s):
        try:
            async with s.http.get(
                "https://api.twitch.tv/helix/users", headers={"Client-Id": s.cid, "Authorization": f"Bearer {s.token}"}
            ) as r:
                return ((await r.json(content_type=None)).get("data") or [{}])[0] if r.status == 200 else {}
        except Exception:
            return {}

    async def campaigns(s):
        u = (await s.gql("Inventory", {"fetchRewardCampaigns": False})).get("currentUser")
        if not u:
            raise AuthError("currentUser null")
        inv = u.get("inventory") or {}
        prog = {c["id"]: c for c in inv.get("dropCampaignsInProgress") or []}
        claimed = {b["id"]: ts(b["lastAwardedAt"]) for b in inv.get("gameEventDrops") or [] if b.get("lastAwardedAt")}
        dash = ((await s.gql("Campaigns", {"fetchRewardCampaigns": False})).get("currentUser") or {}).get(
            "dropCampaigns"
        )
        if dash is None:
            raise TwitchError(
                "Twitch trả dropCampaigns=null: token này (client TV) không được xem danh sách Drops, hãy đăng nhập lại bằng liên kết Android"
            )
        ids = [c["id"] for c in dash if c.get("status") in ("ACTIVE", "UPCOMING")]
        det = {}
        for i in range(0, len(ids), 20):
            for d in await s.gqlm(
                [("CampaignDetails", {"channelLogin": str(s.uid), "dropID": x}) for x in ids[i : i + 20]]
            ):
                c = (d.get("user") or {}).get("dropCampaign")
                if c:
                    det[c["id"]] = c
        return [norm(det[i], prog.get(i), claimed) for i in ids if i in det and det[i].get("game")]

    async def directory(s, sl, limit=30):
        d = await s.gql(
            "GameDirectory",
            {
                "limit": limit,
                "slug": sl,
                "imageWidth": 50,
                "includeCostreaming": False,
                "options": {
                    "broadcasterLanguages": [],
                    "freeformTags": None,
                    "includeRestricted": ["SUB_ONLY_LIVE"],
                    "recommendationsContext": {"platform": "web"},
                    "sort": "VIEWER_COUNT",
                    "systemFilters": ["DROPS_ENABLED"],
                    "tags": [],
                    "requestID": "JIRA-VXP-2397",
                },
                "sortTypeIsRecency": False,
            },
        )
        return [
            {
                "id": n["broadcaster"]["id"],
                "login": n["broadcaster"]["login"],
                "name": n["broadcaster"].get("displayName") or n["broadcaster"]["login"],
                "viewers": n.get("viewersCount") or 0,
                "game_id": (n.get("game") or {}).get("id"),
                "game": (n.get("game") or {}).get("name") or "",
                "broadcast_id": n.get("id"),
                "title": n.get("title") or "",
            }
            for e in ((d.get("game") or {}).get("streams") or {}).get("edges") or []
            if (n := e.get("node") or {}).get("broadcaster")
        ]

    async def streams(s, logins):
        out = []
        for i in range(0, len(logins), 20):
            for d in await s.gqlm([("GetStreamInfo", {"channel": l}) for l in logins[i : i + 20]]):
                u = d.get("user")
                if u and u.get("stream"):
                    g = (u.get("broadcastSettings") or {}).get("game") or {}
                    out.append(
                        {
                            "id": u["id"],
                            "login": u["login"],
                            "name": u.get("displayName") or u["login"],
                            "viewers": u["stream"].get("viewersCount") or 0,
                            "game_id": g.get("id"),
                            "game": g.get("name") or "",
                            "broadcast_id": u["stream"]["id"],
                            "title": (u.get("broadcastSettings") or {}).get("title") or "",
                        }
                    )
        return out

    async def watch(s, ch):
        if not ch.get("hls"):
            t = (
                await s.gql(
                    "PlaybackAccessToken",
                    {
                        "isLive": True,
                        "isVod": False,
                        "login": ch["login"],
                        "platform": "web",
                        "playerType": "site",
                        "vodID": "",
                    },
                )
            ).get("streamPlaybackAccessToken")
            if not t:
                return False
            async with s.http.get(
                f"https://usher.ttvnw.net/api/channel/hls/{ch['login']}.m3u8",
                params={"sig": t["signature"], "token": t["value"]},
            ) as r:
                if r.status >= 400:
                    return False
                x = (await r.text()).strip()
            if not x.startswith("#"):
                return False
            ch["hls"] = x.split("\n")[-1]
        async with s.http.get(ch["hls"], headers={"Connection": "close"}) as r:
            ok = r.status < 400
            x = await r.text() if ok else ""
        cs = [l for l in x.split("\n") if l.startswith("http")]
        if not cs:
            ch.pop("hls", None)
            return False
        for u in cs:
            async with s.http.head(u) as r:
                if r.status != 200:
                    ch.pop("hls", None)
                    return False
        return True

    async def spade(s, ch):
        if not s.spade_url:
            h = {"User-Agent": CLIENTS[WEB][1]}
            p = r'"spade_?url": ?"(https://[.\w\-/]+)"'
            async with s.http.get(f"https://www.twitch.tv/{ch['login']}", headers=h) as r:
                x = await r.text()
            m = re.search(p, x, re.I)
            if not m and (m2 := re.search(r'src="(https://[\w.]+/config/settings\.[0-9a-f]{32}\.js)"', x, re.I)):
                async with s.http.get(m2.group(1), headers=h) as r:
                    m = re.search(p, await r.text(), re.I)
            if not m:
                return False
            s.spade_url = m.group(1)
        e = [
            {
                "event": "minute-watched",
                "properties": {
                    "broadcast_id": str(ch["broadcast_id"]),
                    "channel_id": str(ch["id"]),
                    "channel": ch["login"],
                    "client_time": now().isoformat(),
                    "game": ch.get("game", ""),
                    "game_id": str(ch.get("game_id") or ""),
                    "hidden": False,
                    "is_live": True,
                    "live": True,
                    "logged_in": True,
                    "minutes_logged": 1,
                    "muted": False,
                    "user_id": int(s.uid),
                },
            }
        ]
        async with s.http.post(
            s.spade_url,
            data={"data": base64.b64encode(json.dumps(e, separators=(",", ":")).encode()).decode()},
            headers={"User-Agent": CLIENTS[WEB][1]},
        ) as r:
            return r.status == 204

    async def current(s, cid):
        return ((await s.gql("CurrentDrop", {"channelID": str(cid), "channelLogin": ""})).get("currentUser") or {}).get(
            "dropCurrentSession"
        )

    async def inventory(s):
        u = (await s.gql("Inventory", {"fetchRewardCampaigns": False})).get("currentUser") or {}
        inv = u.get("inventory") or {}
        return {
            d["id"]: (sd.get("currentMinutesWatched") or 0, sd.get("dropInstanceID"), bool(sd.get("isClaimed")))
            for c in inv.get("dropCampaignsInProgress") or []
            for d in c.get("timeBasedDrops") or []
            if (sd := d.get("self"))
        }

    async def claim(s, iid):
        r = (await s.gql("ClaimDrop", {"input": {"dropInstanceID": iid}})).get("claimDropRewards")
        if not r or r.get("status") not in ("ELIGIBLE_FOR_ALL", "DROP_INSTANCE_ALREADY_CLAIMED"):
            return ""
        if r["status"] == "ELIGIBLE_FOR_ALL" and r.get("isUserAccountConnected") is False:
            return "NOT_CONNECTED"
        return r["status"]

    async def points(s, login):
        c = (await s.gql("ChannelPointsContext", {"channelLogin": login})).get("community") or {}
        ch = c.get("channel") or {}
        cl = ((ch.get("self") or {}).get("communityPoints") or {}).get("availableClaim")
        if not cl:
            return False
        await s.gql(
            "ClaimCommunityPoints", {"input": {"claimID": cl["id"], "channelID": str(ch.get("id") or c.get("id"))}}
        )
        return True


def norm(c, p, claimed):
    g = c.get("game") or {}
    pd = {d["id"]: d for d in (p or {}).get("timeBasedDrops") or []}
    drops = []
    for d in c.get("timeBasedDrops") or []:
        sd = (pd.get(d["id"]) or {}).get("self") or d.get("self") or {}
        bs = [e["benefit"] for e in d.get("benefitEdges") or [] if e.get("benefit")]
        st = ts(d.get("startAt"))
        cl = bool(sd.get("isClaimed")) or (
            not sd.get("dropInstanceID")
            and bool(bs)
            and all(b["id"] in claimed and (not st or claimed[b["id"]] >= st) for b in bs)
        )
        drops.append(
            {
                "id": d["id"],
                "name": d.get("name") or (bs[0].get("name") if bs else ""),
                "req": (req := d.get("requiredMinutesWatched") or 0),
                "cur": (req if cl and req else sd.get("currentMinutesWatched") or 0),
                "claimed": cl,
                "claim_id": sd.get("dropInstanceID"),
                "start": d.get("startAt"),
                "end": d.get("endAt"),
                "image": bs[0].get("imageAssetURL", "") if bs else "",
                "rewards": [b.get("name", "") for b in bs],
            }
        )
    al = c.get("allow") or {}
    drops.sort(key=lambda x: (x["req"] == 0, x["req"], x["name"]))
    return {
        "id": c["id"],
        "name": c.get("name", ""),
        "status": c.get("status"),
        "start": c.get("startAt"),
        "end": c.get("endAt"),
        "linked": bool((c.get("self") or {}).get("isAccountConnected")),
        "link_url": c.get("accountLinkURL") or "",
        "game": {
            "id": g.get("id"),
            "name": g.get("displayName") or g.get("name") or "",
            "slug": g.get("slug") or slug(g.get("name")),
            "box": box(
                g.get("boxArtURL")
                or c.get("imageURL")
                or (f"https://static-cdn.jtvnw.net/ttv-boxart/{g['id']}-144x192.jpg" if g.get("id") else "")
            ),
        },
        "allow": [{"id": x["id"], "login": x.get("name") or x.get("login")} for x in al.get("channels") or []]
        if al.get("isEnabled", True)
        else [],
        "drops": drops,
    }
