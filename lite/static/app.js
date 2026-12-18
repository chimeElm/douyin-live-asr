const $ = (q) => document.querySelector(q);
const scoreLink = new URLSearchParams(location.search).get("score");
let data,
  selected,
  events = [],
  tracking = true,
  lastText = "",
  timer,
  generation = 0;
const node = (tag, value, cls = "") => {
  const n = document.createElement(tag);
  n.textContent = value;
  n.className = cls;
  return n;
};
const pad = (x) => String(x).padStart(2, "0");
const duration = (s) =>
  [Math.floor(s / 3600), Math.floor(s / 60) % 60, Math.floor(s) % 60]
    .map(pad)
    .join(":");
const date = (id) => {
  let [, d, t] = id.split("_");
  return (
    d.slice(0, 4) +
    "-" +
    d.slice(4, 6) +
    "-" +
    d.slice(6) +
    " " +
    t.match(/../g).join(":")
  );
};
const url = (id, ext) => "/file/" + id + "/" + ext;
const seconds = (i) => i.summary?.seconds ?? (i.size || 0) / (125 * i.bitrate);
function notify(s) {
  clearTimeout(timer);
  $("#toast").hidden = false;
  $("#toast").textContent = s;
  timer = setTimeout(() => ($("#toast").hidden = true), 3200);
}
async function api(path, body) {
  const r = await fetch(
    path,
    body
      ? {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF": $("meta[name=csrf]").content,
          },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (r.status === 401) location.reload();
  if (!r.ok) throw Error(r.status);
  return r;
}
function renderList() {
  let list = $("#list"),
    q = $("#search").value.trim(),
    offset = list.scrollTop;
  list.replaceChildren();
  const items = data.items.filter((i) =>
    (i.id + " " + date(i.id) + " " + (i.anchor || "")).includes(q),
  );
  $("#count").textContent = items.length + " 段";
  for (let i of items) {
    const b = node("button", date(i.id), i.id === selected ? "selected" : "");
    b.append(
      node(
        "small",
        (i.live ? "● 录制中" : i.summary ? "已完成" : "转写中") +
          "  ·  " +
          duration(seconds(i)) +
          "  ·  " +
          i.id.split("_")[0],
      ),
    );
    b.onclick = () => {
      tracking = i.live;
      show(i.id, true);
    };
    list.append(b);
  }
  if (!items.length) list.append(node("p", "没有匹配的记录"));
  list.scrollTop = offset;
}
function renderText() {
  const box = $("#lines"),
    old = box.scrollTop,
    q = $("#filter").value.trim();
  box.replaceChildren();
  for (const e of events) {
    if (($("#only").checked && e.type !== "pause") || !e.text.includes(q))
      continue;
    let row = node("div", "", e.type === "pause" ? "warn" : ""),
      b = node("time", e.time.slice(11, 19));
    row.append(b, node("span", e.text));
    box.append(row);
  }
  if (!box.childElementCount)
    box.append(node("p", events.length ? "没有匹配的内容" : "等待转写内容…"));
  box.scrollTop = tracking ? box.scrollHeight : old;
}
async function show(id, force = false) {
  let i = data.items.find((i) => i.id === id);
  if (!i && data.items.length) return show(data.items[0].id, true);
  if (!i) {
    generation++;
    selected = null;
    document.dispatchEvent(new CustomEvent("score-selection", { detail: null }));
    events = [];
    $("#heading").textContent = "转写详情";
    $("#summary").textContent = "暂无直播记录";
    $("#links").replaceChildren();
    $("#lines").replaceChildren();
    $("#remove").hidden = true;
    renderList();
    return;
  }
  const token = ++generation,
    changed = id !== selected;
  if (changed || force) {
    events = [];
    selected = id;
    document.dispatchEvent(new CustomEvent("score-selection", { detail: selected }));
    $("#lines").scrollTop = 0;
    lastText = "";
  }
  renderList();
  $("#heading").textContent = date(id);
  $("#remove").hidden = i.live || (i.files.includes("mp3") && !i.summary);
  $("#links").replaceChildren();
  if (i.files.includes("txt")) {
    const link = node("a", "下载 TXT");
    link.href = url(id, "txt");
    link.download = id + "_transcript.txt";
    $("#links").append(link);
  }
  if (i.files.includes("jsonl") && (lastText !== id || !i.summary)) {
    const text = await (await api(url(id, "jsonl"))).text();
    if (token !== generation) return;
    events = text
      .trim()
      .split("\n")
      .flatMap((l) => {
        try {
          return [JSON.parse(l)];
        } catch {
          return [];
        }
      });
    if (i.summary) lastText = id;
  }
  const pauses = events.filter((e) => e.type === "pause");
  $("#summary").textContent =
    duration(seconds(i)) +
    " · 停顿 " +
    pauses.length +
    " 次 · 合计 " +
    pauses.reduce((n, e) => n + e.duration, 0).toFixed(1) +
    " 秒 · 最长 " +
    pauses.reduce((n, e) => Math.max(n, e.duration), 0).toFixed(1) +
    " 秒" +
    (i.size ? "" : " · 录音已清理");
  renderText();
}
async function refresh() {
  try {
    data = await (await api("/state")).json();
    const s = data.state,
      live = data.items.find((i) => i.live);
    $("#title").textContent = s.anchor || "直播监控";
    $("#status").textContent =
      {
        recording: "● 录制中",
        checking: "检测中",
        unconfigured: "请设置直播间号",
        connecting: "连接中",
        offline: "等待开播",
        disk_low: "磁盘不足",
        unknown: "检测失败，重试中",
        closed: "重新检测",
        stale: "状态超时",
        stopped: "已停止",
      }[s.state] || "暂无状态";
    $("#status").className = "badge" + (live ? " green" : "");
    $("#info").textContent =
      "房间 " +
      (s.room?.split("/").pop() || data.config.room) +
      "  ·  " +
      (s.source === "audio" ? "纯音频 · " : "") +
      "状态更新 " +
      (s.time || "—").replace("T", " ");
    $("#metrics").replaceChildren();
    for (let [label, val] of [
      ["当前分片", live ? duration(seconds(live)) : "—"],
      ["语音识别", data.asr ? "运行中" : "心跳超时"],
      ["累计录音", duration(data.items.reduce((n, i) => n + seconds(i), 0))],
      ["剩余磁盘", (data.free / 2 ** 30).toFixed(1) + " GB"],
    ]) {
      let box = node("section", "", "card");
      box.append(node("small", label), node("strong", val));
      $("#metrics").append(box);
    }
    if (!selected && scoreLink && data.items.some(i => i.id === scoreLink)) {
      tracking = false;
      await show(scoreLink);
    } else {
      await show(tracking ? (live || data.items[0])?.id : selected);
    }
  } catch {
    $("#status").textContent = "连接异常，重试中";
    $("#status").className = "badge warn";
  }
}
const confirmation = $("#confirm-delete");
let pendingDelete;
$("#remove").onclick = () => {
  if (!selected || $("#remove").hidden) return;
  pendingDelete = selected;
  $("#delete-info").textContent =
    "房间 " + selected.split("_")[0] + " · " + date(selected);
  confirmation.showModal();
};
$("#cancel-delete").onclick = () => confirmation.close();
$("#commit-delete").onclick = async () => {
  const id = pendingDelete;
  const button = $("#commit-delete");
  button.disabled = true;
  try {
    await api("/records/" + id + "/delete", { confirm: id });
    notify("已删除所选记录及关联文件");
    if (selected === id) tracking = true;
  } catch (error) {
    notify(error.message === "409" ? "该分片尚未完成或无法安全删除" : "删除未完成，请刷新核对");
  } finally {
    button.disabled = false;
    confirmation.close();
    await refresh();
  }
};
$("#settings").onclick = () => {
  if (!data) return;
  for (let [k, v] of Object.entries(data.config))
    $("#config").elements[k].value = v;
  $("#settings-dialog").showModal();
};
$("#close").onclick = () => $("#settings-dialog").close();
$("#config").onsubmit = async (e) => {
  e.preventDefault();
  const obj = Object.fromEntries(new FormData(e.target));
  for (let k of ["interval", "pause", "bitrate"]) obj[k] = Number(obj[k]);
  try {
    await api("/settings", obj);
    $("#settings-dialog").close();
    notify("已保存，当前录音不受影响");
    refresh();
  } catch {
    notify("保存失败，请核对设置");
  }
};
$("#exit").onclick = async () => {
  await api("/logout", {});
  location.reload();
};
$("#search").oninput = renderList;
$("#only").onchange = renderText;
$("#filter").oninput = renderText;
$("#lines").onwheel = () => (tracking = false);
$("#lines").ontouchstart = () => (tracking = false);
$("#follow").onclick = () => {
  tracking = true;
  refresh();
};
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 10000);
