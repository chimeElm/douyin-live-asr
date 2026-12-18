(() => {
  const el = (id) => document.getElementById(id);
  let selected, generation = 0, version, current;
  const labels = {
    PA:"款式介绍能力", PB:"黄金知识与门店信息", PC:"互动承接能力",
    PD:"留人能力", PE:"引导能力", PF:"无关内容扣分", RA:"话术多样性与灵活度",
    RB:"口头禅与重复控制", CA:"停顿频率与时长", CB:"话题衔接与完整性",
  };
  const status = { queued:"已排队", running:"深度评分中", waiting:"等待重试", review:"待复核", done:"已完成", stopped:"已停止" };
  const dt = (seconds) => new Date(seconds * 1000).toLocaleString("zh-CN", {timeZone:"Asia/Shanghai", hour12:false});
  const picker = el("score-versions");
  const trigger = picker.querySelector("summary");
  const versionList = el("score-version-list");
  let versionKeys = "";

  const setStatus = (element, state) => {
    element.textContent = status[state] || state;
    element.dataset.state = state;
  };

  function drawVersions(jobs, selectedJob) {
    picker.hidden = jobs.length < 2;
    if (picker.hidden) {
      picker.open = false;
      return;
    }
    el("score-version-time").textContent = dt(selectedJob.created);
    setStatus(el("score-version-state"), selectedJob.state);

    const keys = JSON.stringify(jobs.map(job => job.version));
    if (keys !== versionKeys) {
      const focused = document.activeElement?.dataset.version;
      versionKeys = keys;
      versionList.replaceChildren(...jobs.map(job => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "score-version-option";
        button.dataset.version = job.version;
        const timestamp = document.createElement("time");
        timestamp.textContent = dt(job.created);
        const badge = document.createElement("span");
        badge.className = "score-version-state";
        const mark = document.createElement("span");
        mark.className = "score-version-mark";
        mark.setAttribute("aria-hidden","true");
        mark.textContent = "✓";
        button.append(timestamp, badge, mark);
        return button;
      }));
      if (focused) Array.from(versionList.children).find(
        button => button.dataset.version === focused)?.focus();
    }
    jobs.forEach((job, i) => {
      const option = versionList.children[i];
      option.setAttribute("aria-pressed", String(job.version === selectedJob.version));
      setStatus(option.querySelector(".score-version-state"), job.state);
    });
  }

  versionList.addEventListener("click", (event) => {
    const item = event.target.closest("button[data-version]");
    const job = current?.data.jobs.find(job => job.version === item?.dataset.version);
    if (!job) return;
    version = job.version;
    current.job = job;
    drawVersions(current.data.jobs, job);
    draw();
    picker.open = false;
    trigger.focus();
  });

  picker.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && picker.open) {
      event.preventDefault();
      picker.open = false;
      trigger.focus();
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const buttons = Array.from(versionList.children);
    if (!buttons.length) return;
    event.preventDefault();
    picker.open = true;
    const index = buttons.indexOf(document.activeElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 :
      index < 0 ? (event.key === "ArrowUp" ? buttons.length - 1 : 0) :
      Math.max(0, Math.min(buttons.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)));
    buttons[next]?.focus();
  });

  document.addEventListener("pointerdown", (event) => {
    if (picker.open && !picker.contains(event.target)) picker.open = false;
  });

  function draw() {
    const { data, job } = current;
    const session = data.session;
    const report = job?.report;
    const pending = data.active;
    const message = data.requested ? "已提交，等待评分进程" : data.stopped ? "已停止，点击开始评分可重新提交" : job ? [
      status[job.state], job.stage, job.model, "思考 " + job.effort,
      job.attempts && job.state !== "done" ? "尝试 " + job.attempts + " 次" : "",
      job.state === "waiting" ? "下次 " + dt(job.next) : "", job.error,
    ].filter(Boolean).join(" · ") : data.requested ? "已提交，等待评分进程" :
      !session.closed ? "等待确认下播满 1 分钟，预计 " + dt(session.due) :
      !session.ready ? "正在等待本场全部转写完成" :
      !data.configured ? "请先填写评分设置" : "本场尚未评分";
    el("score-status").textContent = "本场 " + session.members.length + " 个分片 · " + message;
    el("score-run").hidden = !((session.closed || session.preview) && session.ready && data.configured && !pending);
    el("score-run").textContent = "开始评分";
    el("score-stop").hidden = !pending;
    el("score-copy").hidden = report?.status !== "scored";
    el("score-text").hidden = !report;
    el("score-text").textContent = report?.copy || report?.reason || "";
    el("score-evidence").hidden = report?.status !== "scored";
    const list = el("score-detail");
    list.replaceChildren();
    if (!report?.detail) return;
    const ordered = Object.keys(labels);
    for (const key of ordered) {
      const row = report.detail[key];
      const h = document.createElement("strong");
      h.textContent = labels[key] + "　" + row.score + " 分";
      const p = document.createElement("p");
      p.textContent = row.reason;
      list.append(h,p);
      for (const evidence of row.evidence) {
        const quote = document.createElement("blockquote");
        quote.textContent = "[" + evidence.time.slice(11,19) + "] " + evidence.text;
        list.append(quote);
      }
    }
    const p = document.createElement("p");
    p.textContent = "非允许停顿每小时 " + report.pauses.invalid_per_hour + " 次。停顿以实际采集为准。";
    list.append(p);
  }
  async function query() {
    if (!selected) return;
    const token = ++generation;
    try {
      const data = await (await api("/scoring/records/" + selected)).json();
      if (token !== generation) return;
      let job = data.jobs.find(j => j.version === version) || data.jobs[0];
      drawVersions(data.jobs, job);
      current = {data, job};
      draw();
    } catch (error) {
      if (token !== generation) return;
      el("score-status").textContent = "评分状态暂时无法读取";
    }
  }
  document.addEventListener("score-selection", ({detail}) => {
    selected = detail;
    const params = new URLSearchParams(location.search);
    version = params.get("score") === detail ? params.get("version") : null;
    current = null;
    picker.open = false;
    el("score-panel").hidden = !detail;
    for (const id of ["score-copy","score-run","score-stop","score-versions","score-text","score-evidence"]) el(id).hidden = true;
    el("score-status").textContent = "正在读取场次…";
    query();
  });
  setInterval(() => { if (!document.hidden) query(); }, 10000);
  el("score-run").onclick = async () => {
    const button = el("score-run");
    button.disabled = true;
    try {
      await api("/scoring/records/" + selected, {action:"start"});
      version = null;
      await query();
    } catch { notify("无法提交评分，请检查场次状态"); }
    finally { button.disabled = false; }
  };
  el("score-stop").onclick = async () => {
    const button = el("score-stop");
    button.disabled = true;
    try {
      await api("/scoring/records/" + selected, {action:"stop"});
      notify("已停止评分，录音和转写继续");
      await query();
    } catch { notify("未能停止，评分可能已结束"); await query(); }
    finally { button.disabled = false; }
  };
  el("score-copy").onclick = async () => {
    const value = current?.job?.report?.copy;
    if (!value) return;
    try {
      if (!navigator.clipboard) throw Error();
      await navigator.clipboard.writeText(value);
      notify("微信短评已复制");
    } catch {
      const range = document.createRange();
      range.selectNodeContents(el("score-text"));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      if (document.execCommand("copy")) {
        selection.removeAllRanges();
        notify("微信短评已复制");
      } else notify("已选中短评，请按 Ctrl+C 或长按复制");
    }
  };
  const form = el("score-config"), dialog = el("score-dialog");
  const info = el("score-config-info");
  el("score-settings").onclick = async () => {
    try {
      const cfg = await (await api("/scoring/settings")).json();
      for (const [k,v] of Object.entries(cfg)) if (form.elements[k]) {
        if (k === "enabled") form.elements[k].checked = v; else form.elements[k].value = v;
      }
      form.elements.api_key.value = "";
      form.elements.api_key.placeholder = cfg.has_key ? "已配置，留空保留" : "输入该模型服务的 API Key";
      info.textContent = "规则版本 " + cfg.version;
      dialog.showModal();
    } catch { notify("无法读取评分设置"); }
  };
  el("score-close").onclick = () => dialog.close();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const cfg = Object.fromEntries(new FormData(form));
    cfg.enabled = form.elements.enabled.checked;
    cfg.timeout = Number(cfg.timeout);
    try {
      const result = await fetch("/scoring/settings", {
        method:"POST", headers:{"Content-Type":"application/json","X-CSRF":document.querySelector("meta[name=csrf]").content},
        body:JSON.stringify(cfg),
      });
      const response = await result.json();
      if (!result.ok) throw Error(response.error);
      form.elements.api_key.value = "";
      form.elements.api_key.placeholder = "已配置，留空保留";
      info.textContent = "已保存 · 版本 " + response.version;
      query();
    } catch (error) { info.textContent = error.message || "保存失败"; }
  };
  el("score-probe").onclick = async () => {
    el("score-probe").disabled = true;
    try {
      await api("/scoring/probe", {});
      info.textContent = "使用已保存设置测试，等待后台响应…";
      for (let count=0; count<180 && dialog.open; count++) {
        await new Promise(resolve => setTimeout(resolve, 5000));
        const result = await (await api("/scoring/probe")).json();
        info.textContent = result.message;
        if ("ok" in result) break;
      }
    } catch { info.textContent = "测试请求失败，请检查是否已保存密钥"; }
    finally { el("score-probe").disabled = false; }
  };
})();
