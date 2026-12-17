// Load the same offline DOM as the compact screen regression. No real network.
const fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const harness = fs.readFileSync(path.join(__dirname, "air56_operator_ui.cjs"), "utf8");
const init = harness.slice(0, harness.indexOf("async function check()"));
const run = new Function("require", "process", "setImmediate", init + `
return (async () => {
  await tick();
  const temp = element("tempVal");
  const check = async (delta, pattern) => {
    status = {...saved, ...delta};
    await ctx.refreshStatus();
    assert.match(temp.textContent, pattern);
  };
  await check({}, /^Датчик не подтверждён$/);
  assert.match(temp.title, /29,0 °C/);
  assert.doesNotMatch(temp.textContent, /29|0[.,]000|°C/);
  for (const delta of [{mc_temp_age_ms:300},{mc_age_ms:-1},{mc_transport_fault:1},
                       {bp_temp_age_ms:null},{bp_transport_fault:1}]) {
    await check(delta, /^Нет свежих/);
    assert.equal(temp.title, "");
  }
  await check({bp_temp_raw:300}, /Расхождение/);
  for (const delta of [{mc_temp_c:null,bp_temp_c:null},{mc_temp_c:NaN,bp_temp_c:NaN},
      {mc_temp_raw:29,bp_temp_raw:29},{mc_temp_valid:0,bp_temp_valid:0}])
    await check(delta, /Нет данных|Расхождение/);
  for (const delta of [{mc_temp_fault:1},{bp_temp_flags:158},{mc_fault_current_mask:12},
                       {mc_temp_flags:2,mc_temp_age_ms:500}])
    await check(delta, /^Авария температуры/);
  await check({mc_fault_occurred_mask:12}, /^Перегрев в журнале/);
  function twins(fields) {
    return Object.fromEntries(Object.entries(fields).flatMap(([k,v])=>[["mc_"+k,v],["bp_"+k,v]]));
  }
  await check(twins({mcsdk_telemetry:0,temp_c:30,temp_v:1.2,temp_raw:1489}), /30.0 °C.*1.200 В/);
  const diag = {fw_build:2026121610,temp_raw:10256,temp_flags:156,temp_valid:0};
  await check(twins(diag), /Датчик не подтверждён.*0,516 В/);
  assert.doesNotMatch(temp.textContent, /°C/);
  if (source.includes("mc_tso_estimated_c")) {
    const nominal = {...twins({...diag,temp_raw:23037,temp_c:25}),
      mc_temp_sensor_verified:false,mc_tso_estimated_c:25};
    await check(nominal,/Датчик не подтверждён.*1,160 В.*оценка TSO ≈ 25,0 °C/);
    await check({...nominal,mc_tso_estimated_c:50}, /1,160 В$/);
    await check({...nominal,mc_temp_fault:1}, /^Авария температуры/);
    await check({...nominal,mc_temp_age_ms:300}, /^Нет свежих/);
  }
  await check(twins({...diag,temp_raw:65535}), /^Нет данных АЦП/);
  await check(twins({...diag,temp_flags:158}), /^Авария температуры/);
  await check(twins(diag), /0,516 В/);
  ctx.expireOverview(Date.now()+5000);
  assert.equal(temp.textContent,"Нет связи");
  assert.equal(temp.title,"");
  await check({}, /^Датчик не подтверждён$/);
  status = null;
  await ctx.refreshStatus();
  assert.equal(temp.textContent,"Нет связи");
  assert.equal(temp.title,"");
  assert.equal(calls.length,0);
  console.log("Temperature UI passed, offline replay only");
})();`);
run(require,process,setImmediate).catch(e => { console.error(e); process.exitCode = 1; });
