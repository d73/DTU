"use strict";
const $ = id => document.getElementById(id);
const json = value => JSON.stringify(value, null, 2);
let objects, current, ref, trail = [], position = -1, epoch = 0;
const context = new Set();
const live = location.pathname.startsWith("/inspector/");
const embedded = live && window.parent !== window;
const inChat = embedded && Boolean(window.parent.SESSION_TOKEN);
let gridToken;
if (live) {
  $("mode").textContent = "Live profile";
  $("close").hidden = !embedded;
  $("close").onclick = () => parent.postMessage({type:"dtu-close"},location.origin);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !picking && embedded) $("close").click();
  });
}

function add(parent, tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  parent.append(el);
  return el;
}
function button(parent, text, fn) {
  const el = add(parent, "button", text);
  el.onclick = fn;
  return el;
}
function inspectable(el, key) {
  el.dataset.objectType = key.split(":")[0];
  el.dataset.objectId = key;
  return el;
}
function details(parent, name, value) {
  const box = add(parent, "details");
  add(box, "summary", name);
  add(box, "pre", json(value));
}
async function api(operation, payload) {
  const headers = {"Content-Type": "application/json"};
  if (live && new URLSearchParams(location.search).has("directory")) payload = {...payload,directory:true};
  if (inChat) headers["X-Session-Token"] = window.parent.SESSION_TOKEN;
  else if (live) {
    if (!gridToken) {
      const response = await fetch("/api/bootstrap",{cache:"no-store"});
      if (!response.ok) throw Error("Open Inspector from the active app.");
      gridToken = (await response.json()).sessionToken;
    }
    headers["X-TermGrid-Token"] = gridToken;
  }
  const response = await fetch((live ? "/api/inspector/" : "/api/") + operation, {
    method: "POST", headers, body: json(payload)
  });
  const data = await response.json();
  if (!response.ok || data.error) throw Error(data.error || "Request failed");
  return data;
}
async function run(fn) {
  const ticket = ++epoch;
  $("error").textContent = "";
  try { await fn(() => ticket === epoch); }
  catch (err) {
    if (ticket === epoch) $("error").textContent = err.message;
  }
}
function invalidate() {
  epoch++;
  $("result").hidden = true;
  $("result").replaceChildren();
}
function explore(limit = 150) {
  const nav = $("objects");
  nav.replaceChildren();
  let displayed = 0;
  for (const item of objects) {
    const title = item.label === item.ref ? item.ref : item.label + " · " + item.ref;
    if (!title.toLowerCase().includes($("search").value.toLowerCase())) continue;
    if (++displayed > limit && item.ref !== ref) continue;
    const el = inspectable(button(nav, title, () => openRef(item.ref)), item.ref);
    el.setAttribute("aria-current", item.ref === ref);
  }
  if (displayed > limit) button(nav,"Load more · "+(displayed-limit)+" remaining", () => explore(limit+150));
}
function attach(key) {
  context.add(key);
  $("chips").replaceChildren();
  for (const chip of context) {
    button($("chips"), chip + " ×", e => {
      context.delete(chip);
      e.currentTarget.remove();
    });
  }
}
const copy = text => run(() => navigator.clipboard.writeText(text));
$("copy").onclick = () => copy(json({refs: [...context], request: $("note").value}));
if (inChat) {
  $("copy").textContent = "Add to chat draft";
  $("copy").onclick = () => parent.postMessage({
    type:"dtu-context",refs:[...context],request:$("note").value
  },location.origin);
}
$("search").oninput = () => explore();
$("theme").onclick = () => {
  $("theme").textContent = document.body.classList.toggle("night") ? "Day" : "Night";
};

function openRef(key, index) {
  run(async valid => {
    const data = await api("dump", {ref:key});
    if (!valid()) return;
    if (index != null) position = index;
    else if (ref !== key) trail.splice(++position, Infinity, key);
    ref = key;
    if (embedded && !inChat) parent.postMessage({type:"dtu-selection", ref}, location.origin);
    render(data);
  });
}
function lens(state) {
  $("state").hidden = !state;
  $("definition").hidden = state;
  for (const tab of $("trail").querySelectorAll(".tab"))
    tab.setAttribute("aria-pressed",String((tab.textContent === "Definition") !== state));
}
function render(data) {
  current = data;
  if (data.live) $("mode").textContent = "Live · " + data.live.host + (data.actions.length ? "" : " · Read only");
  invalidate();
  explore();
  lens(true);
  $("editor").hidden = true;
  const head = inspectable($("heading"), ref);
  head.replaceChildren();
  add(head,"small",data.type,"badge");
  add(head, "h1", (objects.find(x => x.ref === ref)?.label || data.type) + " · " + ref + " @rev " + data.revision);
  button(head, "Back", () => openRef(trail[position-1], position-1)).disabled = position < 1;
  button(head, "Forward", () => openRef(trail[position+1], position+1)).disabled = position >= trail.length-1;
  button(head, "Refresh", () => run(async valid => {
    const items = await api("list",{});
    if (!valid()) return;
    objects = items;
    explore();
    openRef(ref);
  }));
  button(head, "Copy Ref", () => copy(ref));
  button(head, "Copy dump()", () => copy(json(data)));
  button(head, "Reveal", () => {
    $("search").value = "";
    explore();
    document.querySelector("nav [aria-current=true]")?.focus();
  });
  button(head, "Customize with Agent", () => { attach(ref); $("note").focus(); }).className = "customize";
  const path = $("trail");
  path.replaceChildren();
  for (const [i,key] of trail.slice(0,position+1).entries())
    inspectable(button(path, key, () => openRef(key,i)),key);
  button(path,"State (dump)", () => lens(true)).className = "tab";
  button(path,"Definition", () => lens(false)).className = "tab";
  lens(true);
  showState(data);
  showDefinition(data.definition);
  $("commands").hidden = !data.actions.length;
  $("action").replaceChildren();
  for (const a of data.actions) add($("action"),"option",a.name);
  if (data.actions.some(a => a.name === "complete")) $("action").value = "complete";
  if (data.actions.length) selectAction();
}
function showState(data) {
  const panel = inspectable($("state"),ref);
  panel.replaceChildren();
  add(panel,"h2","Core fields");
  add(panel,"small","Scoped to your permissions");
  const filter = add(panel,"input");
  filter.placeholder = "Search fields";
  const rows = add(panel,"div");
  filter.oninput = () => {
    for (const row of rows.children)
      row.hidden = !row.textContent.toLowerCase().includes(filter.value.toLowerCase());
  };
  for (const [name,value] of Object.entries(data.fields)) {
    const meta = data.definition.schema?.properties?.[name];
    const row = add(rows,"div",null,"row");
    const label = add(row,"div",name);
    add(label,"div", (meta?.type || (value === null ? "null" : Array.isArray(value) ? "array" : typeof value)) +
        " · " + (meta?.origin || "read-only"));
    add(row,"code",json(value));
    button(row,"Watch", () => attach(ref + " / " + name));
    if (name === "work_folder") add(label,"small","Context only · Not an access grant");
  }
  if (data.type === "Workspace" && data.fields.connected == null)
    add(panel,"p",live ? "Telemetry unknown · Automatic handoff is off" : "Telemetry unknown");
  add(panel,"h2","Relations");
  for (const [name,links] of Object.entries(data.relations)) {
    const box = add(panel,"div",null,"links");
    const items = [links].flat().filter(Boolean);
    function page(offset) {
      box.replaceChildren();
      if (offset) button(box,"Previous",() => page(offset-25));
      for (const key of items.slice(offset,offset+25))
        inspectable(button(box,name+" → "+key, () => openRef(key)),key);
      if (items.length > offset+25) button(box,"Next · "+items.length+" links",() => page(offset+25));
    }
    page(0);
  }
  if (data.actions.length) {
    add(panel,"h2","Actions");
    for (const [i, action] of data.actions.entries()) {
      const row = add(panel,"div",null,"availability");
      button(row,data.type + "." + action.name,() => {
        $("action").selectedIndex = i;
        selectAction();
        $("commands").scrollIntoView({block:"center"});
      });
      add(row,"small",action.allowed ? "ALLOW" : "BLOCKED","tag " + (action.allowed ? "ok" : "blocked"));
      if (action.blockedReason) add(row,"small",action.blockedReason,"reason");
    }
  }
  add(panel,"h2","History & trace");
  const log = add(panel,"div");
  const events = [...data.history].reverse();
  function historyList(category) {
    log.replaceChildren();
    for (const event of events)
      if (!category || event.category === category) {
        details(log,[event.time,event.actor,event.action || event.event || event.eventId || "Trace",event.outcome].filter(Boolean).join(" · "),event);
        if (!live && event.action) button(log,"Replay event " + event.eventId, () => perform(true,event.eventId));
      }
  }
  for (const category of new Set(["", ...events.map(e => e.category || "")]))
    panel.insertBefore(button(panel,category || "All", () => historyList(category)),log);
  historyList();
}
function stage(rules) {
  invalidate();
  $("editor").hidden = false;
  $("rules").value = json(rules);
  if (live) $("execute").disabled = true;
  $("rules").focus();
}
function showDefinition(def) {
  const panel = $("definition");
  panel.replaceChildren();
  add(panel,"h2","Hooks & Workflows · v"+String(def.version).slice(0,12));
  add(panel,"p","Shipped → Pack → User → Team → Channel → View");
  add(panel,"small","User and View · Presentation only");
  if (current.type === "Job") add(panel,"p",live && current.actions.length
    ? "Scope · #" + current.live.channel + " · Review " + (current.live.review ? "on" : "off")
    : "Scope · Channel Job rules");
  details(panel,"Scope origins",def.origins);
  details(panel,"Effective schema",def.schema);
  details(panel,"View spec",def.view);
  details(panel,"Before & after hooks",def.rules);
  if (!current.actions.length) return;
  button(panel,"Fork / Edit draft", () => stage(def.rules));
  if (["Job","Workspace"].includes(current.type))
    button(panel,live ? (current.live.review ? "Disable channel Review" : "Enable channel Review") : "Load example", () => run(async valid => {
      const example = await api("examples",{ref});
      if (valid()) stage(example.rules);
    }));
  if (live) { add(panel,"p","Custom drafts are preview only. Only the channel Review policy can be activated."); return; }
  button(panel,"Undo (new revision)", () => publish("undo"));
  button(panel,"Reset to parent scope", () => publish("reset"));
}
function publish(op, rules, preview) {
  const prompt = live ? (current.live.review ? "Disable" : "Enable") +
    " Review for all Jobs in #" + current.live.channel + "?" : op + " definition for " + ref + "?";
  if (!confirm(prompt)) return;
  invalidate();
  run(async valid => {
    const dump = await api(op,{ref,version:current.definition.version,rules,preview});
    if (valid()) render(dump);
  });
}
let actionFields;
function selectAction() {
  actionFields?.abort();
  actionFields = new AbortController();
  invalidate();
  const a = current.actions[$("action").selectedIndex];
  $("schema").replaceChildren();
  details($("schema"),"Input schema",a.inputSchema);
  $("input").value = json(a.name === "presence" ? {connected:0} : {});
  const fields = a.inputSchema?.properties || a.inputSchema || {};
  for (const [key, spec] of Object.entries(fields)) {
    const type = spec.type || spec;
    if (!["integer", "number", "string"].includes(type)) continue;
    const label = add($("schema"), "label", key);
    const control = add(label, "input");
    control.type = type === "string" ? "text" : "number";
    if (key === "manager" || key === "channel") {
      const options = add(label, "datalist");
      options.id = "managers";
      for (const {ref:id} of objects)
        if (key === "channel" ? id.startsWith("Channel:") : /^(HumanManager|Member|Group):/.test(id) && id !== ref) add(options,"option",id).value=id;
      control.setAttribute("list",options.id);
    }
    control.value = JSON.parse($("input").value)[key] ?? "";
    control.oninput = () => {
      invalidate();
      try {
        const input = JSON.parse($("input").value);
        if (!control.value) delete input[key];
        else input[key] = type === "string" ? control.value : control.valueAsNumber;
        $("input").value = json(input);
        $("error").textContent = "";
      } catch {
        $("error").textContent = "Correct the action JSON first.";
      }
    };
    $("input").addEventListener("input", () => {
      try { control.value = JSON.parse($("input").value)[key] ?? ""; }
      catch { control.value = ""; }
    }, {signal: actionFields.signal});
  }
  $("execute").disabled = !a.allowed || (live && !$("editor").hidden);
  if (!a.allowed) button($("schema"),a.blockedReason || "Blocked", () => lens(false));
}
$("action").onchange = selectAction;
$("rules").oninput = $("input").oninput = invalidate;
$("discard").onclick = () => { invalidate(); $("editor").hidden = true; selectAction(); };
$("preview").onclick = () => perform(true);
$("execute").onclick = () => perform(false);
function perform(dry,eventId) {
  invalidate();
  run(async valid => {
    const action = $("action").value;
    const payload = {ref,action,eventId,input:JSON.parse($("input").value),
      revision:current.revision,version:current.definition.version};
    if (dry && !$("editor").hidden) {
      payload.rules = JSON.parse($("rules").value);
      if (!Array.isArray(payload.rules)) throw Error("Expected a JSON array of rules");
    }
    if (!dry) {
      if (!confirm("Execute " + action + " on " + (live ? "live Job #" + current.fields.id : ref) + "?")) return;
      payload.requestId = crypto.randomUUID();
    }
    const result = await api(dry ? "preview" : "invoke",payload);
    if (!valid()) return;
    if (dry) preview(result,payload.rules);
    else {
      const refreshed = await api("list",{});
      if (!valid()) return;
      objects = refreshed;
      openRef(ref);
    }
  });
}
function preview(data,rules) {
  const panel = $("result");
  panel.hidden = false;
  add(panel,"h2","DRY-RUN PREVIEW");
  if (data.request?.eventId) add(panel,"p","Replay of event " + data.request.eventId);
  if (data.partial) add(panel,"p","Partial replay · Missing inputs unknown","warning");
  if (live && rules && !data.preview && !data.partial)
    add(panel,"p","Preview only. To activate channel Review, select an Active Job outside Review and preview complete using the supplied policy.","warning");
  if (data.reason) add(panel,"p",data.reason);
  if (rules) {
    const active = current.definition.rules;
    add(panel,"p","Draft changes the rule set from "+active.length+" to "+rules.length+" rules.");
    for (const rule of rules) {
      const old = active.find(r => r.id === rule.id);
      if (rule.id && json(old) !== json(rule))
        add(panel,"p",(old ? "Edit " : "Add ") + rule.id + " · " + rule.phase + " / " + rule.action);
    }
    for (const old of active)
      if (!rules.some(r => r.id === old.id)) add(panel,"p","Remove " + old.id);
    details(panel,"JSON diff",{active,proposed:rules});
  }
  for (const [title,value] of [
    ["Original request",data.request],
    ["Before-hook decisions",data.before],
    ["Recorded vs proposed changes",{recorded:data.recorded ?? "Unknown",proposed:data.changes}],
    ["Suppressed after-hook effects",data.effects]
  ]) {
    add(panel,"h3",title);
    add(panel,"pre",json(value));
  }
  if (rules) button(panel,"Activate", () => publish("activate",rules,data.preview)).disabled =
    (live && !data.preview) ||
    Boolean(data.partial || data.before?.some(x => x.decision?.toUpperCase() === "DENY"));
  panel.scrollIntoView({block:"start"});
}

let picking = false;
function togglePicker(on) {
  picking = on;
  $("pick").setAttribute("aria-pressed",on);
  $("banner").hidden = !on;
  $("menu").hidden = true;
  document.querySelector(".target")?.classList.remove("target");
}
$("pick").onclick = () => togglePicker(!picking);
document.addEventListener("keydown", e => {
  if (picking && e.key === "Escape") togglePicker(false);
});
document.addEventListener("mouseover", e => {
  if (!picking) return;
  document.querySelector(".target")?.classList.remove("target");
  e.target.closest("[data-object-id]")?.classList.add("target");
});
document.addEventListener("click", () => $("menu").hidden = true);
document.addEventListener("contextmenu", e => {
  if (!picking) return;
  const keys = new Set(e.composedPath().map(el => el.dataset?.objectId).filter(Boolean));
  if (!keys.size) return;
  e.preventDefault();
  const menu = $("menu");
  menu.replaceChildren();
  for (const key of keys) {
    button(menu,key, () => openRef(key));
    button(menu,"Attach to composer · "+key, () => attach(key));
  }
  menu.hidden = false;
  menu.style.left = Math.max(0, Math.min(e.clientX,innerWidth-menu.offsetWidth))+"px";
  menu.style.top = Math.max(0, Math.min(e.clientY,innerHeight-menu.offsetHeight))+"px";
});
run(async valid => {
  objects = await api("list",{});
  if (!valid()) return;
  explore();
  const target = Object.fromEntries(new URLSearchParams(location.search));
  if (live && target.ref) openRef(target.ref);
  else if (live && target.kind && target.id) {
    const found = await api("locate",target);
    if (valid()) openRef(found.ref);
  } else if (objects.length) openRef(objects.find(o => o.ref === "Job:112")?.ref || objects[0].ref);
  else $("heading").textContent = "No objects available";
});
