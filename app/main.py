import asyncio,time,os,re
from collections import deque
from datetime import timedelta
from fastapi import FastAPI,WebSocket,WebSocketDisconnect,HTTPException,Body
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from .store import DB
from .twitch import Twitch,AuthError,ts,now
DATA=os.getenv("DATA_DIR","/app/data");ST=os.path.join(os.path.dirname(__file__),"static")
DEF={"linked_only":False,"claim_points":False,"discord_url":"","tg_token":"","tg_chat":"","notify_new":True,"notify_claim":True,"notify_auth":True,"browser_notify":False,"refresh_min":15}
class Core:
    def __init__(s):
        s.db=DB();s.tw=Twitch();s.logs=deque(maxlen=500);s.ws=set();s.camps=[];s.ch=None;s.cur=None;s.paused=False;s.pending=None;s.ptask=None
        s.wake=asyncio.Event();s.next_ref=0;s.next_link=0;s.last_ref=None;s.status="Khởi động";s.user=None;s.cfg=dict(DEF);s.reselect=True;s.next_val=0;s.cl=set();s.warned=set();s.refreshing=False;s.bad={}
    async def start(s):
        os.makedirs(DATA,exist_ok=True);await s.db.open(os.path.join(DATA,"dropqueue.db"));await s.tw.start()
        s.cfg.update(await s.db.get("settings",{}))
        if not await s.db.get("mig_linked"):s.cfg["linked_only"]=False;await s.db.set("settings",s.cfg);await s.db.set("mig_linked",True)
        s.paused=await s.db.get("paused",False)
        s.tw.device=await s.db.get("device") or s.tw.device;await s.db.set("device",s.tw.device)
        a=await s.db.get("auth")
        if a:s.tw.token,s.tw.cid,s.user=a["token"],a["cid"],a["user"];s.tw.uid=s.user["id"];s.camps=await s.db.get("camps",[])
        s.log("DropQueue đã khởi động");asyncio.create_task(s.loop())
    def log(s,m,l="info"):
        e={"t":now().isoformat(),"lvl":l,"msg":m};s.logs.append(e);s.emit({"type":"log","data":e})
    def emit(s,m):
        for w in list(s.ws):asyncio.create_task(s._send(w,m))
    async def _send(s,w,m):
        try:await w.send_json(m)
        except Exception:s.ws.discard(w)
    def state(s):
        c,d=s.cur or(None,None)
        return {"auth":{"logged":bool(s.tw.token),"user":s.user},"pending":s.pending,"paused":s.paused,"status":s.status,
        "channel":{k:s.ch.get(k) for k in("login","name","viewers","title")} if s.ch else None,
        "game":c["game"] if c else None,"campaign":{"id":c["id"],"name":c["name"],"end":c["end"]} if c else None,
        "drop":{k:d[k] for k in("id","name","cur","req","image","rewards")} if d else None,"last_refresh":s.last_ref,"refreshing":s.refreshing,"browser_notify":s.cfg["browser_notify"]}
    async def push(s):s.emit({"type":"state","data":s.state()})
    async def notify(s,kind,text):
        s.emit({"type":"event","kind":kind,"text":text})
        if kind!="test" and not s.cfg.get(f"notify_{kind}"):return {}
        r={}
        try:
            if s.cfg["discord_url"]:
                async with s.tw.http.post(s.cfg["discord_url"],json={"content":text,"username":"DropQueue"}) as x:r["discord"]=x.status<300
            if s.cfg["tg_token"] and s.cfg["tg_chat"]:
                async with s.tw.http.post(f"https://api.telegram.org/bot{s.cfg['tg_token']}/sendMessage",json={"chat_id":s.cfg["tg_chat"],"text":text}) as x:r["telegram"]=x.status<300
        except Exception as e:s.log(f"Gửi thông báo lỗi: {e}","warn")
        return r
    async def set_token(s,tok):
        v=await s.tw.validate(tok)
        if not v:raise HTTPException(400,"Token không hợp lệ")
        s.tw.token,s.tw.cid,s.tw.uid=tok,v["client_id"],v["user_id"];p=await s.tw.profile()
        s.user={"id":v["user_id"],"login":v["login"],"display":p.get("display_name") or v["login"],"avatar":p.get("profile_image_url","")}
        await s.db.set("auth",{"token":tok,"cid":s.tw.cid,"user":s.user})
        s.log(f"Đã đăng nhập Twitch: {s.user['display']}");s.next_ref=0;s.next_val=time.time()+3600;s.wake.set()
    async def auth_start(s):
        if s.ptask:s.ptask.cancel()
        j=await s.tw.device_start()
        s.pending={"code":j["user_code"],"uri":"https://www.twitch.tv/activate","full":j["verification_uri"],"expires":(now()+timedelta(seconds=j["expires_in"])).isoformat()}
        s.ptask=asyncio.create_task(s.auth_poll(j["device_code"],j["interval"],j["expires_in"]))
        s.log(f"Chờ nhập mã {j['user_code']} tại twitch.tv/activate");await s.push();return s.pending
    async def auth_poll(s,dc,iv,ex):
        end=time.time()+ex
        try:
            while time.time()<end:
                await asyncio.sleep(iv);r=await s.tw.device_poll(dc)
                if r:await s.set_token(r["access_token"]);return
            s.log("Mã đăng nhập đã hết hạn","warn")
        except asyncio.CancelledError:raise
        except Exception as e:s.log(f"Đăng nhập lỗi: {e}","error")
        finally:
            if s.ptask is asyncio.current_task():s.pending=None;s.ptask=None;await s.push()
    async def auth_cancel(s):
        if s.ptask:s.ptask.cancel()
        s.ptask=None;s.pending=None;await s.push()
    async def logout(s,reason=None):
        s.tw.token=None;s.ch=None;s.cur=None;s.camps=[];await s.db.run("delete from kv where k in ('auth','camps')")
        if reason:
            s.log(f"Phiên Twitch hết hạn: {reason}","error");await s.notify("auth","DropQueue: phiên Twitch đã hết hạn, hãy đăng nhập lại.")
        else:s.user=None;s.log("Đã đăng xuất Twitch")
        s.wake.set()
    def ok(s,c,d,t):
        e=min(ts(d["end"]),ts(c["end"]));n=d["req"]-d["cur"]
        return not d["claimed"] and d["req"]>0 and n>0 and ts(d["start"])<=t<e and(e-t).total_seconds()/60>=n+1
    def rem(s,c,t):
        if c["status"]!="ACTIVE" or not(ts(c["start"])<=t<ts(c["end"])) or(s.cfg["linked_only"] and not c["linked"]):return 0
        return max([d["req"]-d["cur"] for d in c["drops"] if s.ok(c,d,t)] or[0])
    @staticmethod
    def mt(e,gid,name):return bool(e["id"] and e["id"]==str(gid)) or e["name"].lower()==(name or "").lower()
    async def lists(s):
        return await s.db.all("select * from prio order by pos"),await s.db.all("select * from black")
    async def order(s):
        t=now();pr,bl=await s.lists();info={};names={}
        for c in s.camps:
            g=c["game"]
            if any(s.mt(e,g["id"],g["name"]) for e in bl):continue
            r=s.rem(c,t)
            if r:info.setdefault(g["id"],[]).append((c,r));names[g["id"]]=g["name"]
        sel=[]
        for e in pr:
            for gid in info:
                if gid not in sel and s.mt(e,gid,names[gid]):sel.append(gid)
        npri=len(sel)
        rest=[g for g in info if g not in sel];end=lambda g:min(c["end"] for c,_ in info[g])
        sel+=sorted([g for g in rest if any(c["linked"] for c,_ in info[g])],key=end)
        nlinked=len(sel)
        sel+=sorted([g for g in rest if not any(c["linked"] for c,_ in info[g])],key=end)
        return sel,info,npri,nlinked
    async def refresh(s):
        s.refreshing=True;s.status="Đang tải chiến dịch";await s.push()
        try:
            cs=await s.tw.campaigns()
            if not cs and s.camps:s.log("Twitch trả danh sách rỗng, giữ nguyên danh sách cũ","warn");return
            pr,_=await s.lists()
            for e in pr:
                for c in cs:
                    g=c["game"]
                    if not e["id"] and s.mt(e,g["id"],g["name"]):await s.db.run("update prio set id=? where k=?",(str(g["id"]),e["k"]));e["id"]=str(g["id"])
            seen=await s.db.get("seen")
            if seen is not None:
                for c in cs:
                    if c["id"] not in seen and any(s.mt(e,c["game"]["id"],c["game"]["name"]) for e in pr):
                        s.log(f"Chiến dịch mới: {c['game']['name']} — {c['name']}");await s.notify("new",f"🎁 Chiến dịch Drops mới (game ưu tiên): {c['game']['name']} — {c['name']}")
            await s.db.set("seen",list({*(seen or[]),*(c["id"] for c in cs)})[-2000:])
            for c in cs:
                for d in c["drops"]:
                    if not d["claimed"] and d["claim_id"] and d["req"]>0 and d["cur"]>=d["req"]:await s.claim(c,d)
            s.camps=cs;await s.db.set("camps",cs);s.last_ref=now().isoformat();s.log(f"Đã tải {len(cs)} chiến dịch Drops")
        finally:
            s.refreshing=False
    async def claim(s,c,d):
        if d["id"] in s.cl:d["claimed"]=True;return
        try:st=await s.tw.claim(d["claim_id"])
        except Exception as e:st="";s.log(f"Claim lỗi {d['name']}: {e}","warn")
        if not st:return
        if st=="NOT_CONNECTED":
            if d["id"] not in s.warned:s.warned.add(d["id"]);s.log(f"Chưa nhận được {d['name']} ({c['game']['name']}): chưa liên kết tài khoản game","warn")
            return
        if d["id"] in s.warned:s.warned.discard(d["id"])
        if st=="DROP_INSTANCE_ALREADY_CLAIMED" and await s.db.all("select 1 from history where drop_id=?",(d["id"],)):
            s.cl.add(d["id"]);d["claimed"]=True;return
        s.cl.add(d["id"]);d["claimed"]=True;r=", ".join(d["rewards"]) or d["name"]
        await s.db.run("insert or ignore into history values(?,?,?,?,?,?)",(d["id"],r,c["game"]["name"],c["name"],d["image"],now().isoformat()))
        s.log(f"Đã nhận: {r} ({c['game']['name']})");await s.notify("claim",f"✅ Đã nhận drop: {r} — {c['game']['name']}")
    async def links(s):
        ids=[c["id"] for c in s.camps if not c["linked"] and c["status"]=="ACTIVE"]
        if not ids:return
        det={}
        for i in range(0,len(ids),20):
            for d in await s.tw.gqlm([("CampaignDetails",{"channelLogin":str(s.tw.uid),"dropID":x}) for x in ids[i:i+20]]):
                c=(d.get("user") or {}).get("dropCampaign")
                if c:det[c["id"]]=bool((c.get("self") or {}).get("isAccountConnected"))
        up=[c for c in s.camps if not c["linked"] and det.get(c["id"])]
        if not up:return
        for c in up:
            c["linked"]=True;s.log("Game mới liên kết: "+c["game"]["name"]+" — "+c["name"]+", chuyển lên nhóm đã liên kết")
            for d in c["drops"]:
                if not d["claimed"] and d["claim_id"] and d["req"]>0 and d["cur"]>=d["req"]:await s.claim(c,d)
        await s.db.set("camps",s.camps);s.reselect=True
    def best(s,gid,info):
        tt=now();ds=[(c,d) for c,_ in info.get(gid,[]) for d in c["drops"] if s.ok(c,d,tt)]
        return max(ds,key=lambda x:x[1]["cur"]/max(x[1]["req"],1)) if ds else None
    async def pick(s,sel,info):
        for gid in sel:
            cs=[c for c,_ in info[gid]];acl={x["login"] for c in cs for x in c["allow"]};ch=[]
            free=any(not c["allow"] for c in cs);al={a.lower() for a in acl}
            if free or acl:
                dr=[x for x in await s.tw.directory(cs[0]["game"]["slug"],100) if x["game_id"]==gid]
                ch=dr if free else [x for x in dr if x["login"].lower() in al]
            if acl and not ch:
                a=sorted(acl)
                for i in range(0,len(a),100):
                    ch=[x for x in await s.tw.streams(a[i:i+100]) if x["game_id"]==gid and x["login"].lower() in al]
                    if ch:break
            if ch:t=time.time();ch=[x for x in ch if s.bad.get(x["login"].lower(),0)<=t] or ch;return gid,max(ch,key=lambda x:x["viewers"])
        return None,None
    def switch(s,gid,ch,info):
        if not s.ch or s.ch["login"]!=ch["login"]:
            s.ch=ch;s.log(f"Chuyển sang kênh {ch['name']} — {ch['game']} ({ch['viewers']} người xem)")
        s.cur=s.best(gid,info)
    async def tick(s):
        if not s.tw.token:s.status="Chưa đăng nhập Twitch";s.ch=s.cur=None;return 30
        t=time.time()
        if t>=s.next_val:
            s.next_val=t+3600
            if not await s.tw.validate(s.tw.token):raise AuthError("token bị thu hồi")
        if t>=s.next_ref:await s.refresh();s.next_ref=t+s.cfg["refresh_min"]*60;s.reselect=True
        if t>=s.next_link:s.next_link=t+90;await s.links()
        if s.paused:s.status="Đã tạm dừng";s.ch=s.cur=None;return 30
        sel,info,npri,nlinked=await s.order()
        if not sel:s.ch=s.cur=None;s.status="Không có chiến dịch nào cần cày";return 60
        if s.ch and s.ch["game_id"] not in sel:s.ch=None
        if s.reselect or not s.ch:
            s.reselect=False;s.up=t;gid,ch=await s.pick(sel,info)
            if not ch:s.ch=s.cur=None;s.status="Chưa có kênh live bật Drops cho các chiến dịch đang mở";return 120
            s.switch(gid,ch,info)
        elif sel.index(s.ch["game_id"])>0 and t-getattr(s,"up",0)>=90:
            s.up=t;gid,ch=await s.pick(sel[:sel.index(s.ch["game_id"])],info)
            if ch:s.log(f"Game ưu tiên cao hơn đang có chiến dịch: {ch['game']}");s.switch(gid,ch,info)
        ch=s.ch
        if not ch:return 1
        if not await s.tw.watch(ch):s.log(f"Kênh {ch['name']} không xem được, đổi kênh","warn");s.ch=None if s.ch is ch else s.ch;return 5
        s.status="Đang cày"
        if t-ch.get("chk",0)>=60:
            ch["chk"]=t;st=await s.tw.streams([ch["login"]])
            if not st or st[0]["game_id"]!=ch["game_id"]:s.log(f"Kênh {ch['name']} đã offline hoặc đổi game","warn");s.ch=None if s.ch is ch else s.ch;return 2
            ch.update({k:st[0][k] for k in("viewers","broadcast_id","title")})
            try:await s.tw.spade(ch)
            except Exception:pass
            try:inv=await s.tw.inventory()
            except Exception:inv={}
            if inv:
                for c in s.camps:
                    for d in c["drops"]:
                        if d["id"] in inv:
                            cm,cid,cl=inv[d["id"]];d["claim_id"]=cid or d["claim_id"]
                            if cl:d["claimed"]=True;d["cur"]=d["req"] if d["req"] else max(d["cur"],cm)
                            else:d["cur"]=max(d["cur"],cm)
                            if not d["claimed"] and d["claim_id"] and d["req"]>0 and d["cur"]>=d["req"]:await s.claim(c,d)
            try:cd=await s.tw.current(ch["id"])
            except Exception:cd=None
            if cd:
                for c in s.camps:
                    if c["game"]["id"]==ch["game_id"]:
                        for d in c["drops"]:
                            if d["id"]==cd.get("dropID") and not d["claimed"]:d["cur"]=max(d["cur"],cd.get("currentMinutesWatched") or 0)
            s.cur=s.best(ch["game_id"],info)
            if not s.cur:s.reselect=True
            elif s.cur[1]["cur"]>=s.cur[1]["req"]:s.next_ref=min(s.next_ref,t+20)
            pv=sum(d["cur"] for c,_ in info.get(ch["game_id"],[]) for d in c["drops"])
            if ch.get("pv")!=pv:ch["pv"]=pv;ch["pt"]=t
            elif s.cur and t-ch.get("pt",t)>=720:s.log(f"Kênh {ch['name']} không tăng phút Drops sau 12 phút, đổi kênh","warn");s.bad[ch["login"].lower()]=t+1800;s.ch=None if s.ch is ch else s.ch;return 5
            if s.cfg["claim_points"] and t-ch.get("pts",0)>=300:
                ch["pts"]=t
                try:
                    if await s.tw.points(ch["login"]):s.log(f"Đã nhận rương điểm kênh {ch['name']}")
                except Exception as e:s.log(f"Nhận điểm kênh lỗi: {e}","warn")
        return 20
    async def loop(s):
        while True:
            try:w=await s.tick()
            except AuthError as e:await s.logout(str(e));w=5
            except Exception as e:s.log(f"Lỗi: {type(e).__name__}: {e}","error");s.status="Lỗi, thử lại sau 60 giây";w=60
            await s.push();s.wake.clear()
            try:await asyncio.wait_for(s.wake.wait(),w)
            except asyncio.TimeoutError:pass
core=Core();app=FastAPI(title="DropQueue")
@app.on_event("startup")
async def _s():await core.start()
@app.get("/")
async def index():return FileResponse(os.path.join(ST,"index.html"))
@app.get("/api/status")
async def status():return core.state()
@app.post("/api/auth/start")
async def auth_start():return await core.auth_start()
@app.post("/api/auth/cancel")
async def auth_cancel():await core.auth_cancel();return {"ok":True}
@app.post("/api/auth/logout")
async def logout():await core.logout();return {"ok":True}
@app.post("/api/auth/token")
async def auth_token(b:dict=Body(...)):m=re.search(r"access_token=(\w+)",b.get("token",""));await core.set_token(m.group(1) if m else b.get("token","").strip().removeprefix("OAuth ").strip());return {"ok":True}
def keyof(i,n):return str(i) if i else "n:"+n.strip().lower()
async def resolve(b):
    n=(b.get("name") or "").strip();i=str(b.get("id") or "")
    if not n and not i:raise HTTPException(400,"Thiếu tên game")
    for c in core.camps:
        g=c["game"]
        if(i and g["id"]==i) or(n and g["name"].lower()==n.lower()) or(n and n==g["id"]):return g["id"],g["name"]
    return i,n or i
@app.get("/api/campaigns")
async def campaigns():
    pr,bl=await core.lists();out=[]
    for c in core.camps:
        g=c["game"];out.append({**{k:v for k,v in c.items() if k!="allow"},"acl":len(c["allow"]),"no_time":c["status"]=="ACTIVE" and any(not d["claimed"] and d["req"]>d["cur"] for d in c["drops"]) and not any(core.ok(c,d,now()) for d in c["drops"]),"priority":any(core.mt(e,g["id"],g["name"]) for e in pr),"blocked":any(core.mt(e,g["id"],g["name"]) for e in bl)})
    return out
@app.get("/api/queue")
async def queue():
    pr,bl=await core.lists();sel,info,npri,nlinked=await core.order();cur=core.ch["game_id"] if core.ch else None;box={};mine={}
    for c in core.camps:box.setdefault(c["game"]["id"],c["game"]["box"]);mine.setdefault(c["game"]["id"],[]).append(c)
    def row(gid,name,e=None):
        cs=mine.get(gid,[]);return {"k":e["k"] if e else None,"id":gid,"name":name,"box":box.get(gid) or(f"https://static-cdn.jtvnw.net/ttv-boxart/{gid}-144x192.jpg" if gid else ""),"campaigns":len(cs),"linked":any(c["linked"] for c in cs),"remaining":max([r for _,r in info.get(gid,[])] or[0]),"end":min(c["end"] for c,_ in info[gid]) if gid in info else None,"rank":sel.index(gid)+1 if gid in sel else None,"mining":gid==cur,"tier":None if gid not in sel else "priority" if sel.index(gid)<npri else "linked" if sel.index(gid)<nlinked else "other"}
    p=[]
    for e in pr:
        gid=next((g for g in box if core.mt(e,g,next(c["game"]["name"] for c in mine[g]))),e["id"] or "")
        p.append(row(gid,next((c["game"]["name"] for c in mine.get(gid,[])),e["name"]),e))
    nm={c["game"]["id"]:c["game"]["name"] for c in core.camps}
    return {"priority":p,"auto":[row(g,nm[g]) for g in sel[npri:]],"linked":[row(g,nm[g]) for g in sel[npri:nlinked]],"other":[row(g,nm[g]) for g in sel[nlinked:]],"order":["priority","linked","other"],"blacklist":bl}
@app.put("/api/queue")
async def put_queue(b:dict=Body(...)):
    for i,k in enumerate(b.get("keys",[])):await core.db.run("update prio set pos=? where k=?",(i+1,k))
    core.reselect=True;core.wake.set();return {"ok":True}
@app.post("/api/priority")
async def add_prio(b:dict=Body(...)):
    i,n=await resolve(b);k=keyof(i,n);pr,bl=await core.lists()
    if any(core.mt(e,i,n) for e in pr):raise HTTPException(409,"Game đã có trong danh sách ưu tiên")
    for e in bl:
        if core.mt(e,i,n):await core.db.run("delete from black where k=?",(e["k"],))
    await core.db.run("insert into prio values(?,?,?,?)",(k,i,n,max([e["pos"] for e in pr] or[0])+1));core.log(f"Thêm vào ưu tiên: {n}");core.reselect=True;core.wake.set();return {"k":k,"id":i,"name":n}
@app.delete("/api/priority/{k}")
async def del_prio(k:str):
    await core.db.run("delete from prio where k=?",(k,));core.reselect=True;core.wake.set();return {"ok":True}
@app.get("/api/blacklist")
async def get_black():return(await core.lists())[1]
@app.post("/api/blacklist")
async def add_black(b:dict=Body(...)):
    i,n=await resolve(b);k=keyof(i,n);pr,bl=await core.lists()
    for e in pr:
        if core.mt(e,i,n):await core.db.run("delete from prio where k=?",(e["k"],))
    if not any(core.mt(e,i,n) for e in bl):await core.db.run("insert into black values(?,?,?)",(k,i,n))
    core.log(f"Đã chặn game: {n}")
    if core.ch and(core.ch["game_id"]==i or core.ch["game"].lower()==n.lower()):core.ch=core.cur=None
    core.reselect=True;core.wake.set();await core.push();return {"k":k,"id":i,"name":n}
@app.delete("/api/blacklist/{k}")
async def del_black(k:str):
    await core.db.run("delete from black where k=?",(k,));core.log("Đã gỡ chặn game");core.reselect=True;core.wake.set();return {"ok":True}
@app.get("/api/settings")
async def settings():return core.cfg
@app.put("/api/settings")
async def put_settings(b:dict=Body(...)):
    for k,v in b.items():
        if k in DEF:core.cfg[k]=type(DEF[k])(v)
    core.cfg["refresh_min"]=max(5,core.cfg["refresh_min"]);await core.db.set("settings",core.cfg);core.reselect=True;core.wake.set();await core.push();return core.cfg
@app.post("/api/settings/test-webhook")
async def test_hook():return await core.notify("test","🔔 DropQueue: thử thông báo thành công")
@app.get("/api/history")
async def history():return await core.db.all("select * from history order by claimed_at desc")
@app.get("/api/logs")
async def logs():return list(core.logs)
@app.post("/api/mining/{act}")
async def mining(act:str):
    if act not in("pause","resume"):raise HTTPException(404)
    core.paused=act=="pause";await core.db.set("paused",core.paused);core.log("Đã tạm dừng cày" if core.paused else "Tiếp tục cày");core.reselect=True;core.wake.set();return {"paused":core.paused}
@app.post("/api/refresh")
async def refresh():core.next_ref=0;core.wake.set();return {"ok":True}
@app.websocket("/ws")
async def ws(w:WebSocket):
    await w.accept();core.ws.add(w)
    try:
        await w.send_json({"type":"state","data":core.state()});await w.send_json({"type":"logs","data":list(core.logs)})
        while True:await w.receive_text()
    except WebSocketDisconnect:pass
    finally:core.ws.discard(w)
app.mount("/static",StaticFiles(directory=ST),name="static")
