// Exercise the actual browser handlers with a synthetic DOM and recorded status.
// The only fetch implementation in this context is an in-memory recorder.
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const source = fs.readFileSync(process.argv[2], "utf8");
const saved = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const nodes = new Map(), calls = [];
const rect = () => ({left:0, width:320});
function element(id) {
  if (!nodes.has(id)) nodes.set(id, {
    value:"", dataset:{}, style:{}, disabled:false, hidden:false, events:{},
    getBoundingClientRect:rect, parentElement:{getBoundingClientRect:rect},
    closest:element, querySelector:element,
    setAttribute(name) { if (name === "hidden") this.hidden = true; },
    removeAttribute(name) { if (name === "hidden") this.hidden = false; },
    querySelectorAll:sel => sel === ".seg" ? modes : [],
    classList:{toggle(){},add(){},remove(){}},
    addEventListener(event, callback) { this.events[event] = callback; },
  });
  return nodes.get(id);
}
const modes = ["VF","FOC","MIC"].map(mode => Object.assign(element(mode), {dataset:{mode}}));
const presets = ["5","50"].map(hz => Object.assign(element(hz), {dataset:{hz}}));
let status = {...saved,air56_operator_schema:1,air56_profile_problem:"Выберите режим"};
const ctx = vm.createContext({
  document:{
    getElementById:element,
    querySelector:() => null,
    querySelectorAll:sel => sel === "[data-hz]" ? presets : [],
  },
  localStorage:{getItem:()=>""}, setInterval(){},
  fetch:async (url, opts={}) => {
    if (url === "/api/status") {
      if (status === null) throw new Error("offline");
      return {ok:true,json:async()=>({ok:true,data:{...status}})};
    }
    calls.push([url, JSON.parse(opts.body)]);
    return {ok:true,json:async()=>({ok:true})};
  },
});
vm.runInContext(source,ctx);
const tick = () => new Promise(resolve => setImmediate(resolve));
async function check() {
  const start = element("startBtn");
  await tick();
  assert.equal(start.disabled,true);
  assert.equal(presets[0].disabled,false);
  const initial = status;
  const notice = process.argv.includes("--start-notice") ? element("startNotice") : null;
  if (process.argv.includes("--compact")) {
    const box = element("hvConsent"), arm = element("hvArmBtn");
    const ready = {...initial, mc_confirmed_algorithm:"V/f", algorithm_selected:1, algorithm_requested:1,
      freq_cmd:5, air56_duration_s:5, air56_profile_problem:"", hmi_hv_enabled:1, hmi_hv_armed:0,
      hmi_arm_profile:"hv", hmi_arm_confirm:"TEST ONLY", hmi_vbus_hv_calibrated:1};
    status = ready;
    await ctx.refreshStatus();
    assert.equal(element("hvArmConfirm").hidden,true);
    assert.equal(element("hvChoice").hidden,false);
    assert.equal(element("hvPhrase").textContent,"TEST ONLY");
    assert.equal(modes[2].hidden,true);
    assert.equal(arm.disabled,true);
    await arm.events.click();
    assert.equal(calls.length,0);
    for (const change of [null, {estop:1}, {hmi_arm_profile:"lv"}, {hmi_arm_confirm:"CHANGED"},
                          {hmi_vbus_hv_calibrated:0}, {hmi_hv_armed:1}, {freq_cmd:0},
                          {mc_fault:5}, {mc_bad:1}, {mc_bad_cnt:1},
                          {mc_confirmed_algorithm:"FOC",algorithm_selected:2,algorithm_requested:2}]) {
      status = ready;
      await ctx.refreshStatus();
      assert.equal(box.disabled,false);
      box.checked = true;
      box.events.change();
      await ctx.refreshStatus();
      assert.equal(arm.disabled,false);
      assert.equal(start.disabled,true);
      status = change && {...ready,...change};
      await ctx.refreshStatus();
      assert.equal(box.checked,false);
      if (!change) {
        assert.equal(element("powerState").hidden,true);
        assert.equal(element("targetHz").textContent,"—");
      }
      if (change?.hmi_arm_profile === "lv") assert.equal(element("hvArmConfirm").hidden,false);
      assert.equal(calls.length,0);
    }
    status = ready;
    await ctx.refreshStatus();
    box.checked = true;
    box.events.change();
    ctx.expireOverview(Date.now()+3100);
    assert.equal(box.checked,false);
    assert.equal(arm.disabled,true);
    assert.equal(element("targetHz").textContent,"—");
    status = {...ready,hmi_hv_armed:1};
    await ctx.refreshStatus();
    assert.equal(start.disabled,false);
    ctx.expireOverview(Date.now()+3100);
    assert.equal(start.disabled,true);
    assert.equal(element("powerState").hidden,true);
    assert.equal(calls.length,0);
    status = ready;
    await ctx.refreshStatus();
    box.checked = true;
    box.events.change();
    await Promise.all([arm.events.click(),arm.events.click()]);
    assert.deepEqual(calls.splice(0), [["/api/hv-arm",{action:"arm",confirm:"TEST ONLY"}]]);
    assert.equal(box.checked,false);
    assert.equal(arm.disabled,true);
    assert.equal(start.disabled,true);
    status = initial;
    console.log("Compact screen, one-shot consent, profile changes, offline and duplicate submission passed");
  }
  if (notice) {
    status = {...initial, mc_confirmed_algorithm:"V/f", algorithm_selected:1, algorithm_requested:1,
      freq_cmd:0, air56_duration_s:null, air56_profile_problem:"Выберите 5 Гц или 50 Гц для V/f",
      hmi_hv_enabled:1, hmi_hv_armed:1, hmi_hv_started:1, hmi_hv_remaining_s:5.5};
    await ctx.refreshStatus();
    assert.equal(start.disabled,true);
    assert.ok(presets.every(btn => btn.disabled));
    assert.equal(notice.hidden,false);
    assert.match(notice.textContent,/Задание 0 Гц.*изменить нельзя/);
    assert.match(element("hvArmStatus").textContent,/ШИМ двигателя выключен/);
    assert.equal(element("hvArmTimer").textContent,"5.5 с");
    await start.events.click();
    status = {...status, estop:1, mc_fault:3, hmi_hv_armed:0, hmi_hv_started:0};
    await ctx.refreshStatus();
    assert.equal(start.disabled,true);
    assert.match(notice.textContent,/ESTOP/);
    await start.events.click();
    assert.equal(calls.length,0);
    status = initial;
  }
  if (status.hmi_vbus_reference_accepted === 1 && status.hmi_vbus_hv_calibrated === 0) {
    assert.equal(element("hvArmBtn").disabled, true);
    assert.match(element("vbusCalibrationState").textContent, /Исходная калибровка принята/);
  }
  const measured = {...initial, speed:300, enc_source:"uno_q_i2c2", enc_enabled:1, enc_ok:1,
      enc_bus_ok:1, enc_speed_ok:1, enc_age_ms:5, enc_rpm:287, speed_measured_rpm:287,
      speed_source:"encoder"};
  status = measured;
  await ctx.refreshStatus();
  assert.equal(element("speedVal").textContent, "287 об/мин");
  status = null;
  await ctx.refreshStatus();
  assert.equal(element("speedVal").textContent, "Нет данных");
  assert.equal(element("encVal").textContent, "Нет данных");
  if (notice) {
    assert.match(notice.textContent,/Нет свежего статуса/);
    assert.equal(element("hvArmTimer").textContent,"—");
  }
  assert.equal(start.disabled, true);
  for (const bad of [{enc_enabled:0}, {enc_source:"disabled"}, {enc_rpm:null},
                     {speed_source:"unavailable"}, {speed_measured_rpm:null},
                     {enc_age_ms:300}, {enc_age_ms:-1}, {enc_speed_ok:0}, {enc_bus_ok:0}]) {
    status = {...measured, ...bad};
    await ctx.refreshStatus();
    assert.equal(element("speedVal").textContent, "Нет измерения");
  }
  status = initial;
  await ctx.refreshStatus();
  assert.equal(element("speedVal").textContent, "Нет измерения");
  assert.equal(calls.length,0);
  await modes[0].events.click();
  assert.deepEqual(calls.pop(), ["/api/algorithm",{algorithm:1}]);
  presets[0].events.click();
  await tick();
  assert.deepEqual(calls.pop(), ["/api/cmd",{cmd:"SET FREQ 5"}]);
  status = {...status, freq_cmd:5, air56_duration_s:5, air56_profile_problem:""};
  await ctx.refreshStatus();
  assert.equal(start.disabled,true);
  status.hmi_hv_armed=1;
  for (const [algorithm,hz,seconds] of [[1,5,5],[2,5,5],[1,50,22]]) {
    Object.assign(status, {algorithm_selected:algorithm, algorithm_requested:algorithm,
        mc_confirmed_algorithm:algorithm === 1 ? "V/f" : "FOC", freq_cmd:hz, air56_duration_s:seconds});
    await ctx.refreshStatus();
    assert.equal(start.disabled,false);
    if (notice) assert.equal(notice.hidden,true);
    await Promise.all([start.events.click(),start.events.click()]);
    assert.deepEqual(calls.splice(0), [["/api/start-sequence",{algorithm,runlimit_s:seconds}]]);
  }
  for (const bad of [{air56_duration_s:15},{air56_operator_schema:0},{algorithm_requested:2},
                     {air56_profile_problem:"stale"},{mc_age_ms:300},{hmi_hv_armed:0},{bp_fault:5,mc_fault:5}]) {
    const old = status;
    status = {...old,...bad};
    await ctx.refreshStatus();
    assert.equal(start.disabled,true);
    if (notice) assert.equal(notice.hidden,false);
    status = old;
  }
  assert.equal(calls.length, 0);
  console.log("UI profiles, explicit arming, duplicate START and rejected states passed");
}
check().catch(error => { console.error(error); process.exitCode = 1; });
