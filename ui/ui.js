"use strict";
const $ = s => document.querySelector(s);
const input = $("#input");
const transcript = $(".transcript");
const historyNav = $("#history");
const drafts = new Map();
let current = null, snapshot = null, epoch = 0, sending = false, timer, noticeTimer;
let historyVersion = "", turnVersion = "";
const mobile = matchMedia("(max-width:740px)");

function node(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function notice(text) {
  clearTimeout(noticeTimer);
  $("#notice").textContent = text;
  if (text) noticeTimer = setTimeout(() => $("#notice").textContent = "", 4500);
}
async function api(action, args) {
  const response = await fetch("/api", {method:"POST", headers:{
    "Content-Type":"application/json", "X-App-Token":$('meta[name="app-token"]').content
  }, body:JSON.stringify({action, ...args})});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "本地服务没有响应");
  return result;
}
function inlineText(parent, text) {
  for (const part of text.split(/(\*\*[^*\n]+\*\*)/g)) {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4)
      parent.append(node("strong", part.slice(2,-2)));
    else parent.append(document.createTextNode(part));
  }
}
function format(text) {
  const body = node("div", undefined, "answer");
  let paragraph, list, code;
  for (const line of text.split(/\r?\n/)) {
    if (line.trimStart().startsWith("```")) {
      if (code) code = null;
      else { code = node("pre"); body.append(code); }
      paragraph = list = null;
      continue;
    }
    if (code) { code.append(document.createTextNode(line + "\n")); continue; }
    const heading = line.match(/^#{1,6}\s+(.+)/);
    const item = line.match(/^\s*(?:(\d+)[.)、]|[-*])\s+(.+)/);
    if (!line.trim()) { paragraph = list = null; continue; }
    if (heading) {
      const h = node("h3"); inlineText(h,heading[1]); body.append(h);
      paragraph = list = null;
    } else if (item) {
      const tag = item[1] ? "ol" : "ul";
      if (!list || list.localName !== tag) {
        list = node(tag); body.append(list);
        if (tag === "ol") list.start = Number(item[1]);
      }
      const li = node("li"); inlineText(li,item[2]); list.append(li); paragraph = null;
    } else {
      list = null;
      if (!paragraph) { paragraph = node("p"); body.append(paragraph); }
      else paragraph.append(document.createTextNode("\n"));
      inlineText(paragraph,line);
    }
  }
  return body;
}
function action(label, handler, extra = "") {
  const b = node("button",label,("action " + extra).trim());
  b.type = "button";
  b.addEventListener("click", handler);
  return b;
}
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    notice("提示词已复制");
  } catch {
    const temp = node("textarea");
    temp.value = text; document.body.append(temp); temp.select();
    const copied = document.execCommand("copy"); temp.remove();
    notice(copied ? "提示词已复制" : "请选中正文后复制");
  }
}
function paint(item, forceBottom) {
  const changed = current !== item.current;
  if (changed && current !== null) drafts.set(current,input.value);
  current = item.current; snapshot = item;
  if (changed) { input.value = drafts.get(current) || ""; fitInput(); notice(""); }
  const name = item.chats.find(c => c.id === current).title;
  $("#title").textContent = name; $("#title").title = name;
  $("#mode").textContent = item.demo ? "离线演示" : "DeepSeek";
  const hv = JSON.stringify([item.chats,current]);
  if (hv !== historyVersion) {
    historyVersion = hv;
    const priorFocus = historyNav.contains(document.activeElement) ? document.activeElement.dataset.id : null;
    historyNav.replaceChildren(...item.chats.map(chat => {
      const b = node("button",chat.title);
      b.title = chat.title; b.dataset.id = chat.id;
      b.setAttribute("aria-current",String(chat.id === current));
      b.addEventListener("click",() => navigate("state",chat.id));
      return b;
    }));
    if (priorFocus) historyNav.querySelector('[data-id="' + priorFocus + '"]')?.focus();
  }
  const sticky = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 70;
  $("#workspace").classList.toggle("empty",item.turns.length === 0);
  const tv = JSON.stringify([current,item.turns]);
  if (tv !== turnVersion) {
    turnVersion = tv;
    $("#turns").replaceChildren(...item.turns.map((turn,i) => {
      const article = node("article",undefined,"turn");
      article.append(node("p",turn.user_text,"user"));
      const heading = {ready:"提示词",clarify:"需要确认",pending:"正在生成…",error:"生成失败"};
      article.append(node("h2",heading[turn.status],"reply-head"));
      if (turn.status === "ready") {
        article.append(format(turn.prompt),action("复制提示词",() => copy(turn.prompt),"copy"));
      } else if (turn.status === "clarify") {
        article.append(format(turn.questions.map((q,j) => (j+1) + ". " + q).join("\n")));
      } else if (turn.status === "error") {
        article.append(format(turn.error));
        if (i === item.turns.length-1)
          article.append(action("重试",() => submit("retry",{turn:turn.id})));
      }
      return article;
    }));
    if (changed || forceBottom || sticky)
      requestAnimationFrame(() => { transcript.scrollTop = transcript.scrollHeight; });
  }
  const pending = item.turns.some(t => t.status === "pending");
  $(".send").disabled = sending || pending;
  clearTimeout(timer);
  if (pending) timer = setTimeout(() => refresh(current,epoch),400);
}
async function refresh(id,version) {
  try {
    const result = await api("state",{id});
    if (version === epoch) paint(result,false);
  } catch {
    if (version === epoch) { notice("本地连接暂时中断，正在重连…"); timer = setTimeout(() => refresh(id,version),1500); }
  }
}
async function navigate(which,id = null) {
  const version = ++epoch;
  clearTimeout(timer);
  try {
    const result = await api(which,{id});
    if (version !== epoch) return;
    closeMenu(); paint(result,true);
    if (which === "new") input.focus();
  } catch (e) { if (version === epoch) { notice(e.message); if (current) refresh(current,version); } }
}
async function submit(which, args) {
  if (sending || current === null || snapshot.turns.some(t => t.status === "pending")) return;
  const id = current, version = ++epoch;
  sending = true; $(".send").disabled = true; clearTimeout(timer);
  try {
    const data = await api(which,{id,...args});
    if (which === "send") {
      if (current === id && input.value === args.text) { input.value = ""; fitInput(); }
      if (drafts.get(id) === args.text) drafts.delete(id);
    }
    if (version === epoch) paint(data,true);
  } catch (e) { if (version === epoch) notice(e.message); }
  finally {
    sending = false;
    if (snapshot) $(".send").disabled = snapshot.turns.some(t => t.status === "pending");
  }
}
function fitInput() {
  input.style.height = "0px";
  input.style.height = Math.min(input.scrollHeight + 2,145) + "px";
}
function menu(open) {
  $(".app").classList.toggle("open",open);
  $(".menu").setAttribute("aria-expanded",String(open));
  $("main").inert = open && mobile.matches;
  if (open) $(".close-side").focus();
}
function closeMenu() {
  const wasOpen = $(".app").classList.contains("open");
  menu(false);
  if (wasOpen && mobile.matches) $(".menu").focus();
}
$(".menu").onclick = () => menu(true);
$(".close-side").onclick = $(".veil").onclick = closeMenu;
mobile.addEventListener("change",closeMenu);
document.addEventListener("keydown",e => {if(e.key === "Escape") closeMenu();});
$(".new").onclick = () => navigate("new");
$("#composer").onsubmit = e => {
  e.preventDefault();
  if (input.value.trim()) submit("send",{text:input.value});
};
input.addEventListener("input",fitInput);
if (/Mac/.test(navigator.platform)) $("#shortcut").textContent = "⌘ + Enter 发送";
input.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.isComposing && (e.ctrlKey || e.metaKey)) {
    e.preventDefault(); $("#composer").requestSubmit();
  }
});
refresh(null,epoch);
