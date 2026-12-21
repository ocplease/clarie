// The "Share meeting" dialog, after Orca's "Share with teammates": add people by email (they turn into chips), pick
// what they may do, confirm what that gives them, and see everyone with their answer (pending, email not sent yet,
// declined → share again). The owner also sets who the link works for, which parts are shared, and can stop sharing.
//
// One file for the web page (clarie-cloud site/public/m/) and the desktop app (Clarie web/share-dialog.js): keep the
// two copies the same. No framework; it draws into its own overlay.
//
//   ClarieShare.open({
//     api: (action, body) => Promise<result>,   // the mp-share actions (invite, resend, member, share_again, link,
//                                                // include, revoke), by whatever route the host has
//     meeting: { id, title, link_access, link_token, include },  // id null: not in the cloud yet (the desktop); the
//                                                // host's api then shares it on the first invite, link or setting
//     role: 'owner' | 'editor',
//     members: [...],                           // as mp_share_get / mp_members_json give them
//     me: '<user id>',
//     site: 'https://clarie.card0.app',
//     lang: 'en' | 'zh',
//     onChange: (state) => {},                  // after anything changes: { meeting, members, revoked? }
//   })
(function () {
  const T = {
    en: {
      title: (t) => `Share “${t}”`, untitled: "Untitled meeting",
      add: "Add people by email", invite: (e) => `Invite ${e}`, badEmail: "Not an email address",
      editor: "Can edit", viewer: "Can view", owner: "Owner", you: "you",
      message: "Add a message (optional)", cancel: "Cancel", share: "Share", done: "Done", back: "Back",
      confirmT: (n) => n === 1 ? "Give this person access?" : `Give these ${n} people access?`,
      canSee: "They'll see", canEdit: "They can also edit the notes and to-dos, and invite viewers.",
      canTick: "They can check off to-dos assigned to them.",
      parts: { notes: "the notes", todos: "the to-dos", transcript: "the transcript", video: "the recording" },
      pending: "Pending", notSent: "Email not sent yet", resend: "Resend", sent: "Sent", declined: "Declined",
      again: "Share again", viaLink: "Joined with the link", remove: "Remove",
      removeT: (n) => `Remove ${n}?`, removeS: "They lose access right away. You can share with them again later.",
      dontAsk: "Don't ask again", leave: "Leave",
      access: "Link access", restricted: "Only people added", link: "Anyone signed in with the link can view",
      copy: "Copy link", copied: "Copied",
      shared: "What's shared", notes: "Notes", todos: "To-dos", transcript: "Transcript", video: "Recording",
      download: "Allow download",
      warn: "Everyone here can see what's shared from this meeting, also when your computer is off. A copy is kept in Clarie's cloud while it's shared.",
      stop: "Stop sharing", stopT: "Stop sharing this meeting?",
      stopS: "Everyone but you loses access, and the cloud copy (notes, to-dos, transcript, recording) is deleted. Your meeting on this computer stays.",
      limited: "Hourly email limit reached: the rest go out when you press Resend later.",
      max: "A meeting can be shared with up to 50 people.",
      err: (e) => `Couldn't do that (${e}).`,
    },
    zh: {
      title: (t) => `共享「${t}」`, untitled: "未命名会议",
      add: "输入邮箱添加成员", invite: (e) => `邀请 ${e}`, badEmail: "不是邮箱地址",
      editor: "可编辑", viewer: "可查看", owner: "所有者", you: "你",
      message: "附一句话（可选）", cancel: "取消", share: "共享", done: "完成", back: "返回",
      confirmT: (n) => n === 1 ? "给这个人访问权限？" : `给这 ${n} 个人访问权限？`,
      canSee: "他们能看到", canEdit: "还能编辑纪要和待办，并邀请查看者。",
      canTick: "可以勾选分配给自己的待办。",
      parts: { notes: "纪要", todos: "待办", transcript: "逐字稿", video: "录像" },
      pending: "待接受", notSent: "邮件尚未发送", resend: "重新发送", sent: "已发送", declined: "已拒绝",
      again: "再次共享", viaLink: "通过链接加入", remove: "移除",
      removeT: (n) => `移除 ${n}？`, removeS: "对方会立即失去访问权限。之后可以再次共享。",
      dontAsk: "不再询问", leave: "退出",
      access: "链接权限", restricted: "仅限已添加的人", link: "任何登录的人凭链接可查看",
      copy: "复制链接", copied: "已复制",
      shared: "共享内容", notes: "纪要", todos: "待办", transcript: "逐字稿", video: "录像",
      download: "允许下载",
      warn: "这里的每个人都能看到这场会议共享的内容，你的电脑关机时也可以。共享期间，Clarie 云端会保存一份副本。",
      stop: "停止共享", stopT: "停止共享这场会议？",
      stopS: "除你之外的人都会失去访问权限，云端副本（纪要、待办、逐字稿、录像）会被删除。这台电脑上的会议不受影响。",
      limited: "已达到每小时的邮件上限：其余的稍后点「重新发送」即可。",
      max: "一场会议最多共享给 50 人。",
      err: (e) => `操作失败（${e}）。`,
    },
  };
  const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const COLORS = ["#f6d8c2", "#d7e6c3", "#cfe0f2", "#eed3e6", "#f2e7b5", "#d6d3f0", "#c9ebe3"];
  const color = (s) => COLORS[[...String(s)].reduce((a, c) => a + c.charCodeAt(0), 0) % COLORS.length];

  const CSS = `
.shd-ov{position:fixed;inset:0;background:rgba(0,0,0,.28);z-index:1000;display:flex;align-items:flex-start;justify-content:center;padding:9vh 16px 16px;overflow:auto}
.shd{--_bg:var(--card,#fff);--_ink:var(--ink,#252525);--_mut:var(--mut,#686864);--_line:var(--line,#ddddd5);--_chip:var(--chip,#e7e7dd);--_dark:var(--dark,#252525);--_inv:var(--bg,#f6f6f0);
 width:520px;max-width:100%;background:var(--_bg);color:var(--_ink);border-radius:16px;box-shadow:0 20px 60px rgba(0,0,0,.22);padding:20px 22px 18px;font:13px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI","Microsoft YaHei UI",sans-serif}
.shd h3{margin:0 0 14px;font-size:17px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.shd button{font:inherit;cursor:pointer;border-radius:8px;border:.5px solid var(--_line);background:var(--_bg);color:var(--_ink);padding:6px 12px}
.shd button.pri{background:var(--_dark);border-color:var(--_dark);color:var(--_inv)}
.shd button.lnk{border:0;background:none;padding:0;color:var(--_mut);text-decoration:underline;text-underline-offset:2px}
.shd button.danger{color:#d64545}
.shd button:disabled{opacity:.5;cursor:default}
.shd select,.shd textarea,.shd input{font:inherit;color:var(--_ink);background:var(--_bg);border:.5px solid var(--_line);border-radius:8px;padding:6px 8px}
.shd select{width:auto;flex:none}.shd label{font-size:13px;color:var(--_ink)}
.shd-add{display:flex;gap:8px;align-items:flex-start}
.shd-field{flex:1;display:flex;flex-wrap:wrap;gap:5px;align-items:center;min-height:36px;border:.5px solid var(--_line);border-radius:9px;padding:4px 6px;cursor:text}
.shd-field input{border:0;flex:1;min-width:140px;padding:4px;outline:none;background:transparent}
.shd-chip{display:inline-flex;align-items:center;gap:4px;background:var(--_chip);border-radius:12px;padding:2px 4px 2px 9px}
.shd-chip.bad{background:#f7dada;color:#a12d2d}
.shd-chip b{font-weight:400;cursor:pointer;width:16px;height:16px;display:inline-flex;align-items:center;justify-content:center;border-radius:50%}
.shd-chip b:hover{background:rgba(0,0,0,.1)}
.shd-sug{margin:6px 0 0;color:var(--_mut)} .shd-sug button{width:100%;text-align:left}
.shd-msg{width:100%;margin-top:8px;resize:vertical;min-height:54px}
.shd-ppl{margin:14px 0 4px;max-height:260px;overflow:auto}
.shd-p{display:flex;align-items:center;gap:10px;padding:7px 0}
.shd-av{width:30px;height:30px;border-radius:50%;flex:none;display:flex;align-items:center;justify-content:center;font-weight:600;color:#3a3a36}
.shd-who{flex:1;min-width:0} .shd-who div{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.shd-sub{color:var(--_mut);font-size:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.shd-sub .warn{color:#c27b1f}
.shd-sec{border-top:.5px solid var(--_line);margin-top:12px;padding-top:12px}
.shd-sec h4{margin:0 0 8px;font-size:12px;font-weight:600;color:var(--_mut)}
.shd-row{display:flex;gap:8px;align-items:center}
.shd-tg{display:flex;flex-wrap:wrap;gap:6px 14px} .shd-tg label{display:inline-flex;gap:5px;align-items:center;cursor:pointer}
.shd input[type=checkbox]{accent-color:var(--acc,#4f6b10)}
.shd-warn{display:flex;gap:8px;margin-top:14px;padding:10px 12px;border-radius:10px;background:var(--accbg,#f3f6e4);color:var(--_ink);font-size:12px}
.shd-foot{display:flex;gap:8px;justify-content:flex-end;align-items:center;margin-top:14px}
.shd-foot .sp{flex:1}
.shd-facts{margin:0 0 6px;padding:12px 14px;border:.5px solid var(--_line);border-radius:10px}
.shd-facts ul{margin:6px 0 0;padding-left:18px}
.shd-err{color:#d64545;margin-top:8px}
.shd-note{color:var(--_mut);margin-top:8px}
`;

  function open(opts) {
    const L = T[opts.lang === "zh" ? "zh" : "en"];
    let meeting = { ...opts.meeting }, members = opts.members || [];
    const role = opts.role, isOwner = role === "owner";
    let chips = [], draft = "", inviteRole = "viewer", message = "", step = "form", busy = false, err = "", note = "", target = null, copied = false;

    if (!document.getElementById("shd-css")) {
      const s = document.createElement("style"); s.id = "shd-css"; s.textContent = CSS; document.head.appendChild(s);
    }
    const ov = document.createElement("div");
    ov.className = "shd-ov";
    ov.innerHTML = '<div class="shd" role="dialog" aria-modal="true"></div>';
    const box = ov.firstChild;
    document.body.appendChild(ov);
    const close = () => { ov.remove(); document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") { if (step !== "form") { step = "form"; draw(); } else if (!chips.length) close(); } };
    document.addEventListener("keydown", onKey);
    ov.addEventListener("mousedown", (e) => { if (e.target === ov && !chips.length) close(); });

    const changed = (extra = {}) => opts.onChange && opts.onChange({ meeting, members, ...extra });
    async function run(action, body, after) {
      busy = true; err = ""; note = ""; draw();
      try {
        const r = await opts.api(action, { meeting: meeting.id, lang: opts.lang, ...body });
        if (r && r.meeting) meeting = { ...meeting, ...r.meeting };   // the desktop shares the meeting on first use
        if (r && r.members) members = r.members;
        if (r && r.limited) note = L.limited;
        after && after(r);
        changed();
      } catch (e) {
        const code = String(e && (e.code || e.message) || e);
        err = /TOO_MANY_PEOPLE/.test(code) ? L.max : L.err(code);
      }
      busy = false; draw();
    }

    function commitDraft() {
      for (const p of draft.split(/[\s,;]+/)) {
        const e = p.trim().toLowerCase();
        if (e && !chips.includes(e)) chips.push(e);
      }
      draft = "";
    }
    const name = (m) => m.name || m.email;
    const sharedParts = () => ["notes", "todos", "transcript", "video"].filter((k) => meeting.include?.[k] ?? k !== "video").map((k) => L.parts[k]);
    const linkUrl = () => meeting.link_access === "link" && meeting.link_token ? `${opts.site}/l/${meeting.link_token}` : `${opts.site}/m/${meeting.id}`;

    function personRow(m) {
      const me = m.user_id && m.user_id === opts.me;
      const sub = [];
      if (m.role === "owner") sub.push(esc(L.owner));
      else if (m.status === "declined") {
        sub.push(`<span class="warn">${esc(L.declined)}</span>`);
        if (isOwner) sub.push(`<button class="lnk" data-again="${esc(m.share_id)}">${esc(L.again)}</button>`);
      } else if (m.status === "pending") {
        sub.push(esc(L.pending));
        if (!m.emailed_at) sub.push(`<span class="warn">${esc(L.notSent)}</span>`);
        sub.push(`<button class="lnk" data-resend="${esc(m.share_id)}">${esc(L.resend)}</button>`);
      } else if (m.via === "link") sub.push(esc(L.viaLink));
      if (m.name && m.email) sub.unshift(esc(m.email));
      const ctl = m.role === "owner" ? "" : isOwner
        ? `<select data-role="${esc(m.share_id)}" ${busy ? "disabled" : ""}><option value="editor" ${m.role === "editor" ? "selected" : ""}>${esc(L.editor)}</option><option value="viewer" ${m.role === "viewer" ? "selected" : ""}>${esc(L.viewer)}</option><option value="">${esc(L.remove)}</option></select>`
        : me ? `<button data-leave="${esc(m.share_id)}">${esc(L.leave)}</button>` : `<span class="shd-sub">${esc(m.role === "editor" ? L.editor : L.viewer)}</span>`;
      return `<div class="shd-p"><div class="shd-av" style="background:${color(m.email)}">${esc((name(m)[0] || "?").toUpperCase())}</div>
        <div class="shd-who"><div>${esc(name(m))}${me ? ` (${esc(L.you)})` : ""}</div><div class="shd-sub">${sub.join(" · ")}</div></div>${ctl}</div>`;
    }

    function draw() {
      const title = meeting.title || L.untitled;
      let h = `<h3>${esc(L.title(title))}</h3>`;
      if (step === "confirm") {
        const items = [`${L.canSee} ${sharedParts().join(", ")}.`, inviteRole === "editor" ? L.canEdit : L.canTick];
        h += `<div class="shd-facts"><b>${esc(L.confirmT(chips.length))}</b><div class="shd-sub" style="margin-top:4px">${chips.map(esc).join(", ")}</div>
          <ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
          <div class="shd-foot"><button data-back>${esc(L.back)}</button><button class="pri" data-go ${busy ? "disabled" : ""}>${esc(L.share)}</button></div>`;
      } else if (step === "remove") {
        h += `<div class="shd-facts"><b>${esc(L.removeT(name(target)))}</b><p style="margin:6px 0 0">${esc(L.removeS)}</p>
          <label class="shd-sub" style="margin-top:10px"><input type="checkbox" data-noask> ${esc(L.dontAsk)}</label></div>
          <div class="shd-foot"><button data-back>${esc(L.cancel)}</button><button class="pri danger" data-rm ${busy ? "disabled" : ""}>${esc(L.remove)}</button></div>`;
      } else if (step === "stop") {
        h += `<div class="shd-facts"><b>${esc(L.stopT)}</b><p style="margin:6px 0 0">${esc(L.stopS)}</p></div>
          <div class="shd-foot"><button data-back>${esc(L.cancel)}</button><button class="pri danger" data-stop ${busy ? "disabled" : ""}>${esc(L.stop)}</button></div>`;
      } else {
        const typed = draft.trim().toLowerCase();
        h += `<div class="shd-add"><div class="shd-field">${chips.map((c, i) => `<span class="shd-chip${EMAIL.test(c) ? "" : " bad"}" title="${EMAIL.test(c) ? "" : esc(L.badEmail)}">${esc(c)}<b data-unchip="${i}">×</b></span>`).join("")}
          <input data-in placeholder="${chips.length ? "" : esc(L.add)}" value="${esc(draft)}" autocomplete="off" spellcheck="false"></div>
          ${chips.length ? `<select data-irole>${isOwner ? `<option value="editor" ${inviteRole === "editor" ? "selected" : ""}>${esc(L.editor)}</option>` : ""}<option value="viewer" ${inviteRole === "viewer" ? "selected" : ""}>${esc(L.viewer)}</option></select>` : ""}</div>`;
        if (EMAIL.test(typed) && !chips.includes(typed)) h += `<div class="shd-sug"><button data-sug>${esc(L.invite(typed))}</button></div>`;
        if (chips.length) h += `<textarea class="shd-msg" data-msg maxlength="500" placeholder="${esc(L.message)}">${esc(message)}</textarea>`;
        else {
          h += `<div class="shd-ppl">${members.map(personRow).join("")}</div>`;
          if (isOwner) {
            h += `<div class="shd-sec"><h4>${esc(L.access)}</h4><div class="shd-row"><select data-access style="flex:1" ${busy ? "disabled" : ""}>
                <option value="restricted" ${meeting.link_access !== "link" ? "selected" : ""}>${esc(L.restricted)}</option>
                <option value="link" ${meeting.link_access === "link" ? "selected" : ""}>${esc(L.link)}</option></select>
                <button data-copy>${esc(copied ? L.copied : L.copy)}</button></div></div>
              <div class="shd-sec"><h4>${esc(L.shared)}</h4><div class="shd-tg">${["notes", "todos", "transcript", "video", "download"].map((k) => {
                const on = meeting.include?.[k] ?? (k !== "video" && k !== "download");
                const off = k === "download" && !(meeting.include?.video);
                return `<label><input type="checkbox" data-inc="${k}" ${on ? "checked" : ""} ${busy || off ? "disabled" : ""}> ${esc(L[k])}</label>`;
              }).join("")}</div></div>`;
          } else {
            h += `<div class="shd-sec"><div class="shd-row"><span style="flex:1"></span><button data-copy>${esc(copied ? L.copied : L.copy)}</button></div></div>`;
          }
        }
        h += `<div class="shd-warn"><span>⚠︎</span><span>${esc(L.warn)}</span></div>`;
        h += `<div class="shd-foot">${isOwner && meeting.id && !chips.length ? `<button class="lnk danger" data-stopask>${esc(L.stop)}</button>` : ""}<span class="sp"></span>
          ${chips.length ? `<button data-cancel>${esc(L.cancel)}</button><button class="pri" data-share ${chips.every((c) => EMAIL.test(c)) && !busy ? "" : "disabled"}>${esc(L.share)}</button>`
                         : `<button class="pri" data-done>${esc(L.done)}</button>`}</div>`;
      }
      if (err) h += `<div class="shd-err">${esc(err)}</div>`;
      if (note) h += `<div class="shd-note">${esc(note)}</div>`;
      box.innerHTML = h;
      const input = box.querySelector("[data-in]");
      if (input) {
        input.focus(); input.setSelectionRange(draft.length, draft.length);
        input.addEventListener("input", () => {
          draft = input.value;
          if (/[\s,;]$/.test(draft)) { commitDraft(); }
          draw();
        });
        input.addEventListener("paste", (e) => {
          const t = e.clipboardData?.getData("text"); if (!t) return;
          e.preventDefault(); draft += t; commitDraft(); draw();
        });
        input.addEventListener("keydown", (e) => {
          if (e.key === "Enter") { e.preventDefault(); if (draft.trim()) { commitDraft(); draw(); } else if (chips.length) toConfirm(); }
          if (e.key === "Backspace" && !draft && chips.length) { chips.pop(); draw(); }
        });
      }
      box.querySelector(".shd-field")?.addEventListener("click", (e) => { if (e.target.classList.contains("shd-field")) input?.focus(); });
    }
    function toConfirm() { commitDraft(); if (chips.length && chips.every((c) => EMAIL.test(c))) { step = "confirm"; draw(); } }

    box.addEventListener("input", (e) => { if (e.target.matches("[data-msg]")) message = e.target.value; });
    box.addEventListener("change", (e) => {
      const el = e.target;
      if (el.matches("[data-irole]")) inviteRole = el.value;
      else if (el.matches("[data-role]")) {
        const m = members.find((x) => x.share_id === el.dataset.role);
        if (el.value) run("member", { share_id: m.share_id, role: el.value });
        else askRemove(m);
      } else if (el.matches("[data-access]")) run("link", { access: el.value }, (r) => { meeting.link_access = r.link_access; meeting.link_token = r.link_token; });
      else if (el.matches("[data-inc]")) run("include", { include: { [el.dataset.inc]: el.checked } }, (r) => { meeting.include = r.include; });
    });
    function askRemove(m) {
      if (localStorage.getItem("clarie.share.noRemoveAsk") === "1") return run("member", { share_id: m.share_id, role: null });
      target = m; step = "remove"; draw();
    }
    box.addEventListener("click", async (e) => {
      const el = e.target.closest("button,b[data-unchip]");
      if (!el) return;
      const d = el.dataset;
      if ("unchip" in d) { chips.splice(Number(d.unchip), 1); draw(); }
      else if ("sug" in d) { commitDraft(); draw(); }
      else if ("cancel" in d) { chips = []; draft = ""; message = ""; draw(); }
      else if ("share" in d) toConfirm();
      else if ("back" in d) { step = "form"; draw(); }
      else if ("go" in d) await run("invite", { emails: chips, role: inviteRole, message }, () => { chips = []; message = ""; step = "form"; });
      else if ("done" in d) close();
      else if ("resend" in d) await run("resend", { share_id: d.resend });
      else if ("again" in d) await run("share_again", { share_id: d.again });
      else if ("leave" in d) await run("member", { share_id: d.leave, role: null }, () => { close(); changed({ left: true }); });
      else if ("rm" in d) {
        if (box.querySelector("[data-noask]")?.checked) localStorage.setItem("clarie.share.noRemoveAsk", "1");
        await run("member", { share_id: target.share_id, role: null }, () => { step = "form"; });
      }
      else if ("copy" in d) {
        if (!meeting.id) { await run("publish", {}); if (!meeting.id) return; }
        try { await navigator.clipboard.writeText(linkUrl()); } catch { /* the host shows the link elsewhere too */ }
        copied = true; draw(); setTimeout(() => { copied = false; if (ov.isConnected) draw(); }, 1500);
      }
      else if ("stopask" in d) { step = "stop"; draw(); }
      else if ("stop" in d) await run("revoke", {}, () => { close(); changed({ revoked: true }); });
    });
    draw();
    return { close };
  }

  window.ClarieShare = { open };
})();
