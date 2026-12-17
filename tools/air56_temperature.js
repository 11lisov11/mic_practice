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
      return show("Датчик не подтверждён · PC2 ≈ " + volts + " В",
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
