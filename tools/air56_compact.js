// Read-only summary. Never infer a new setpoint from the running frequency.
function renderOverview(data) {
  renderConsent(data);
  for (const button of modeButtons) {
    button.hidden = boundedAir56 && button.dataset.mode === "MIC";
    if (data && boundedAir56 && button.disabled && !button.hidden)
      button.title = "Смена режима сейчас недоступна";
  }
  const hz = document.getElementById("targetHz");
  const trial = document.getElementById("trialInfo");
  const power = document.getElementById("powerState");
  const active = data?.hmi_hv_armed === 1;
  power.hidden = !data || data.hmi_hv_enabled !== 1 || (!active && !hvArmLastError);
  power.classList.toggle("armed", active);
  hvArmTimer.hidden = !active;
  hz.textContent = Number.isFinite(data?.freq_cmd)
    ? data.freq_cmd.toLocaleString("ru-RU", {maximumFractionDigits:2}) + " Гц" : "—";
  if (!data) {
    sysText.textContent = "Нет связи";
    trial.textContent = "Нет данных";
    return;
  }
  const parts = data.mc_confirmed_algorithm ? [] : ["Режим не подтверждён"];
  if (Number.isFinite(data.air56_duration_s) && data.air56_duration_s > 0)
    parts.push("Автостоп через " + data.air56_duration_s + " с");
  if (Number.isFinite(data.vdc)) parts.push("Шина " + data.vdc.toFixed(1).replace(".", ",") + " В");
  trial.textContent = parts.join("  ·  ");
}

// A hanging fetch never reaches the existing error handler. Do not retain
// a previous START or a checked confirmation if polling stops making progress.
function expireOverview(now) {
  if (selectedContext && !consentFresh(now)) resetConsent();
  if (!lastPowerStatus || (now >= lastPowerStatus && now - lastPowerStatus <= 3000)) return;
  startBtn.disabled = true;
  air56Request = null;
  if (clearHistory) clearHistory.disabled = true;
  for (const button of [...modeButtons, ...presetButtons]) button.disabled = true;
  setConnection(false);
  setSystemStatus(null);
  showStartNotice(null);
  renderOverview(null);
  lastUpdate.textContent = "Нет связи";
}
setInterval(() => expireOverview(Date.now()), 500);
