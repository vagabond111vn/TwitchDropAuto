const $ = (s) => document.querySelector(s);
const E = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const icon = (n) => `<svg aria-hidden="true"><use href="#i-${n}"/></svg>`;

const ANDROID_LOGIN =
  "https://www.twitch.tv/login?client_id=kd1unb4b3q4t58fwlpcbzcbnm76a8fp&redirect_params=client_id%3Dkd1unb4b3q4t58fwlpcbzcbnm76a8fp%26redirect_uri%3Dhttps%253A%252F%252Fwww.twitch.tv%252F%26response_type%3Dtoken";

let S = {}; // live state pushed by the server
let C = []; // campaigns
let Q = { priority: [], linked: [], other: [], blacklist: [] };
let G = []; // one entry per game, built from C and Q
let H = [];
let logs = [];
let CFG = {};
let filter = "farm";
let loaded = false;
let dragging = null;
let shown = null; // key of the game in the popup
const picked = new Set();

// ---------- formatting
const clock = new Intl.DateTimeFormat("vi-VN", { hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("vi-VN", { weekday: "long", day: "2-digit", month: "2-digit", year: "numeric" });
const at = (f, v) => f.format(new Date(v));
const dateTime = { format: (d) => `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")} ${clock.format(d)}` };
const mins = (m) => (m < 60 ? `${m} phút` : `${Math.floor(m / 60)} giờ${m % 60 ? ` ${m % 60} phút` : ""}`);
const left = (v) => {
  const m = Math.round((new Date(v) - Date.now()) / 6e4);
  if (m < 0) return "đã hết hạn";
  if (m < 60) return `hết hạn sau ${m} phút`;
  return m < 2880 ? `hết hạn sau ${Math.floor(m / 60)} giờ` : `hết hạn sau ${Math.floor(m / 1440)} ngày`;
};
const reward = (d) => d.rewards?.join(", ") || d.name;
const art = (src) => `<img class="art" src="${E(src)}" alt="" loading="lazy">`;
const bar = (cur, req) => `<div class="bar"><i style="transform:scaleX(${Math.min(1, cur / Math.max(req, 1))})"></i></div>`;
const webLink = (u) => (/^https?:\/\//.test(u || "") ? u : "");

// ---------- helpers
// Replaces content only when it changed and keeps keyboard focus on the same control.
function put(el, html) {
  if (el._html === html) return;
  const key = el.contains(document.activeElement) && document.activeElement.dataset.f;
  el._html = html;
  el.innerHTML = html;
  if (key) el.querySelector(`[data-f="${CSS.escape(key)}"]`)?.focus();
}

async function api(url, method = "GET", body) {
  const r = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `Máy chủ trả lỗi ${r.status}`);
  return j;
}

let undo = null;
function toast(text, onUndo) {
  const t = $("#toast");
  undo = onUndo || null;
  t.innerHTML = `<span>${E(text)}</span>${undo ? `<button type="button" class="btn" data-a="undo">Hoàn tác</button>` : ""}`;
  t.hidden = false;
  clearTimeout(t._timer);
  t._timer = setTimeout(() => (t.hidden = true), undo ? 9000 : 4000);
}

// ---------- game model
const keyOf = (id, name) => (id ? String(id) : "n:" + name.toLowerCase());

function buildGames() {
  const map = new Map();
  const get = (id, name, box) => {
    const k = keyOf(id, name);
    if (!map.has(k)) map.set(k, { key: k, id: id || "", name, box: box || "", camps: [], prio: null, black: null });
    return map.get(k);
  };
  for (const c of C) get(c.game.id, c.game.name, c.game.box).camps.push(c);
  Q.priority.forEach((e, i) => Object.assign(get(e.id, e.name, e.box), { prio: e.k, pos: i, rank: e.rank, need: e.remaining }));
  for (const e of [...Q.linked, ...Q.other]) Object.assign(get(e.id, e.name, e.box), { rank: e.rank, need: e.remaining });
  for (const b of Q.blacklist) {
    const g = [...map.values()].find((g) => (b.id && g.id === b.id) || g.name.toLowerCase() === b.name.toLowerCase());
    (g || get(b.id, b.name)).black = b.k;
  }
  G = [...map.values()];
  for (const g of G) {
    const drops = g.camps.flatMap((c) => c.drops.map((d) => ({ ...d, camp: c })));
    g.linked = g.camps.some((c) => c.linked);
    g.waiting = drops.filter((d) => !d.claimed && d.req && d.cur >= d.req && !d.camp.linked && new Date(d.camp.end) > Date.now());
    g.done = drops.length > 0 && drops.every((d) => d.claimed);
    g.end = g.camps.map((c) => c.end).sort()[0];
    g.link = webLink(g.camps.find((c) => !c.linked && webLink(c.link_url))?.link_url);
    g.mining = !!g.id && S.game?.id === g.id && !!S.channel;
  }
  const order = (g) => (g.mining ? -1 : (g.rank ?? 1e6));
  G.sort((a, b) => order(a) - order(b) || a.name.localeCompare(b.name, "vi"));
}

function stateOf(g) {
  if (g.black) return ["off", "Đã chặn"];
  if (g.mining) return ["run", S.paused ? "Tạm dừng" : "Đang cày"];
  if (g.rank) return ["", `Lượt thứ ${g.rank}`];
  if (!g.camps.length) return ["off", "Chưa có chiến dịch"];
  if (g.waiting.length) return ["act", "Chờ bạn liên kết"];
  if (g.done) return ["ok", "Đã nhận hết"];
  if (g.camps.every((c) => c.status === "UPCOMING")) return ["off", `Mở lúc ${at(dateTime, g.camps[0].start)}`];
  if (!g.linked && CFG.linked_only) return ["off", "Bỏ qua vì chưa liên kết"];
  if (g.camps.some((c) => c.no_time)) return ["off", "Không đủ thời gian"];
  return ["off", g.camps.some((c) => c.drops.some((d) => d.req)) ? "Đã xem đủ phút" : "Không tính theo phút"];
}

// Says at a glance whether rewards of this game or campaign can reach the user.
const linkTag = (linked) =>
  linked === undefined ? "" : `<span class="tag ${linked ? "ok" : "act"}">${icon(linked ? "link" : "unlink")}${linked ? "Đã liên kết" : "Chưa liên kết"}</span>`;
const gameTag = (g) => linkTag(g.camps.length ? g.linked : undefined);
const nameButton = (g, extra) =>
  `<button type="button" class="name" data-a="open" data-key="${E(g.key)}" data-f="o${E(g.key)}" aria-haspopup="dialog" ${g.camps.length ? "" : "disabled"}>
    ${art(g.box)}<span><b>${E(g.name)}</b><span class="mute">${extra}</span></span></button>`;

// ---------- page: now
function renderLogin() {
  const el = $("#login");
  el.hidden = !!S.auth?.logged || !S.auth;
  if (el.hidden) return put(el, "");
  const p = S.pending;
  const url = webLink(p?.full || p?.uri);
  put(
    el,
    p
      ? `<h1>Nhập mã này trên Twitch</h1>
         <p class="code">${E(p.code)}</p>
         <p><a class="btn main" href="${E(url)}" target="_blank" rel="noopener">Mở trang nhập mã</a>
         <button type="button" class="btn" data-a="cancelCode">Hủy</button></p>
         <p class="mute">Mã hết hạn lúc ${at(clock, p.expires)}. Trang này tự cập nhật khi bạn nhập xong.</p>`
      : `<h1>${S.auth.user ? "Phiên Twitch đã hết hạn" : "Đăng nhập Twitch để bắt đầu"}</h1>
         <ol class="steps">
           <li><p>Đăng nhập trên trang của Twitch.</p>
             <a class="btn main" href="${ANDROID_LOGIN}" target="_blank" rel="noopener">Mở trang đăng nhập Twitch</a></li>
           <li><p>Twitch sẽ chuyển bạn tới địa chỉ bắt đầu bằng <code>twitch.tv/#access_token=</code>. Sao chép cả địa chỉ đó.</p></li>
           <li><label for="tok">Dán địa chỉ vào đây</label>
             <div class="row"><input id="tok" type="password" autocomplete="off" data-f="tok">
             <button type="button" class="btn main" data-a="token">Đăng nhập</button></div></li>
         </ol>
         <p class="mute">Không mở được trang trên?
         <button type="button" class="link" data-a="code">Đăng nhập bằng mã thiết bị</button>. Cách này có thể không xem được danh sách Drops.</p>`,
  );
}

function renderLive() {
  const { drop: d, game: g, channel: c, campaign: k } = S;
  const el = $("#live");
  document.title = d && c && !S.paused ? `${d.cur}/${d.req} phút · ${g.name}` : "DropQueue";
  if (!S.auth?.logged) return put(el, "");
  const pause = `<button type="button" class="btn ${S.paused ? "main" : ""}" data-a="pause" data-f="pause">${S.paused ? "Tiếp tục cày" : "Tạm dừng"}</button>`;
  if (!c || !g)
    return put(
      el,
      `<div class="live idle"><h1>${E(S.status)}</h1>
       <p class="mute">${S.last_refresh ? `Danh sách chiến dịch tải lúc ${at(clock, S.last_refresh)}.` : ""}</p>
       <div class="row">${pause}<button type="button" class="btn" data-a="refresh" data-f="refresh">Tải lại chiến dịch</button></div></div>`,
    );
  const rest = d ? Math.max(0, d.req - d.cur) : 0;
  put(
    el,
    `<div class="live">${art(g.box)}<div class="info">
      <h1>${E(g.name)}</h1>
      <p>${E(d ? reward(d) : k?.name)}</p>
      ${
        d
          ? `${bar(d.cur, d.req)}<p class="nums"><b>${d.cur} / ${d.req} phút</b>
             <span>${rest ? `còn ${mins(rest)}, xong khoảng ${at(clock, Date.now() + rest * 6e4)}` : "đang nhận thưởng"}</span>
             <span>chiến dịch ${left(k.end)}</span></p>`
          : `<p class="mute">${E(S.status)}</p>`
      }
      <p class="mute">Đang xem <a href="https://twitch.tv/${E(c.login)}" target="_blank" rel="noopener">${E(c.name)}</a>, ${c.viewers?.toLocaleString("vi-VN")} người xem</p>
      <div class="row">${pause}
        <button type="button" class="btn" data-a="open" data-key="${E(g.id)}" data-f="openNow">Xem đồ có thể nhận</button>
        <button type="button" class="btn" data-a="skip" data-f="skip">Đổi kênh khác</button>
        <button type="button" class="btn" data-a="block" data-key="${E(g.id)}" data-f="blockNow">Chặn game này</button></div>
    </div></div>`,
  );
}

function renderNow() {
  renderLogin();
  renderLive();
  const next = G.filter((g) => g.rank && !g.mining && !g.black).slice(0, 6);
  put(
    $("#next"),
    next.length
      ? `<ol class="mini">${next.map((g) => `<li>${nameButton(g, `Cần xem ${mins(g.need)}, ${left(g.end)}${g.prio ? ", ưu tiên" : ""}`)}${gameTag(g)}</li>`).join("")}</ol>
         <p><a href="#games">Sắp xếp và quản lý game</a></p>`
      : `<p class="mute">${loaded ? "Không còn game nào khác cần cày." : "Đang tải…"}</p>`,
  );
  const todo = G.filter((g) => g.waiting.length && !g.black).sort((a, b) => a.end.localeCompare(b.end));
  put(
    $("#todo"),
    todo.length
      ? `<div class="todo"><h2>Cần bạn liên kết tài khoản</h2>
         <p>Đã xem đủ phút nhưng Twitch chưa trao thưởng vì game chưa được liên kết.</p>
         <ul class="mini">${todo
           .map(
             (g) => `<li>${nameButton(g, `${g.waiting.length} món chờ nhận, ${left(g.waiting[0].camp.end)}`)}
             ${g.link ? `<a class="btn" href="${E(g.link)}" target="_blank" rel="noopener">Liên kết ${icon("out")}</a>` : ""}</li>`,
           )
           .join("")}</ul></div>`
      : "",
  );
  put(
    $("#recent"),
    H.length
      ? `<ul class="mini">${H.slice(0, 5).map(histRow).join("")}</ul><p><a href="#history">Xem tất cả ${H.length} phần thưởng</a></p>`
      : `<p class="mute">Phần thưởng nhận được sẽ hiện ở đây.</p>`,
  );
}

// ---------- page: games
const FILTERS = {
  farm: ["Sẽ cày", (g) => (g.rank || g.mining) && !g.black, "Cày từ trên xuống: game ưu tiên, rồi game đã liên kết, rồi game chưa liên kết. Trong hai nhóm sau, chiến dịch hết hạn sớm chạy trước."],
  prio: ["Ưu tiên", (g) => g.prio, "Kéo hoặc dùng nút mũi tên để đổi thứ tự. Game chưa có chiến dịch sẽ tự chạy khi có."],
  wait: ["Chờ nhận", (g) => g.waiting.length && !g.black, "Đã xem đủ phút. Bấm vào game để xem đồ và liên kết tài khoản, app sẽ tự nhận thưởng."],
  linked: ["Đã liên kết", (g) => g.camps.length && g.linked && !g.black, "Xem đủ phút là app tự nhận thưởng."],
  unlinked: ["Chưa liên kết", (g) => g.camps.length && !g.linked && !g.black, "Vẫn tích được phút, nhưng chỉ nhận được thưởng sau khi bạn liên kết tài khoản game."],
  black: ["Đã chặn", (g) => g.black, "App không bao giờ cày các game này."],
  all: ["Tất cả", () => true, "Mọi game đang có chiến dịch, cùng game bạn đã ưu tiên hoặc chặn."],
};

function dropRow(d, c) {
  const state = d.claimed ? ["ok", "Đã nhận"] : !d.req ? ["off", "Không tính theo phút"] : d.cur >= d.req ? ["act", c.linked ? "Đủ phút, đang nhận" : "Đủ phút, chờ liên kết"] : ["", `${d.cur} / ${d.req} phút`];
  return `<li><img src="${E(d.image)}" alt="" loading="lazy"><span>${E(reward(d))}</span><span class="st ${state[0]}">${state[1]}</span></li>`;
}

function gameRow(g) {
  const [cls, text] = stateOf(g);
  const k = E(g.key);
  const sort = filter === "prio";
  const btn = (a, label) => `<button type="button" class="btn" data-a="${a}" data-key="${k}" data-f="${a + k}">${label}</button>`;
  const arrow = (dir, label, off) =>
    `<button type="button" class="btn ico" data-a="move" data-dir="${dir}" data-key="${k}" data-f="${dir + k}" aria-label="${label} ${E(g.name)}" ${off ? "disabled" : ""}>${icon(dir < 0 ? "up" : "down")}</button>`;
  const facts = [
    g.camps.length > 1 && `${g.camps.length} chiến dịch`,
    g.waiting.length && `${g.waiting.length} món chờ nhận`,
    g.need && `cần xem ${mins(g.need)}`,
    g.end && left(g.end),
  ].filter(Boolean);
  return `<li class="game ${g.mining ? "on" : ""}" data-key="${k}" ${sort ? 'draggable="true"' : ""}>
    ${sort ? `<span class="grip">${icon("grip")}</span>` : ""}
    <input type="checkbox" data-a="pick" data-key="${k}" data-f="p${k}" aria-label="Chọn ${E(g.name)}" ${picked.has(g.key) ? "checked" : ""}>
    ${nameButton(g, facts.join(", "))}
    <span class="tagcell">${gameTag(g)}</span>
    <span class="st ${cls}">${text}</span>
    <span class="acts">${sort ? arrow(-1, "Đưa lên", !g.pos) + arrow(1, "Đưa xuống", g.pos === Q.priority.length - 1) : ""}
      ${g.black ? btn("unblock", "Gỡ chặn") : (g.prio ? btn("unprio", "Bỏ ưu tiên") : btn("prio", "Ưu tiên")) + btn("block", "Chặn")}</span></li>`;
}

// ---------- popup: rewards of one game
function renderPop() {
  const pop = $("#pop");
  const g = byKey(shown);
  if (!g?.camps.length) return pop.close();
  put(
    pop,
    `<header>${art(g.box)}<h2 id="popTitle">${E(g.name)}</h2>
      <button type="button" class="btn ico" data-a="closePop" data-f="x" aria-label="Đóng">${icon("x")}</button></header>
     ${g.camps
       .map((c) => {
         const url = !c.linked && webLink(c.link_url);
         const todo = c.drops.filter((d) => !d.claimed).length;
         return `<section><h3>${E(c.name)}</h3>
           <p class="mute">${c.status === "UPCOMING" ? `mở lúc ${at(dateTime, c.start)}` : left(c.end)} (${at(dateTime, c.end)})${c.acl ? `, chỉ tính trên ${c.acl} kênh chỉ định` : ""}</p>
           <div class="row">${linkTag(c.linked)}${url ? `<a class="btn main" href="${E(url)}" target="_blank" rel="noopener" data-f="l${E(c.id)}">Liên kết tài khoản ${icon("out")}</a>` : ""}</div>
           <p>${todo ? `Còn ${todo} / ${c.drops.length} món có thể nhận` : "Đã nhận hết"}</p>
           <ul class="drops">${[...c.drops].sort((a, b) => a.claimed - b.claimed || !a.req - !b.req || a.req - b.req).map((d) => dropRow(d, c)).join("")}</ul></section>`;
       })
       .join("")}`,
  );
}

function renderGames() {
  const q = $("#q").value.trim().toLowerCase();
  put(
    $("#tabs"),
    Object.entries(FILTERS)
      .map(([id, f]) => `<button type="button" data-a="filter" data-id="${id}" data-f="t${id}" aria-pressed="${!q && id === filter}">${f[0]} <span>${G.filter(f[1]).length}</span></button>`)
      .join(""),
  );
  // A search looks through every game, whatever the filter.
  let list = G.filter(q ? (g) => (g.name + " " + g.camps.map((c) => c.name).join(" ")).toLowerCase().includes(q) : FILTERS[filter][1]);
  if (filter === "prio" && !q) list = list.sort((a, b) => a.pos - b.pos);
  $("#hint").textContent = q ? `${list.length} game khớp với từ khóa` : FILTERS[filter][2];
  const exact = G.some((g) => g.name.toLowerCase() === q);
  const typed = $("#q").value.trim();
  put(
    $("#add"),
    q && !exact
      ? `<div class="add"><span>Thêm game tên “${E(typed)}”</span>
         <button type="button" class="btn main" data-a="addPrio">Ưu tiên</button><button type="button" class="btn" data-a="addBlock">Chặn</button></div>`
      : "",
  );
  const empty = { prio: "Chưa có game ưu tiên. Bấm Ưu tiên ở một game, hoặc gõ tên game vào ô tìm kiếm.", wait: "Không có phần thưởng nào chờ liên kết.", black: "Chưa chặn game nào." }[filter];
  put($("#gameList"), list.length ? list.map(gameRow).join("") : q ? "" : `<li class="mute">${loaded ? empty || "Không có game nào." : "Đang tải…"}</li>`);
  const n = picked.size;
  $("#bulk").hidden = !n;
  put(
    $("#bulk"),
    n
      ? `<b>Đã chọn ${n} game</b><button type="button" class="btn" data-a="prio" data-f="bp">Ưu tiên</button><button type="button" class="btn" data-a="block" data-f="bb">Chặn</button>
         <button type="button" class="btn" data-a="clear" data-f="bc">Bỏ ưu tiên và chặn</button><button type="button" class="link" data-a="unpick">Bỏ chọn</button>`
      : "",
  );
}

// ---------- pages: history, logs, settings
const histRow = (h) =>
  `<li><img src="${E(h.image)}" alt="" loading="lazy"><div><b>${E(h.name)}</b><span class="mute">${E(h.game)}, ${at(dateTime, h.claimed_at)}</span></div></li>`;

function renderHistory() {
  const q = $("#hq").value.trim().toLowerCase();
  const days = new Map();
  for (const h of H.filter((h) => (h.name + " " + h.game).toLowerCase().includes(q))) {
    const k = at(day, h.claimed_at);
    days.set(k, [...(days.get(k) || []), h]);
  }
  put(
    $("#hist"),
    [...days].map(([d, L]) => `<h2>${E(d)} <span class="mute">${L.length} phần thưởng</span></h2><ul class="mini grid">${L.map(histRow).join("")}</ul>`).join("") ||
      `<p class="mute">${q ? "Không có phần thưởng nào khớp." : "Chưa nhận phần thưởng nào."}</p>`,
  );
}

function renderLogs() {
  const L = logs.filter((l) => !$("#warnOnly").checked || l.lvl !== "info").reverse();
  put(
    $("#logList"),
    L.length
      ? `<ul class="log">${L.map((l) => `<li class="${E(l.lvl)}"><time>${at(dateTime, l.t)}</time><span>${E(l.msg)}</span></li>`).join("")}</ul>`
      : `<p class="mute">Không có dòng nào.</p>`,
  );
}

function renderSettings() {
  const sw = (k, label, help = "") =>
    `<label class="opt"><input type="checkbox" role="switch" data-k="${k}" ${CFG[k] ? "checked" : ""}><span><b>${label}</b>${help && `<span class="mute">${help}</span>`}</span></label>`;
  const text = (k, label, type = "text", help = "") =>
    `<label class="fld">${label}<input data-k="${k}" type="${type}" value="${E(CFG[k])}" autocomplete="off" ${type === "number" ? 'min="5"' : ""}>${help && `<span class="mute">${help}</span>`}</label>`;
  const u = S.auth?.user;
  $("#setForm").innerHTML = `
    <fieldset><legend>Cách cày</legend>
      ${sw("linked_only", "Chỉ cày game đã liên kết", "Game chưa liên kết vẫn tích được phút, nhưng chỉ nhận được thưởng sau khi bạn liên kết.")}
      ${sw("claim_points", "Nhận điểm kênh", "Tự nhận rương điểm trên kênh đang xem.")}
      ${text("refresh_min", "Tải lại danh sách chiến dịch sau mỗi (phút)", "number", "Ít nhất 5 phút.")}
    </fieldset>
    <fieldset><legend>Thông báo</legend>
      ${sw("notify_claim", "Khi nhận được thưởng")}
      ${sw("notify_new", "Khi game ưu tiên có chiến dịch mới")}
      ${sw("notify_auth", "Khi phiên Twitch hết hạn")}
      ${sw("browser_notify", "Hiện thông báo của trình duyệt", "Chỉ khi trang này đang mở.")}
      ${text("discord_url", "Địa chỉ webhook Discord", "password")}
      ${text("tg_token", "Token bot Telegram", "password")}
      ${text("tg_chat", "ID chat Telegram")}
      <button type="button" class="btn" data-a="testNotify">Gửi thử thông báo</button>
    </fieldset>
    <fieldset><legend>Cập nhật ứng dụng</legend>
      <p>Phiên bản ${E(S.version)}. <span id="upd">${E(S.update)}</span></p>
      ${sw("auto_update", "Tự cập nhật khi có bản mới", "Kiểm tra mỗi giờ. Bản mới bị lỗi khi khởi động sẽ tự quay về bản cũ.")}
      ${text("github_token", "GitHub token", "password", "Cần khi repo là private. Tạo fine-grained token, chỉ chọn repo TwitchDropAuto và quyền Contents: Read-only.")}
    </fieldset>
    <fieldset><legend>Tài khoản Twitch</legend>
      ${S.auth?.logged && u ? `<p>Đang đăng nhập bằng <b>${E(u.display)}</b>.</p><button type="button" class="btn" data-a="logout">Đăng xuất</button>` : `<p>Chưa đăng nhập. <a href="#now">Đăng nhập</a></p>`}
    </fieldset>`;
}

// ---------- data
let syncing = false;
let again = false;
async function sync() {
  if (syncing) return void (again = true);
  syncing = true;
  try {
    [C, Q, H] = await Promise.all([api("/api/campaigns"), api("/api/queue"), api("/api/history")]);
    loaded = true;
    render();
  } catch (e) {
    toast(`Không tải được dữ liệu: ${e.message}`);
  } finally {
    syncing = false;
    if (again) {
      again = false;
      sync();
    }
  }
}

const page = () => (document.querySelector(`[data-p="${location.hash.slice(1)}"]`) ? location.hash.slice(1) : "now");

function render() {
  if (dragging) return;
  buildGames();
  const p = page();
  if (p === "now") renderNow();
  if (p === "games") renderGames();
  if (p === "history") renderHistory();
  if (p === "logs") renderLogs();
  if ($("#pop").open) renderPop();
}

async function route() {
  const p = page();
  document.querySelectorAll("[data-p]").forEach((s) => (s.hidden = s.dataset.p !== p));
  document.querySelectorAll(".nav a").forEach((a) => (a.hash === "#" + p ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  scrollTo(0, 0);
  render();
  if (p === "settings") {
    CFG = await api("/api/settings");
    renderSettings();
  }
}

let listKey = null;
function onState(s) {
  if (S.version && S.version !== s.version) return location.reload(); // the app updated itself
  S = s;
  const key = [s.rev, s.auth.logged, s.channel?.login, s.drop?.id].join();
  if (key !== listKey) {
    listKey = key;
    sync();
  }
  // Between list changes only the watched minutes move.
  const d = C.find((c) => c.id === s.campaign?.id)?.drops.find((d) => d.id === s.drop?.id);
  if (d) d.cur = s.drop.cur;
  if ($("#upd")) $("#upd").textContent = s.update;
  render();
}

function connect() {
  const w = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  w.onopen = () => ($("#conn").textContent = "");
  w.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "state") onState(m.data);
    if (m.type === "logs") logs = m.data;
    if (m.type === "log") logs = [...logs.slice(-499), m.data];
    if (m.type.startsWith("log") && page() === "logs") renderLogs();
    if (m.type === "event") {
      toast(m.text);
      if (S.browser_notify && "Notification" in window && Notification.permission === "granted") new Notification("DropQueue", { body: m.text });
    }
  };
  w.onclose = () => {
    $("#conn").textContent = "Mất kết nối, đang thử lại";
    setTimeout(connect, 3000);
  };
}

// ---------- actions
const byKey = (k) => G.find((g) => g.key === k);
// A row button acts on its game, a bulk button on the ticked ones.
const targets = (b) => (b.dataset.key ? [byKey(b.dataset.key)] : [...picked].map(byKey)).filter(Boolean);
const label = (L) => (L.length === 1 ? L[0].name : `${L.length} game`);
const saveOrder = (keys) => api("/api/queue", "PUT", { keys });
const drop = (g) => (g.black ? api("/api/blacklist/" + encodeURIComponent(g.black), "DELETE") : api("/api/priority/" + encodeURIComponent(g.prio), "DELETE"));
const add = (list, g) => api("/api/" + list, "POST", { id: g.id, name: g.name });

// Runs a change on some games, then offers to put them back exactly as they were.
async function change(L, text, run) {
  const order = Q.priority.map((e) => e.k);
  const before = L.map((g) => ({ id: g.id, name: g.name, prio: g.prio, black: g.black }));
  for (const g of L) await run(g);
  picked.clear();
  await sync();
  toast(text, async () => {
    for (const old of before) {
      const g = G.find((x) => x.key === keyOf(old.id, old.name)) || {};
      if (g.prio && !old.prio) await drop({ prio: g.prio });
      if (g.black && !old.black) await drop({ black: g.black });
      if (old.black && !g.black) await add("blacklist", old);
      if (old.prio && !g.prio) order[order.indexOf(old.prio)] = (await add("priority", old)).k;
    }
    await saveOrder(order);
    await sync();
    toast("Đã hoàn tác");
  });
}

const moved = (keys, from, to) => {
  const k = [...keys];
  k.splice(to, 0, ...k.splice(from, 1));
  return k;
};
async function move(from, to) {
  if (to < 0 || to >= Q.priority.length || from === to) return;
  Q.priority = moved(Q.priority, from, to);
  render();
  await saveOrder(Q.priority.map((e) => e.k));
  await sync();
}

const ACTIONS = {
  undo: () => {
    $("#toast").hidden = true;
    return undo?.();
  },
  pause: () => api("/api/mining/" + (S.paused ? "resume" : "pause"), "POST"),
  skip: async () => {
    await api("/api/mining/skip", "POST");
    toast("Đang tìm kênh khác");
  },
  refresh: async () => {
    await api("/api/refresh", "POST");
    toast("Đang tải lại danh sách chiến dịch");
  },
  code: () => api("/api/auth/start", "POST"),
  cancelCode: () => api("/api/auth/cancel", "POST"),
  token: async () => {
    if (!$("#tok").value.trim()) return $("#tok").focus();
    await api("/api/auth/token", "POST", { token: $("#tok").value });
    toast("Đã đăng nhập");
  },
  logout: async () => {
    if (!confirm("Đăng xuất Twitch? App sẽ ngừng cày cho đến khi bạn đăng nhập lại.")) return;
    await api("/api/auth/logout", "POST");
    location.hash = "now";
  },
  testNotify: async () => {
    const r = Object.entries(await api("/api/settings/test-webhook", "POST"));
    toast(r.length ? r.map(([k, ok]) => `${k}: ${ok ? "đã gửi" : "lỗi"}`).join(", ") : "Chưa nhập Discord hoặc Telegram");
  },
  filter: (b) => {
    filter = b.dataset.id;
    $("#q").value = "";
    renderGames();
  },
  open: (b) => {
    shown = b.dataset.key;
    renderPop();
    $("#pop").showModal();
    $("#pop").scrollTop = 0;
  },
  closePop: () => $("#pop").close(),
  pick: (b) => {
    picked.delete(b.dataset.key) || picked.add(b.dataset.key);
    renderGames();
  },
  unpick: () => {
    picked.clear();
    renderGames();
  },
  move: (b) => {
    const from = byKey(b.dataset.key).pos;
    return move(from, from + +b.dataset.dir);
  },
  prio: (b) => {
    const L = targets(b).filter((g) => !g.prio);
    return change(L, `Đã ưu tiên ${label(L)}`, (g) => add("priority", g));
  },
  block: (b) => {
    const L = targets(b).filter((g) => !g.black);
    return change(L, `Đã chặn ${label(L)}`, (g) => add("blacklist", g));
  },
  unprio: (b) => change(targets(b), `Đã bỏ ưu tiên ${label(targets(b))}`, drop),
  unblock: (b) => change(targets(b), `Đã gỡ chặn ${label(targets(b))}`, drop),
  clear: (b) => {
    const L = targets(b).filter((g) => g.prio || g.black);
    return change(L, `Đã bỏ ưu tiên và chặn ${label(L)}`, drop);
  },
  addPrio: () => addTyped("priority", "Đã ưu tiên"),
  addBlock: () => addTyped("blacklist", "Đã chặn"),
};
async function addTyped(list, text) {
  const r = await add(list, { name: $("#q").value.trim() });
  $("#q").value = "";
  filter = list === "priority" ? "prio" : "black";
  await sync();
  toast(`${text} ${r.name}`);
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-a]");
  if (!b) return;
  const wait = b.matches(".btn");
  if (wait) b.disabled = true;
  try {
    await ACTIONS[b.dataset.a](b);
  } catch (x) {
    toast(`Không làm được: ${x.message}`);
  } finally {
    if (wait) b.disabled = false;
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  if (e.target.id === "tok") $('[data-a="token"]').click();
  if (e.target.id === "q") $('[data-a="addPrio"]')?.focus();
});
$("#pop").addEventListener("click", (e) => e.target.id === "pop" && e.target.close()); // click outside the box
$("#q").addEventListener("input", renderGames);
$("#hq").addEventListener("input", renderHistory);
$("#warnOnly").addEventListener("change", renderLogs);

$("#setForm").addEventListener("submit", (e) => e.preventDefault());
$("#setForm").addEventListener("change", async (e) => {
  const { type, checked, value, dataset } = e.target;
  try {
    if (dataset.k === "browser_notify" && checked && "Notification" in window) await Notification.requestPermission();
    CFG = await api("/api/settings", "PUT", { [dataset.k]: type === "checkbox" ? checked : type === "number" ? +value : value });
    if (type === "number") e.target.value = CFG[dataset.k];
    toast("Đã lưu");
  } catch (x) {
    toast(`Chưa lưu được: ${x.message}`);
  }
});

const list = $("#gameList");
const rowOf = (e) => e.target.closest?.("li[draggable]");
list.addEventListener("dragstart", (e) => {
  dragging = rowOf(e);
  if (!dragging) return;
  dragging.classList.add("drag");
  e.dataTransfer.setData("text/plain", dragging.dataset.key); // Firefox needs some data to start a drag
});
list.addEventListener("dragover", (e) => {
  if (!dragging) return;
  e.preventDefault();
  list.querySelectorAll(".over").forEach((x) => x.classList.remove("over"));
  rowOf(e)?.classList.add("over");
});
list.addEventListener("dragend", () => {
  list.querySelectorAll(".over, .drag").forEach((x) => x.classList.remove("over", "drag"));
  dragging = null;
});
list.addEventListener("drop", (e) => {
  e.preventDefault();
  const from = byKey(dragging?.dataset.key);
  const to = byKey(rowOf(e)?.dataset.key);
  dragging = null;
  if (from && to) move(from.pos, to.pos).catch((x) => toast(`Không đổi được thứ tự: ${x.message}`));
});
document.addEventListener("error", (e) => e.target.tagName === "IMG" && (e.target.style.visibility = "hidden"), true);

addEventListener("hashchange", route);
route();
connect();
setInterval(render, 60000); // keeps "còn … phút" current
