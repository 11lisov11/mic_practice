const connDot = document.getElementById("connDot");
const connText = document.getElementById("connText");
const sysChip = document.getElementById("sysChip");
const sysText = document.getElementById("sysText");
const startBtn = document.getElementById("startBtn");
const stopBtn = document.getElementById("stopBtn");
const estopBtn = document.getElementById("estopBtn");
const hvArmBlock = document.getElementById("hvArmBlock");
const hvArmStatus = document.getElementById("hvArmStatus");
const hvArmTimer = document.getElementById("hvArmTimer");
const hvArmConfirm = document.getElementById("hvArmConfirm");
const hvArmBtn = document.getElementById("hvArmBtn");
const armProfileToggle = document.getElementById("armProfileToggle");
const armProfileButtons = armProfileToggle
  ? Array.from(armProfileToggle.querySelectorAll("[data-arm-profile]"))
  : [];
const armProfileLabel = document.getElementById("armProfileLabel");
const armProfileNote = document.getElementById("armProfileNote");
const vbusMeterInput = document.getElementById("vbusMeterInput");
const vbusCaptureBtn = document.getElementById("vbusCaptureBtn");
const vbusResetBtn = document.getElementById("vbusResetBtn");
const vbusCalibrationState = document.getElementById("vbusCalibrationState");
const vbusCaptureResult = document.getElementById("vbusCaptureResult");
const modeToggle = document.getElementById("modeToggle");
const modeButtons = Array.from(modeToggle.querySelectorAll(".seg"));
const freqSlider = document.getElementById("freqSlider");
const freqReadout = document.getElementById("freqReadout");
const freqLabel = freqSlider.closest(".freq-block")?.querySelector(".label");
if (freqLabel) freqLabel.textContent = "Задание частоты (Гц)";
const pfcBtn = document.getElementById("pfcBtn");
const brakeSlider = document.getElementById("brakeSlider");
const brakeReadout = document.getElementById("brakeReadout");
const fanSlider = document.getElementById("fanSlider");
const fanReadout = document.getElementById("fanReadout");
const logHours = document.getElementById("logHours");
const logDownload = document.getElementById("logDownload");
const controlAccessBlock = document.getElementById("controlAccessBlock");
const controlTokenInput = document.getElementById("controlToken");
const controlTokenSave = document.getElementById("controlTokenSave");
const controlAccessStatus = document.getElementById("controlAccessStatus");
const stateVal = document.getElementById("stateVal");
const modeVal = document.getElementById("modeVal");
const backendVal = document.getElementById("backendVal");
const linkVal = document.getElementById("linkVal");
const pwmVal = document.getElementById("pwmVal");
const speedVal = document.getElementById("speedVal");
const vdcVal = document.getElementById("vdcVal");
const tempVal = document.getElementById("tempVal");
const currVal = document.getElementById("currVal");
const phaseVal = document.getElementById("phaseVal");
const idRefVal = document.getElementById("idRefVal");
const micSaveVal = document.getElementById("micSaveVal");
const ioVal = document.getElementById("ioVal");
const fanVal = document.getElementById("fanVal");
const encVal = document.getElementById("encVal");
const lastUpdate = document.getElementById("lastUpdate");

let dragging = false;
let freqTimer = null;
let lastSentFreq = null;
let lastEstop = false;
let brakeDragging = false;
let brakeTimer = null;
let lastBrakeDuty = null;
let fanDragging = false;
let fanTimer = null;
let lastFanDuty = null;
let pfcOn = false;
let supportedModes = ["VF"];
let boundedAir56 = false;
let air56Request = null;
let profileBusy = false;
let startBusy = false;
let statusEpoch = 0;
const presets = document.getElementById("air56Presets");
const clearHistory = document.getElementById("air56Clear");
const presetButtons = Array.from(document.querySelectorAll("[data-hz]"));
let hvArmed = false;
let hvArmLastError = "";
let armProfileSwitchReady = false;
let vbusCaptureBusy = false;
let controlAuthRequired = false;
let controlToken = localStorage.getItem("unoqControlToken") || "";

if (controlTokenInput) controlTokenInput.value = controlToken;

function controlHeaders(json = false) {
  const headers = {};
  if (json) headers["Content-Type"] = "application/json";
  if (controlToken) headers["X-UNOQ-Control-Token"] = controlToken;
  return headers;
}

function setAccessStatus(ok, message = "") {
  if (!controlAccessStatus) return;
  controlAccessStatus.classList.toggle("ok", Boolean(ok));
  controlAccessStatus.textContent = message || (ok ? "Ключ сохранён" : "Требуется правильный ключ управления");
}

function noteApiAccess(data) {
  if (data && data.error === "control access key is missing or invalid") {
    setAccessStatus(false);
  }
}

function clamp01(value) {
  return Math.max(0, Math.min(1, Number(value)));
}

function mcField(data, suffix, fallback = 0) {
  const canonical = `mc_${suffix}`;
  const legacy = `bp_${suffix}`;
  if (Object.prototype.hasOwnProperty.call(data, canonical)) return data[canonical];
  if (Object.prototype.hasOwnProperty.call(data, legacy)) return data[legacy];
  return fallback;
}

function vbusReasonRu(value) {
  const reason = String(value || "").trim();
  const exact = {
    "compile-time calibration override": "используется заводское подтверждение сборки",
    "unexpected calibration fault": "проверьте активные и сохранённые ошибки привода",
    "calibration diagnostics unavailable": "нет подтверждения диагностики и состояния защиты",
    "inconsistent calibration frame": "данные одного кадра не согласованы",
    "unchanged or inconsistent calibration sequence": "кадр повторился или нарушен порядок ответов",
    "reference provenance mismatch": "исходный файл калибровки изменился или недоступен",
    "stale calibration telemetry": "отсчёт устарел",
    "zero-point capture is required": "требуется записать нулевую точку при разряженной шине",
    "known-HV capture is required": "требуется записать контрольную точку известного высокого напряжения",
    "stored calibration schema is invalid": "неверная версия файла калибровки",
    "stored calibration points are missing": "в файле отсутствуют измерительные точки",
    "calibration identity is missing": "в файле отсутствует идентификатор прошивок",
    "calibration identity is incomplete": "идентификатор прошивок неполный",
    "firmware or telemetry identity changed; recalibration is required": "состав прошивок изменился, требуется повторная проверка",
    "calibration point values are invalid": "значения измерительных точек повреждены",
    "calibration span is invalid": "недостаточный диапазон между нулевой и рабочей точками",
    "two-point Vbus verification passed": "двухточечная проверка Vbus пройдена",
    "capture a new zero point before the known-HV point": "сначала заново запишите нулевую точку",
    "calibration capture is incomplete": "набор измерений неполный",
    "calibration capture contains non-finite values": "в измерениях есть недопустимые значения",
    "MCSDK Vbus telemetry is not valid": "телеметрия Vbus от MCSDK недостоверна",
    "Nucleo firmware identity is not available": "Nucleo не передал идентификатор прошивки",
    "MCSDK Vbus telemetry fields disagree": "поля телеметрии Vbus от MCSDK не согласованы",
    "motor-controller UART error counter changed during capture": "во время измерения изменился счётчик ошибок UART",
    "firmware or telemetry identity changed during capture": "во время измерения изменился состав прошивок или формат телеметрии",
    "clear motor-controller UART error counters before known-HV capture": "перед рабочей точкой сбросьте ошибки связи с Nucleo",
    "meter voltage must be 0..2 V for zero or 250..360 V for known HV": "введите 0...2 В для нулевой точки или 250...360 В для рабочей точки",
  };
  if (exact[reason]) return exact[reason];
  if (reason.startsWith("stored calibration rejected:")) return `сохранённая калибровка отклонена: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("calibration gain mismatch:")) return `несовпадение масштаба Vbus: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("reported zero-bus voltage is too high:")) return `при разряженной шине измерено слишком высокое напряжение: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("zero-point capture is unstable:")) return `нулевая точка нестабильна: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("zero-point mismatch is too large:")) return `слишком большое расхождение нулевой точки: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("known-HV mismatch is too large:")) return `слишком большое расхождение рабочей точки: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("known-HV capture is unstable:")) return `рабочая точка нестабильна: ${reason.split(":", 2)[1].trim()}`;
  if (reason.startsWith("calibration capture requires 20 samples; got")) return `получено недостаточно отсчётов: ${reason.split("got", 2)[1].trim()} из 20`;
  return reason || "причина не указана";
}

// MCSDK 1608 sends deci-degrees, not an ADC value. Its valid bit is unconditional.
// The diagnostic peer supplies the filtered PC2 signal, without claiming a sensor.
function showIpMTemperature(data) {
  if (!tempVal) return;
  const show = (value, hint = "") => {
    tempVal.textContent = value;
    tempVal.title = hint;
  };
  if (!data) return show("Нет связи");
  const field = name => mcField(data, name, null);
  const prefixes = ["mc_", "bp_"].filter(p => p + "temp_flags" in data);
  const alarm = ["mc_", "bp_"].some(p => data[p+"temp_fault"] === 1 ||
    (data[p+"temp_flags"] & 2) || data[p+"fault"] === 6 || (data[p+"fault_current_mask"] & 8));
  if (alarm) return show("Авария температуры");
  if (["mc_", "bp_"].some(p => data[p+"fault_occurred_mask"] & 8))
    return show("Перегрев в журнале");
  const stale = x => !Number.isInteger(x) || x < 0 || x >= 300;
  if (stale(field("temp_age_ms")) || stale(field("age_ms")) || field("transport_fault") !== 0 ||
      prefixes.some(p => stale(data[p+"temp_age_ms"]) || data[p+"transport_fault"] !== 0))
    return show("Нет свежих данных");
  if (prefixes.length === 2 && ["temp_raw","temp_c","temp_flags","temp_valid","mcsdk_telemetry","fw_build"]
      .some(k => data["mc_"+k] !== data["bp_"+k])) return show("Расхождение данных");
  const raw = field("temp_raw"), c = field("temp_c"), flags = field("temp_flags");
  if (!Number.isInteger(raw) || raw < 0 || raw > 65535 || !Number.isInteger(flags) ||
      flags < 0 || flags > 255 || (flags & 1) !== field("temp_valid") || field("temp_fault") !== 0)
    return show("Нет данных");
  if (field("mcsdk_telemetry") === 1) {
    if (field("fw_build") === 2026121610) {
      if ((flags & 1) || raw === 65535) return show("Нет данных АЦП");
      const volts = (raw * 3.3 / 65536).toFixed(3).replace(".", ",");
      const tso = data.mc_tso_estimated_c;
      const note = Number.isFinite(tso) && tso >= 0 && tso <= 125 &&
        data.mc_temp_sensor_verified === false && Number.isFinite(c) && Math.abs(tso-c) < 0.2
        ? " · оценка TSO ≈ " + tso.toFixed(1).replace(".", ",") + " °C" : "";
      return show("Датчик не подтверждён · PC2 ≈ " + volts + " В" + note,
        "Код после фильтра МСSDK " + raw + ". Расчёт при опорном напряжении 3,3 В.");
    }
    const signed = raw >= 32768 ? raw - 65536 : raw;
    if (!(flags & 1) || !Number.isFinite(c) || Math.abs(c * 10 - signed) > 0.001)
      return show("Нет данных");
    return show("Датчик не подтверждён",
      "Расчёт MCSDK " + c.toFixed(1).replace(".", ",") + " °C. В этой версии нет кода АЦП в ответе.");
  }
  const v = field("temp_v");
  if (field("mcsdk_telemetry") !== 0 || !(flags & 1) || raw <= 0 || raw >= 4095 ||
      !Number.isFinite(v) || !Number.isFinite(c)) return show("Нет данных");
  show(c.toFixed(1) + " °C / " + v.toFixed(3) + " В (" + raw + ")");
}

function setConnection(ok) {
  if (!ok) showIpMTemperature(null);
  connDot.classList.toggle("online", ok);
  connText.textContent = ok ? "онлайн" : "офлайн";
}

function setEstopButton(isLatched) {
  lastEstop = Boolean(isLatched);
  estopBtn.classList.toggle("active", lastEstop);
  estopBtn.textContent = lastEstop ? "Сброс ESTOP" : "Аварийный стоп";
}

function setModeUI(mode) {
  modeButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  modeVal.textContent = mode;
}

function setFreqUI(value, fromStatus = false) {
  const v = Number(value);
  if (!Number.isFinite(v)) return;
  if (!fromStatus || !dragging) {
    freqSlider.value = v.toFixed(1);
    updateTooltip(freqSlider.value);
    if (freqLabel) freqLabel.textContent = `Задание частоты: ${Number(freqSlider.value).toFixed(1)} Гц`;
  }
}

function setFrequencyFromStatus(data) {
  // freq is the local ramp reference, not the operator's setpoint or a measurement.
  setFreqUI(data.freq_cmd ?? data.freq, true);
}

function updateTooltip(value) {
  const v = Number(value);
  freqReadout.textContent = `${v.toFixed(1)} Гц`;
  const min = Number(freqSlider.min);
  const max = Number(freqSlider.max);
  const percent = max > min ? (v - min) / (max - min) : 0;
  const rect = freqSlider.getBoundingClientRect();
  const left = rect.left + rect.width * percent;
  const parentRect = freqSlider.parentElement.getBoundingClientRect();
  const offset = left - parentRect.left;
  freqReadout.style.left = `${offset}px`;
}

function updateBrakeReadout(value) {
  brakeReadout.textContent = `BRK ${(clamp01(value) * 100).toFixed(0)}%`;
}

function updateFanReadout(value) {
  fanReadout.textContent = `FAN ${(clamp01(value) * 100).toFixed(0)}%`;
}

function mcModeName(mode) {
  const code = Number(mode);
  if (code === 5) return "FOC";
  if (code === 4) return "VECTOR";
  if (code === 3) return "SCALAR";
  if (code === 2) return "DUTY";
  if (code === 1) return "DIAG";
  return "OFF";
}

function mcFaultName(code) {
  const names = {
    1: "ESTOP",
    2: "ТАЙМ-АУТ",
    3: "CRC UART",
    4: "КАДР UART",
    5: "ВНУТРЕННЯЯ",
    6: "ТЕМПЕРАТУРА",
  };
  return names[Number(code)] || `КОД ${Number(code)}`;
}

function mcLocalStopLatched(data) {
  return (Number(mcField(data, "status", 0)) & 0x80) !== 0;
}

function mcFaultSummary(data, code) {
  if (mcLocalStopLatched(data)) return "ЛОКАЛЬНЫЙ STOP B1 (PC13)";
  if (Number(code) !== 5) return mcFaultName(code);
  if (Number(data.mc_diag_valid || 0) !== 1) return mcFaultName(code);
  const names = ["NONE", "CRC", "VERSION", "REPLAY", "ESTOP", "SERVICE",
    "COMMAND", "FREQUENCY", "MCSDK", "VBUS", "START", "UART TX", "UART RX", "TIMEOUT", "RX BUFFER"];
  const lastBad = Number(data.mc_last_bad_valid || 0) === 1
    && Number(data.mc_bad_cnt || data.bp_bad_cnt || 0) > 0
    && Number(data.mc_last_bad_reason || 0) > 0;
  const reason = Number(lastBad ? data.mc_last_bad_reason : data.mc_fault_reason || 0);
  let label = names[reason] || `REASON ${reason}`;
  if (reason === 12) {
    const flags = Number((lastBad ? data.mc_last_uart_error_flags : data.mc_uart_error_flags) || 0);
    const bits = [[1, "PE"], [2, "FE"], [4, "NE"], [8, "ORE"]];
    label += `: ${bits.filter(([bit]) => flags & bit).map(([, name]) => name).join("/") || "--"}`;
  } else if (reason === 8) {
    const mask = Number(data.mc_fault_current_mask || data.mc_fault_occurred_mask || 0);
    const labels = {1: "Дедлайн цикла", 2: "Высокое Vbus", 4: "Низкое Vbus",
      8: "Перегрев", 16: "Сбой пуска", 32: "Обратная связь", 64: "Вход аварии",
      128: "Ошибка MCSDK", 1024: "Защита IPM"};
    label = labels[mask] || `MCSDK 0x${mask.toString(16).padStart(4, "0")}`;
  }
  return label;
}

function setIoButtons() {
  if (pfcBtn) {
    pfcBtn.classList.toggle("active", pfcOn);
    pfcBtn.textContent = `PFC: ${pfcOn ? "ON" : "OFF"}`;
  }
}

async function apiCmd(cmd) {
  const res = await fetch("/api/cmd", {
    method: "POST",
    headers: controlHeaders(true),
    body: JSON.stringify({ cmd }),
  });
  const data = await res.json().catch(() => ({ ok: false }));
  noteApiAccess(data);
  if (data.ok !== true && hvArmStatus) {
    hvArmLastError = data.error || "Команда отклонена";
    hvArmStatus.textContent = hvArmLastError;
  }
  return data.ok === true;
}

async function apiSequence(path, body = {}) {
  const res = await fetch(path, {
    method: "POST",
    headers: controlHeaders(true),
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ ok: false, error: "Некорректный ответ" }));
  noteApiAccess(data);
  if (data.ok) {
    hvArmLastError = "";
    if (hvArmStatus) hvArmStatus.textContent = data.message || "Команда выполнена";
  } else {
    hvArmLastError = data.error || "Последовательность отклонена";
    if (hvArmStatus) hvArmStatus.textContent = hvArmLastError;
  }
  return data;
}

async function apiHvArm(action, confirm = "") {
  const res = await fetch("/api/hv-arm", {
    method: "POST",
    headers: controlHeaders(true),
    body: JSON.stringify({ action, confirm }),
  });
  const data = await res.json().catch(() => ({ ok: false, error: "Некорректный ответ" }));
  noteApiAccess(data);
  if (data.ok !== true && hvArmStatus) {
    hvArmLastError = data.error || "HV-разрешение отклонено";
    hvArmStatus.textContent = hvArmLastError;
  } else if (data.ok === true) {
    hvArmLastError = "";
  }
  return data;
}

async function apiArmProfile(profile) {
  const res = await fetch("/api/arm-profile", {
    method: "POST",
    headers: controlHeaders(true),
    body: JSON.stringify({ profile }),
  });
  const data = await res.json().catch(() => ({ ok: false, error: "Некорректный ответ" }));
  noteApiAccess(data);
  if (!data.ok) {
    hvArmLastError = data.error || "Переключение профиля отклонено";
    if (hvArmStatus) hvArmStatus.textContent = hvArmLastError;
  } else {
    hvArmLastError = "";
  }
  return data;
}

async function apiVbusCapture(meterVdc) {
  const body = {};
  if (Number.isFinite(meterVdc)) body.meter_vdc = meterVdc;
  const res = await fetch("/api/calibration/vbus", {
    method: "POST",
    headers: controlHeaders(true),
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ ok: false, error: "Некорректный ответ" }));
  noteApiAccess(data);
  if (!data.ok) throw new Error(data.error || "Измерение Vbus отклонено");
  return data.capture;
}

async function apiVbusReset() {
  const res = await fetch("/api/calibration/vbus", {
    method: "POST",
    headers: controlHeaders(true),
    body: JSON.stringify({ action: "reset" }),
  });
  const data = await res.json().catch(() => ({ ok: false, error: "Некорректный ответ" }));
  noteApiAccess(data);
  if (!data.ok) throw new Error(data.error || "Сброс калибровки отклонён");
  return data.calibration;
}

async function apiStatus() {
  const res = await fetch("/api/status", { cache: "no-store" });
  const data = await res.json().catch(() => ({ ok: false }));
  if (!data.ok) {
    throw new Error(data.error || "status error");
  }
  return data.data;
}

async function sendOperatorHeartbeat() {
  if (!controlAuthRequired || (!controlToken && !uiSessionActive)) return;
  try {
    const res = await fetch("/api/operator-heartbeat", {
      method: "POST",
      headers: controlHeaders(true),
      body: "{}",
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({ ok: false }));
    if (!res.ok || data.ok !== true) noteApiAccess(data);
  } catch (_) {
    setAccessStatus(false, "Нет связи: привод будет остановлен watchdog");
  }
}

async function downloadLogs() {
  const hours = logHours.value;
  const res = await fetch(`/api/logs?hours=${encodeURIComponent(hours)}&download=1`, {
    cache: "no-store",
    headers: controlHeaders(false),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({ error: "Логи недоступны" }));
    noteApiAccess(data);
    throw new Error(data.error || "Логи недоступны");
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `unoq_logs_${hours}h.txt`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function setSystemStatus(data) {
  if (!data) {
    setEstopButton(false);
    sysText.textContent = "СТОП";
    sysChip.classList.remove("run", "estop");
    sysChip.classList.add("stop");
    return;
  }
  const estop = Number(data.estop || 0) === 1;
  setEstopButton(estop);
  if (estop) {
    sysText.textContent = "АВАРИЙНЫЙ СТОП";
    sysChip.classList.remove("run", "stop");
    sysChip.classList.add("estop");
    return;
  }
  const mcFault = Number(mcField(data, "fault", 0));
  const mcBad = Number(mcField(data, "bad_cnt", mcField(data, "bad", 0)));
  if (mcFault !== 0 || mcBad !== 0) {
    sysText.textContent = mcFault !== 0
      ? `БЛОКИРОВКА: ${mcFaultSummary(data, mcFault)}`
      : `ОШИБКА UART: ${mcBad}`;
    sysChip.classList.remove("run", "stop");
    sysChip.classList.add("estop");
    return;
  }
  if (Number(data.pwm || 0) === 0) {
    sysText.textContent = "СТОП";
    sysChip.classList.remove("run", "estop");
    sysChip.classList.add("stop");
    return;
  }
  const target = typeof data.freq_cmd === "number" ? data.freq_cmd : data.freq;
  sysText.textContent = `РАЗГОН ДО ${target.toFixed(1)} Гц`;
  sysChip.classList.remove("stop", "estop");
  sysChip.classList.add("run");
}

function setHvArmUI(data) {
  if (!hvArmBlock || !hvArmStatus || !hvArmTimer || !hvArmBtn) return;
  const enabled = Number(data?.hmi_hv_enabled || 0) === 1;
  hvArmBlock.hidden = !enabled;
  if (!enabled) {
    hvArmed = false;
    return;
  }
  hvArmed = Number(data.hmi_hv_armed || 0) === 1;
  const started = Number(data.hmi_hv_started || 0) === 1;
  const remaining = Number(data.hmi_hv_remaining_s || 0);
  const profile = String(data.hmi_arm_profile || "hv").toLowerCase();
  const isLv = profile === "lv";
  const profileName = isLv ? "LV-тест" : "HV";
  const confirmPhrase = String(data.hmi_arm_confirm || (isLv ? "ARM LV HV OFF" : "ARM 310V"));
  const availableProfiles = Array.isArray(data.hmi_arm_profiles) ? data.hmi_arm_profiles : [profile];
  armProfileSwitchReady = Number(data.hmi_arm_profile_switch_ready || 0) === 1;
  armProfileButtons.forEach((btn) => {
    const target = String(btn.dataset.armProfile || "").toLowerCase();
    btn.classList.toggle("active", target === profile);
    btn.hidden = !availableProfiles.includes(target);
    btn.disabled = hvArmed || !armProfileSwitchReady || target === profile;
  });
  hvArmBlock.classList.toggle("armed", hvArmed);
  hvArmStatus.textContent = hvArmed
    ? (started ? (`${profileName}-сеанс активен` + (data.pwm === 0 ? " · ШИМ двигателя выключен" : "")) : `${profileName} разрешён, ожидается пуск`)
    : (hvArmLastError || `${profileName} заблокирован`);
  hvArmTimer.textContent = `${remaining.toFixed(1)} с`;
  hvArmBtn.textContent = hvArmed ? `Снять ${profileName}-разрешение` : `Разрешить ${profileName} на 30 секунд`;
  hvArmBtn.classList.toggle("disarm", hvArmed);
  hvArmBtn.disabled = !hvArmed && !isLv && data.hmi_vbus_hv_calibrated !== 1;
  if (hvArmConfirm) {
    hvArmConfirm.disabled = hvArmed;
    hvArmConfirm.placeholder = `Введите ${confirmPhrase}`;
  }
  if (armProfileLabel) armProfileLabel.textContent = isLv ? "Низковольтный тест, HV отключена" : "Силовая шина";
  if (armProfileNote) {
    armProfileNote.textContent = isLv
      ? `Только при физически отключённой HV-шине. Каждый пуск ограничен ${Number(data.hmi_start_runlimit_s || 3).toFixed(0)} с; STOP или потеря контроля немедленно отключают выходы.`
      : "Разрешение ограничено по времени. STOP, ESTOP, перезапуск, потеря контроля или тайм-аут снимают его.";
  }
  if (vbusCaptureBtn) vbusCaptureBtn.disabled = hvArmed || vbusCaptureBusy;
  if (vbusResetBtn) vbusResetBtn.disabled = hvArmed || vbusCaptureBusy;
  if (vbusMeterInput) vbusMeterInput.disabled = hvArmed || vbusCaptureBusy;
  if (vbusCalibrationState) {
    const calibrated = Number(data.hmi_vbus_hv_calibrated || 0) === 1;
    const zeroCaptured = Number(data.hmi_vbus_zero_captured || 0) === 1;
    const highCaptured = Number(data.hmi_vbus_high_captured || 0) === 1;
    const reason = vbusReasonRu(data.hmi_vbus_calibration_reason);
    if (calibrated) {
      const meter = Number(data.hmi_vbus_high_meter_vdc || 0).toFixed(1);
      const measured = Number(data.hmi_vbus_high_mc_vdc || 0).toFixed(1);
      vbusCalibrationState.textContent = `Vbus подтверждён: мультиметр ${meter} В, MCSDK ${measured} В.`;
    } else if (data.hmi_vbus_reference_accepted === 1 &&
               data.hmi_vbus_calibration_reason === "reference verified; operating voltage check pending") {
      vbusCalibrationState.textContent = "Исходная калибровка принята. Для этой пары нужна проверка рабочего напряжения. Пуск заблокирован.";
    } else if (zeroCaptured && !highCaptured) {
      vbusCalibrationState.textContent = `Нулевая точка записана; рабочая HV-точка ещё не подтверждена. ${reason}`;
    } else {
      vbusCalibrationState.textContent = `Калибровка Vbus не подтверждена: ${reason}.`;
    }
  }
}

function scheduleFreqSend(value) {
  if (freqTimer) clearTimeout(freqTimer);
  freqTimer = setTimeout(async () => {
    const val = Number(value);
    if (Number.isNaN(val) || lastSentFreq === val) return;
    lastSentFreq = val;
    await apiCmd(`SET FREQ ${val.toFixed(1)}`);
  }, 160);
}

function scheduleBrakeSend(value) {
  if (brakeTimer) clearTimeout(brakeTimer);
  brakeTimer = setTimeout(async () => {
    const val = clamp01(value);
    if (Number.isNaN(val) || lastBrakeDuty === val) return;
    lastBrakeDuty = val;
    await apiCmd(val <= 0.0001 ? "BRAKE OFF" : `BRAKE PWM ${val.toFixed(2)}`);
  }, 160);
}

function scheduleFanSend(value) {
  if (fanTimer) clearTimeout(fanTimer);
  fanTimer = setTimeout(async () => {
    const val = clamp01(value);
    if (Number.isNaN(val) || lastFanDuty === val) return;
    lastFanDuty = val;
    await apiCmd(val <= 0.0001 ? "FAN OFF" : `FAN PWM ${val.toFixed(2)}`);
  }, 160);
}

let uiSessionActive = false;

async function selectAir56Profile(change) {
  if (profileBusy || startBusy || hvArmed || !boundedAir56) return;
  profileBusy = true;
  statusEpoch++;
  startBtn.disabled = true;
  air56Request = null;
  try {
    await change();
  } finally {
    profileBusy = false;
    await refreshStatus();
  }
}

presetButtons.forEach(btn => btn.addEventListener("click", () => {
  if (!btn.disabled) selectAir56Profile(() => apiCmd(`SET FREQ ${btn.dataset.hz}`));
}));

clearHistory?.addEventListener("click", () => {
  if (!clearHistory.disabled) selectAir56Profile(() => apiSequence("/api/clear-history"));
});

function showAir56Profile(data) {
  boundedAir56 = data.fw_build === 2026121609;
  air56Request = null;
  if (presets) presets.hidden = !boundedAir56;
  freqSlider.closest(".freq-row").hidden = boundedAir56;
  freqSlider.disabled = boundedAir56;
  if (!boundedAir56) return;
  const known = data.mc_fw_build === 2026121610 && data.air56_operator_schema === 1;
  const editable = known && data.state === "SAFE" && data.pwm === 0 &&
    data.hmi_hv_armed === 0 && !profileBusy && !startBusy;
  const algo = data.mc_confirmed_algorithm;
  if (clearHistory) clearHistory.disabled = !editable || data.air56_clear_available !== true;
  const confirmed = data.algorithm_selected === data.algorithm_requested &&
    ((algo === "V/f" && data.algorithm_selected === 1) || (algo === "FOC" && data.algorithm_selected === 2));
  presetButtons.forEach(btn => {
    btn.disabled = !editable || !confirmed || (btn.dataset.hz === "50" && algo !== "V/f");
  });
  supportedModes = editable ? ["VF", "FOC"] : [];
  const seconds = data.air56_duration_s;
  if (known && !data.air56_profile_problem && confirmed && !profileBusy &&
      ((data.freq_cmd === 5 && seconds === 5) ||
       (data.freq_cmd === 50 && seconds === 22 && algo === "V/f"))) {
    air56Request = {algorithm:data.algorithm_selected, runlimit_s:seconds};
  }
  document.getElementById("air56Profile").textContent = !known ? "Нужна совместимая версия сервера" :
    data.pwm === 1 ? "Опыт выполняется" : data.air56_profile_problem ||
    (air56Request ? `${algo} · Холостой ход · Автостоп через ${seconds} с` : "Ожидается подтверждение режима");
  document.getElementById("air56Fault").textContent = data.mc_diag_valid === 1 ?
    `Активные ошибки: ${data.mc_fault_active_names?.join(", ") || "нет"}. Сохранённые: ${data.mc_fault_history_names?.join(", ") || "нет"}.` :
    "Нет свежей диагностики";
}

startBtn.addEventListener("click", async () => {
  if (startBusy || profileBusy || startBtn.disabled || (boundedAir56 && !air56Request)) return;
  startBusy = true;
  statusEpoch++;
  startBtn.disabled = true;
  try {
    await apiSequence("/api/start-sequence", air56Request || {});
  } catch {
    hvArmLastError = "Ответ на пуск потерян. Проверьте состояние привода.";
  } finally {
    startBusy = false;
    await refreshStatus();
  }
});

// The checkbox is only a local, single-use selection. Only the separate
// confirmation button may submit it to the existing server-side checks.
const hvConsent = document.getElementById("hvConsent");
const hvChoice = document.getElementById("hvChoice");
const hvPhrase = document.getElementById("hvPhrase");
let consentContext = "";
let selectedContext = "";
let consentPending = false;
let lastPowerStatus = 0;
let consentProfile = "";
let consentDeadline = 0;

function consentFresh(now) {
  return lastPowerStatus > 0 && now >= lastPowerStatus &&
    now - lastPowerStatus <= 3000 && now < consentDeadline;
}

function resetConsent() {
  selectedContext = "";
  consentDeadline = 0;
  hvConsent.checked = false;
  if (!hvArmed && consentProfile !== "lv") hvArmBtn.disabled = true;
}

function renderConsent(data) {
  const profile = data?.hmi_hv_enabled === 1 ? data.hmi_arm_profile : "";
  const phrase = typeof data?.hmi_arm_confirm === "string" ? data.hmi_arm_confirm : "";
  const eligible = profile === "hv" && data.hmi_hv_armed === 0 &&
    data.hmi_vbus_hv_calibrated === 1 && data.estop === 0 && data.pwm === 0 &&
    data.state === "SAFE" && data.mc_fault === 0 && data.mc_bad === 0 &&
    data.mc_bad_cnt === 0 && air56Request && !consentPending && phrase.length > 0;
  const context = eligible ? JSON.stringify([profile, phrase, data.algorithm_selected,
    data.freq_cmd, data.air56_duration_s, data.run_id]) : "";
  const now = Date.now();
  if (profile !== consentProfile) hvArmConfirm.value = "";
  consentProfile = profile;
  if (!context || context !== consentContext || !consentFresh(now)) resetConsent();
  consentContext = context;
  lastPowerStatus = data ? now : 0;
  hvChoice.hidden = profile !== "hv" || hvArmed;
  hvConsent.disabled = !eligible;
  hvArmConfirm.hidden = profile !== "lv" || hvArmed;
  hvArmConfirm.disabled = hvArmConfirm.hidden;
  hvPhrase.textContent = eligible ? phrase : "";
  if (!data) {
    hvArmBtn.disabled = !hvArmed;
    return;
  }
  if (!hvArmed && profile !== "lv")
    hvArmBtn.disabled = !eligible || !hvConsent.checked || selectedContext !== context;
}

hvConsent.addEventListener("change", () => {
  const now = Date.now();
  if (hvConsent.disabled || !hvConsent.checked || !consentContext ||
      now < lastPowerStatus || now - lastPowerStatus > 3000) {
    resetConsent();
    return;
  }
  selectedContext = consentContext;
  consentDeadline = now + 30000;
  hvArmBtn.disabled = false;
});

function consumeConfirmation() {
  if (consentProfile === "lv") return hvArmConfirm.value.trim().toUpperCase();
  const valid = consentProfile === "hv" && !hvConsent.disabled && hvConsent.checked &&
    selectedContext && selectedContext === consentContext && consentFresh(Date.now());
  resetConsent();
  return valid ? hvPhrase.textContent : null;
}

hvChoice.closest("details.options")?.addEventListener("toggle", resetConsent);
if (typeof document.addEventListener === "function") {
  document.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (button && button !== hvArmBtn) resetConsent();
  }, true);
  document.addEventListener("visibilitychange", resetConsent);
}

if (hvArmBtn) {
  hvArmBtn.addEventListener("click", async () => {
    const action = hvArmed ? "disarm" : "arm";
    if (hvArmBtn.disabled || (action === "arm" && consentPending)) return;
    const confirm = action === "disarm" ? "" : consumeConfirmation();
    if (confirm === null) return;
    consentPending = true;
    hvArmBtn.disabled = true;
    try {
      const result = await apiHvArm(action, confirm);
      if (result.ok && hvArmConfirm) hvArmConfirm.value = "";
    } finally {
      consentPending = false;
      await refreshStatus();
    }
  });
}

if (hvArmConfirm) {
  hvArmConfirm.addEventListener("input", () => {
    hvArmLastError = "";
  });
}

armProfileButtons.forEach((btn) => {
  btn.addEventListener("click", async () => {
    if (!armProfileSwitchReady || hvArmed) return;
    const profile = String(btn.dataset.armProfile || "").toLowerCase();
    const result = await apiArmProfile(profile);
    if (result.ok && hvArmConfirm) hvArmConfirm.value = "";
    await refreshStatus();
  });
});

if (vbusCaptureBtn) {
  vbusCaptureBtn.addEventListener("click", async () => {
    const meterText = vbusMeterInput ? vbusMeterInput.value.trim() : "";
    const meterVdc = meterText === "" ? Number.NaN : Number(meterText.replace(",", "."));
    if (vbusMeterInput?.validity?.badInput || (meterText !== "" && !Number.isFinite(meterVdc))) {
      vbusCaptureResult.textContent = "Введите корректное напряжение мультиметра.";
      return;
    }
    vbusCaptureBusy = true;
    vbusCaptureBtn.disabled = true;
    if (vbusMeterInput) vbusMeterInput.disabled = true;
    vbusCaptureResult.textContent = "Собираю 20 безопасных отсчётов...";
    try {
      const capture = await apiVbusCapture(meterVdc);
      const raw = capture.mc_vbus_raw;
      const scaled = capture.mc_vdc;
      const meter = capture.meter_vdc == null ? "не введено" : `${Number(capture.meter_vdc).toFixed(1)} В`;
      vbusCaptureResult.textContent =
        `${capture.meter_vdc == null ? "Только измерение, калибровка не записана" : "Точка записана"}: raw ${raw.mean.toFixed(1)} (${raw.min.toFixed(0)}...${raw.max.toFixed(0)}), ` +
        `Vbus ${scaled.mean.toFixed(2)} В, мультиметр ${meter}.`;
      await refreshStatus();
    } catch (err) {
      vbusCaptureResult.textContent = vbusReasonRu(err.message || "Измерение Vbus не выполнено.");
    } finally {
      vbusCaptureBusy = false;
      vbusCaptureBtn.disabled = hvArmed;
      if (vbusMeterInput) vbusMeterInput.disabled = hvArmed;
    }
  });
}

if (vbusResetBtn) {
  vbusResetBtn.addEventListener("click", async () => {
    vbusCaptureBusy = true;
    vbusResetBtn.disabled = true;
    if (vbusCaptureResult) vbusCaptureResult.textContent = "Сбрасываю калибровку и подтверждаю STOP...";
    try {
      await apiVbusReset();
      if (vbusCaptureResult) vbusCaptureResult.textContent = "Калибровка Vbus сброшена.";
      await refreshStatus();
    } catch (err) {
      if (vbusCaptureResult) vbusCaptureResult.textContent = vbusReasonRu(err.message || "Сброс не выполнен.");
    } finally {
      vbusCaptureBusy = false;
      vbusResetBtn.disabled = hvArmed;
    }
  });
}

stopBtn.addEventListener("click", async () => {
  await apiSequence("/api/stop-sequence");
  await refreshStatus();
});

estopBtn.addEventListener("click", async () => {
  if (lastEstop) {
    await apiCmd("ESTOP CLEAR");
  } else {
    await apiSequence("/api/stop-sequence", { emergency: true });
  }
  await refreshStatus();
});

if (pfcBtn) {
  pfcBtn.addEventListener("click", async () => {
    pfcOn = !pfcOn;
    await apiCmd(`PFC ${pfcOn ? "ON" : "OFF"}`);
    setIoButtons();
  });
}

modeButtons.forEach((btn) => {
  btn.addEventListener("click", async () => {
    const mode = btn.dataset.mode;
    if (!supportedModes.includes(mode)) return;
    if (boundedAir56) {
      await selectAir56Profile(() => apiSequence("/api/algorithm", {algorithm:mode === "VF" ? 1 : 2}));
      return;
    }
    setModeUI(mode);
    await apiCmd(`MODE ${mode}`);
  });
});

freqSlider.addEventListener("input", (event) => {
  const value = Number(event.target.value);
  setFreqUI(value);
  updateTooltip(value);
  freqReadout.classList.add("show");
  scheduleFreqSend(value);
});

freqSlider.addEventListener("pointerdown", () => {
  dragging = true;
  updateTooltip(freqSlider.value);
  freqReadout.classList.add("show");
});

freqSlider.addEventListener("pointerup", () => {
  dragging = false;
  freqReadout.classList.remove("show");
});

freqSlider.addEventListener("pointerleave", () => {
  if (!dragging) freqReadout.classList.remove("show");
});

if (brakeSlider) {
  brakeSlider.addEventListener("input", (event) => {
    const value = Number(event.target.value);
    updateBrakeReadout(value);
    scheduleBrakeSend(value);
  });
  brakeSlider.addEventListener("pointerdown", () => {
    brakeDragging = true;
  });
  brakeSlider.addEventListener("pointerup", () => {
    brakeDragging = false;
  });
  brakeSlider.addEventListener("pointerleave", () => {
    brakeDragging = false;
  });
}

if (fanSlider) {
  fanSlider.addEventListener("input", (event) => {
    const value = Number(event.target.value);
    updateFanReadout(value);
    scheduleFanSend(value);
  });
  fanSlider.addEventListener("pointerdown", () => {
    fanDragging = true;
  });
  fanSlider.addEventListener("pointerup", () => {
    fanDragging = false;
  });
  fanSlider.addEventListener("pointerleave", () => {
    fanDragging = false;
  });
}

if (controlTokenSave) {
  controlTokenSave.addEventListener("click", () => {
    controlToken = controlTokenInput ? controlTokenInput.value.trim() : "";
    if (controlToken) {
      localStorage.setItem("unoqControlToken", controlToken);
      setAccessStatus(true);
    } else {
      localStorage.removeItem("unoqControlToken");
      setAccessStatus(false, "Ключ удалён");
    }
  });
}

logDownload.addEventListener("click", async () => {
  logDownload.disabled = true;
  try {
    await downloadLogs();
  } catch (err) {
    setAccessStatus(false, err.message || "Логи недоступны");
  } finally {
    logDownload.disabled = false;
  }
});

// Presentation only. The original controller and HMI gates remain authoritative.
function showStartNotice(data, standaloneHv) {
  const note = document.getElementById("startNotice");
  if (!note) return;
  let reason = "";
  if (!data) {
    reason = "Нет свежего статуса контроллера.";
  } else if (boundedAir56 && startBtn.disabled) {
    if (Number(data.estop) === 1) reason = "Активен аварийный стоп (ESTOP).";
    else if (data.pwm === 1) reason = "ШИМ двигателя уже включён.";
    else if (startBusy || profileBusy) reason = "Ожидается ответ контроллера.";
    else if (Number(mcField(data, "fault", 0)) !== 0) reason = "Ошибка контроллера " + mcField(data, "fault") + ".";
    else if (Number(mcField(data, "bad", 0)) !== 0 || Number(mcField(data, "bad_cnt", 0)) !== 0)
      reason = "Ошибка обмена с Nucleo.";
    else if (!air56Request) {
      const problem = document.getElementById("air56Profile").textContent;
      reason = problem;
      if (data.freq_cmd === 0) {
        reason = "Задание 0 Гц. " + (hvArmed
          ? "Пока действует разрешение, частоту изменить нельзя."
          : problem);
      }
    } else if (!standaloneHv || !hvArmed) reason = "Нет разрешения " + (data.hmi_arm_profile === "lv" ? "LV." : "HV.");
    else reason = "Контроллер не подтвердил готовность.";
  }
  const message = reason ? "Пуск заблокирован. " + reason : "";
  if (note.textContent !== message) note.textContent = message;
  note.hidden = !message;
}

async function refreshStatus() {
  const epoch = ++statusEpoch;
  try {
    const data = await apiStatus();
    if (epoch !== statusEpoch) return;
    uiSessionActive = data.hmi_ui_session_active === 1;
    controlAuthRequired = Number(data.hmi_control_auth_required || 0) === 1;
    if (controlAccessBlock) controlAccessBlock.hidden = !controlAuthRequired;
    if (controlAuthRequired && controlToken) setAccessStatus(true, "Ключ загружен на этом устройстве");
    setConnection(true);
    supportedModes = Array.isArray(data.mc_supported_modes) && data.mc_supported_modes.length
      ? data.mc_supported_modes
      : ["VF"];
    showAir56Profile(data);
    modeButtons.forEach((btn) => {
      const available = supportedModes.includes(btn.dataset.mode);
      btn.disabled = !available;
      btn.title = available ? "" : "Не поддерживается загруженной прошивкой контроллера";
    });
    setModeUI(boundedAir56 ? (data.mc_confirmed_algorithm === "V/f" ? "VF" : data.mc_confirmed_algorithm || "—") : data.mode);
    setFrequencyFromStatus(data);
    setSystemStatus(data);
    setHvArmUI(data);
    stateVal.textContent = data.state;
    if (backendVal) {
      backendVal.textContent = mcModeName(mcField(data, "cmd_mode", mcField(data, "mode", 0)));
    }
    if (linkVal) {
      const mcFault = Number(mcField(data, "fault", 0));
      const mcBad = Number(mcField(data, "bad_cnt", mcField(data, "bad", 0)));
      const mcAge = Number(mcField(data, "rsp_age_ms", mcField(data, "age_ms", -1)));
      const linkState = mcFault !== 0 || mcLocalStopLatched(data) ? mcFaultSummary(data, mcFault) : (mcBad !== 0 ? "ОШИБКА UART" : "OK");
      linkVal.title = data.mc_fault_detail || "";
      linkVal.textContent = `${linkState} / bad=${mcBad} / ${mcAge.toFixed(0)} мс`;
    }
    pwmVal.textContent = data.pwm;
    const encoderValid = data.enc_ok === 1 && data.enc_speed_ok === 1 &&
      Number.isFinite(data.enc_rpm) && data.enc_source !== "disabled" && data.enc_enabled !== 0;
    const measured = encoderValid && (!boundedAir56 || (
      data.enc_enabled === 1 && data.enc_bus_ok === 1 && data.speed_source === "encoder" &&
      data.speed_measured_rpm === data.enc_rpm &&
      Number.isInteger(data.enc_age_ms) && data.enc_age_ms >= 0 && data.enc_age_ms < 300));
    speedVal.textContent = measured ? `${data.enc_rpm.toFixed(0)} об/мин` : "Нет измерения";
    vdcVal.textContent = `${data.vdc.toFixed(2)} В`;

    showIpMTemperature(data);

    currVal.textContent = Number(mcField(data, "mcsdk_telemetry", 0)) === 1
      ? "Нет измерения"
      : `${data.ia.toFixed(2)} / ${data.ib.toFixed(2)} / ${data.ic.toFixed(2)} А`;
    currVal.title = Number(mcField(data, "mcsdk_telemetry", 0)) === 1
      ? "Фазные токи Nucleo пока не передаются; локальные ADC Uno Q не являются токами двигателя"
      : "";

    if (phaseVal) {
      const phaseValid = Number(mcField(data, "phase_valid", 0)) === 1;
      const cVirtual = Number(mcField(data, "phase_c_virtual", 0)) === 1;
      const pa = Number(mcField(data, "phase_a_v", 0));
      const pb = Number(mcField(data, "phase_b_v", 0));
      const pc = Number(mcField(data, "phase_c_v", 0));
      phaseVal.textContent = phaseValid
        ? `${pa.toFixed(3)} / ${pb.toFixed(3)} / ${pc.toFixed(3)} V${cVirtual ? " (C virt)" : ""}`
        : "--";
    }

    idRefVal.textContent = typeof data.id_ref === "number" ? `${data.id_ref.toFixed(2)} А` : "--";

    if (micSaveVal) {
      if (typeof data.mic_saving_pct === "number") {
        const micActive = Number(data.mic_active || 0) === 1;
        micSaveVal.textContent = `${micActive ? "ON" : "OFF"} ${data.mic_saving_pct.toFixed(1)} %`;
      } else {
        micSaveVal.textContent = "--";
      }
    }

    if (typeof data.pfc === "number") pfcOn = Number(data.pfc) === 1;
    const basicStartReady =
      String(data.state || "") === "SAFE" &&
      Number(data.pwm || 0) === 0 &&
      Number(data.estop || 0) === 0 &&
      Number(mcField(data, "fault", 0)) === 0 &&
      Number(mcField(data, "bad", 0)) === 0 &&
      Number(mcField(data, "bad_cnt", 0)) === 0;
    const standaloneHv = Number(data.hmi_hv_enabled || 0) === 1;
    startBtn.disabled = startBusy || profileBusy || !basicStartReady || (standaloneHv && !hvArmed) ||
      (boundedAir56 && (!air56Request || !standaloneHv || !hvArmed));
    showStartNotice(data, standaloneHv);
    renderOverview(data);

    let brakeDuty = typeof data.brake_duty === "number" ? data.brake_duty : 0;
    if (!brakeDragging && brakeSlider) {
      brakeSlider.value = clamp01(brakeDuty).toFixed(2);
      updateBrakeReadout(brakeDuty);
    }
    setIoButtons();
    if (ioVal) {
      ioVal.textContent =
        `PFC ${pfcOn ? "ON" : "OFF"} / BRK ${(brakeDuty * 100).toFixed(0)}%`;
    }

    const fanDuty = typeof data.fan_duty === "number" ? data.fan_duty : 0;
    if (!fanDragging && fanSlider) {
      fanSlider.value = clamp01(fanDuty).toFixed(2);
      updateFanReadout(fanDuty);
    }
    if (fanVal) {
      const mcFanDuty = Number(mcField(data, "fan_duty", fanDuty));
      const fanRpm = Number(mcField(data, "fan_rpm", 0));
      fanVal.textContent = `${(mcFanDuty * 100).toFixed(0)}% / ${fanRpm.toFixed(0)} rpm`;
    }

    if (encVal) {
      const encOk = Number(data.enc_ok || 0) === 1;
      const encRaw = typeof data.enc_raw === "number" ? data.enc_raw : 0;
      const encDeg = typeof data.enc_deg === "number" ? data.enc_deg : 0;
      const encRpm = typeof data.enc_rpm === "number" ? data.enc_rpm : null;
      let text = encOk ? `${encDeg.toFixed(1)} deg (${encRaw})` : `-- (${encRaw})`;
      if (measured) {
        text += ` / ${encRpm.toFixed(1)} rpm`;
      }
      if (data.enc_source === "disabled" || data.enc_enabled === 0) {
        text = "Энкодер отключён";
      } else if (data.enc_source === "uno_q_i2c2" && !encOk) {
        const sensorStatus = Number(data.enc_status || 0);
        text = Number(data.enc_bus_ok) !== 1 ? "AS5600: нет связи"
          : !(sensorStatus & 0x20) ? "AS5600: нет магнита"
          : sensorStatus & 0x10 ? "AS5600: слабое поле"
          : sensorStatus & 0x08 ? "AS5600: сильное поле"
          : "AS5600: угол недостоверен";
      }
      encVal.textContent = text;
    }

    const ts = new Date(data.ts);
    lastUpdate.textContent = `Обновлено ${ts.toLocaleTimeString("ru-RU")}`;
  } catch (err) {
    if (epoch !== statusEpoch) return;
    air56Request = null;
    uiSessionActive = false;
    if (clearHistory) clearHistory.disabled = true;
    presetButtons.forEach(btn => { btn.disabled = true; });
    modeButtons.forEach(btn => { btn.disabled = true; });
    setConnection(false);
    speedVal.textContent = "Нет данных";
    if (encVal) encVal.textContent = "Нет данных";
    setSystemStatus(null);
    startBtn.disabled = true;
    setIoButtons();
    showStartNotice(null);
    renderOverview(null);
    if (hvArmStatus) hvArmStatus.textContent = "Нет свежего статуса";
    if (hvArmTimer) hvArmTimer.textContent = "—";
    lastUpdate.textContent = "Нет связи";
  }
}

setModeUI("VF");
setFreqUI(10.0);
setConnection(false);
setEstopButton(false);
startBtn.disabled = true;
setIoButtons();
if (brakeSlider) updateBrakeReadout(brakeSlider.value);
if (fanSlider) updateFanReadout(fanSlider.value);

refreshStatus();
setInterval(refreshStatus, 1000);
sendOperatorHeartbeat();
setInterval(sendOperatorHeartbeat, 1000);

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
