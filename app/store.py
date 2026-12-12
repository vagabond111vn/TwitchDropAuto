import aiosqlite,json
class DB:
    async def open(s,p):
        s.c=await aiosqlite.connect(p);s.c.row_factory=aiosqlite.Row
        await s.c.executescript("create table if not exists kv(k text primary key,v text);create table if not exists games(id text primary key,name text,slug text,box text,enabled int default 0,prio int default 0);create table if not exists prio(k text primary key,id text,name text,pos int);create table if not exists black(k text primary key,id text,name text);create table if not exists history(drop_id text primary key,name text,game text,campaign text,image text,claimed_at text);")
        await s.c.commit()
    async def get(s,k,d=None):
        r=await(await s.c.execute("select v from kv where k=?",(k,))).fetchone()
        return json.loads(r[0]) if r else d
    async def set(s,k,v):
        await s.run("insert into kv values(?,?) on conflict(k) do update set v=excluded.v",(k,json.dumps(v)))
    async def all(s,q,a=()):
        return [dict(r) for r in await(await s.c.execute(q,a)).fetchall()]
    async def run(s,q,a=()):
        await s.c.execute(q,a);await s.c.commit()
