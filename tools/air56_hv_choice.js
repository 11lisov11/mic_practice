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
