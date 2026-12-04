const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const specification = JSON.parse(fs.readFileSync(path.join(__dirname, "../webui.json"), "utf8"));

function mount(bridge, filename = "index.html") {
  const html = fs.readFileSync(path.join(__dirname, "../webui", filename), "utf8");
  const source = html.split("<script>")[1].split("</script>")[0];
  const nodes = new Map();
  class Element {
    constructor(tag) {
      this.tag = tag;
      this.dataset = {};
      this.style = {};
      this.children = [];
      this.events = {};
      this.value = "";
      this.attributes = {};
      this.textContent = "";
      this.classes = new Set();
      this.classList = {toggle: (key, enabled) => enabled ? this.classes.add(key) : this.classes.delete(key)};
    }
    set id(value) { nodes.set(value, this); }
    get rows() { return this.children; }
    get options() { return this.children; }
    append(...children) {
      this.children.push(...children);
      children.forEach(child => { child.parent = this; });
      if (this.tag === "select" && this.value === "") this.value = this.children[0]?.value ?? "";
    }
    replaceChildren(...children) {
      this.children = [];
      if (this.tag === "select") this.value = "";
      this.append(...children);
    }
    remove() { this.parent.children = this.parent.children.filter(child => child !== this); }
    setAttribute(key, value) { this.attributes[key] = value; }
    toggleAttribute(key, enabled) {
      if (enabled) this.attributes[key] = "";
      else delete this.attributes[key];
    }
    addEventListener(name, callback) { this.events[name] = callback; }
    querySelectorAll() {
      return this.children.flatMap(child => child.dataset.key ? [child] : child.querySelectorAll());
    }
  }
  for (const [, tag, id] of html.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"/g)) new Element(tag).id = id;
  const root = new Element("html");
  const window = {maibot: bridge, events: {}, addEventListener(name, callback) { this.events[name] = callback; }};
  const document = {documentElement: root, getElementById: id => nodes.get(id),
    createElement: tag => new Element(tag), createElementNS: (_namespace, tag) => new Element(tag)};
  vm.runInNewContext(source, {document, window, setInterval() {}});
  return {window, root, get: id => nodes.get(id)};
}

const point = {time: 40, pad: [0.1, 0.2, -0.25], delta: [0.1, 0, -0.25], label: "失落"};
const emptyView = {time: 60, pad: [0, 0, 0], history: [],
  emotion:{label:"平静",description:"各轴接近中点",intensity:"接近中性",tone:"neutral"}};
const model = {
  ok: true, personality: "测试人设", signature: "sample", revision: 7,
  view: emptyView, weave: true, life: null, enabled: true, recognition: true, reply: false,
  profile: {pleasure: 0, arousal: 0, dominance: 0, sensitivity: 1, recovery: 1, restraint: 0, expression: "warm"},
  relationships: [], scopes: [["qq", "room", "speaker"]],
  sections: [{id:"plugin", title:"常规", fields: [
    {id:"enabled", label:"启用情绪状态", kind:"boolean"},
    {id:"history_days", label:"历史保留天数", kind:"integer", min:1, max:30, step:1}
  ]}],
  settings: {plugin:{enabled:true, history_days:7}}
};
const settled = () => new Promise(resolve => setImmediate(resolve));

test("使用真实桥接协议的主题通知，空历史仍展示当前三轴", async () => {
  const page = mount({ready: Promise.resolve({theme: "dark"}), query: async alias =>
    alias === "dashboard" ? {...model, weave:false} : {src:"data:image/png;base64,eA=="}});
  await settled();
  assert.ok(page.root.classes.has("dark"));
  page.window.events["maibot:context"]({detail: {theme: "light"}});
  assert.equal(page.root.classes.has("dark"), false);
  assert.equal(page.get("meters").children.length, 3);
  assert.equal(page.get("empty").hidden, false);
  assert.ok(Object.hasOwn(page.get("graph").attributes, "hidden"));
  assert.equal(page.get("logo").hidden, false);
  assert.equal(page.get("emotion-label").textContent, "平静");
});

test("用平台、会话、用户请求对象曲线", async () => {
  const requests = [];
  const page = mount({
    ready: Promise.resolve({theme: "light"}),
    query: async (alias, fields) => {
      requests.push([alias, fields]);
      if (alias === "dashboard") return {...model,weave:false};
      if (alias === "view") return {ok: true, view: {...emptyView, history: [point]}};
      return {};
    }
  });
  await settled();
  page.get("scope").value = JSON.stringify(model.scopes[0]);
  await page.get("scope").events.change();
  assert.deepEqual(JSON.parse(JSON.stringify(requests.find(([alias]) => alias === "view"))), ["view",
    {signature: "sample", platform: "qq", session: "room", user: "speaker"}]);
  assert.equal(page.get("empty").hidden, true);
  assert.equal(page.get("graph").children.filter(child => child.tag === "polyline").length, 3);
  assert.match(page.get("sources").children[0].children[0].textContent, /失落/);
});

test("全局面板自动显示一个麦织对象，保留实际生效来源", async () => {
  const life = {current:{title:"读书",start:50,end:150,location:"书房"},next_plan:{title:"午饭",start:160},
    energy:72,mood:3,schedule_enabled:true,sleeping:false};
  const page = mount({ready:Promise.resolve({}),query:async alias => {
    if (alias === "dashboard") return {...model, life, scopes:[],
      contacts:[{scope:["qq","existing-chat","member"],label:"已有联系人"}]};
    if (alias === "view") return {ok:true, view:emptyView, weave:true, life,
      relation:{manual:0,effective:0,maiweave:{found:true,name:"朋友",level:2,scores:{trust:12}}}};
    return {};
  }});
  await settled();
  assert.equal(page.get("sidebar").hidden,false);
  assert.equal(page.get("plans").children[0].children[1].textContent,"读书");
  assert.match(page.get("relation").children[1].textContent,/朋友 · 亲近/);
  assert.match(page.get("relation").children[2].textContent,/普通（手动设置）/);
  assert.equal(page.get("relation-scope").value,JSON.stringify(["qq","existing-chat","member"]));
  assert.equal(page.get("scope").value,JSON.stringify(["","",""]));
});

test("草稿进入表单，冲突保留编辑并使用原始修订号", async () => {
  const calls = [];
  const page = mount({
    ready: Promise.resolve({}), query: async () => model,
    action: async (alias, data) => {
      calls.push([alias, data]);
      return alias === "draft" ? {ok: true, profile: {...model.profile, pleasure: 0.4}} :
        {ok: false, message: "人设或配置已变更。"};
    }
  },"configuration.html");
  await settled();
  await page.get("draft").events.click();
  await page.get("editor").events.submit({preventDefault() {}});
  assert.equal(page.get("pleasure").value, 0.4);
  assert.equal(calls[1][1].revision, 7);
  assert.equal(calls[1][1].profile.pleasure, 0.4);
  assert.match(page.get("save-status").textContent, /已变更/);
  assert.equal(page.get("fields").disabled, false);
  assert.equal(calls[1][1].settings.plugin.history_days,7);
  assert.equal(specification.pages.find(page => page.id === "configuration").actions.save.api,"save");
});

test("配置页数值和手动关系等级均为滑杆，保存传递整数和开关", async () => {
  const page = mount({ready:Promise.resolve({}),query:async () => model,
    action:async (_alias,data) => {
      assert.equal(data.settings.plugin.enabled,false);
      assert.equal(data.settings.plugin.history_days,18);
      assert.equal(data.relationships[0].level,3);
      return {ok:true,revision:8,settings:data.settings,profile:data.profile,relationships:data.relationships};
    }},"configuration.html");
  await settled();
  const fields=page.get("settings").children[0].children[1].children;
  const enabled=fields[0].children[1], history=fields[1].children[1];
  assert.equal(history.type,"range");
  history.value="18";
  enabled.checked=false;
  page.get("add").events.click();
  const row=page.get("relations").rows[0];
  for (const [index,value] of ["qq","room","person"].entries()) row.children[index].children[0].value=value;
  const relation=row.children[3].children[0].children[1];
  assert.equal(relation.type,"range");
  relation.value="3";
  await page.get("editor").events.submit({preventDefault(){}});
  assert.equal(page.get("save-status").textContent,"全部配置已保存。");
});

test("握手和查询失败提供中文状态并允许重试", async () => {
  const missing = mount(null);
  assert.match(missing.get("notice").textContent, /插件侧栏/);
  let healthy = false;
  const failing = mount({ready: Promise.resolve({}), query: async () => {
    if (!healthy) throw new Error("bridge disconnected");
    return model;
  }});
  await settled();
  assert.match(failing.get("notice").textContent, /读取麦情绪失败/);
  healthy = true;
  failing.window.maibot.query=async () => ({...model,weave:false});
  await failing.get("refresh").events.click();
  assert.equal(failing.get("overview").hidden, false);
  assert.equal(failing.get("notice").textContent, "");
});
