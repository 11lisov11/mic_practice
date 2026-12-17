"""Build the compact 1603/1604 operator screen offline. Keep the service image intact."""
import json
import re
from collections import Counter
from pathlib import Path

from air56_hmi_transaction import hashes, require, snapshot
from prepare_air56_start_notice import OUT as NOTICE, prepare as prepare_notice
from prepare_air56_vf_shadow import once
from research_suite.simplify_ui import extract

OUT = NOTICE.with_name("air56_compact_pc")
TOOLS = Path(__file__).parent


def compact_html(source):
    head, body = source.split('<main class="shell">')
    body, tail = body.split("</main>")
    body, hero = extract(body, '<header class="hero">', 'header')
    hero, state = extract(hero, '<div class="status-chip status-mode"')
    _, link = extract(hero, '<div class="status-chip"')
    body, buttons = extract(body, '<div class="button-row">')
    body, emergency = extract(body, '<div class="estop-block">')
    body, notice = extract(body, '<p class="hv-arm-note" id="startNotice"', 'p')
    body, access = extract(body, '<div class="access-block"')
    body, mode = extract(body, '<div class="mode-row">')
    mode = once(mode, 'data-mode="VF">VF', 'data-mode="VF">V/f')
    body, frequency = extract(body, '<div class="freq-block">')
    body, io = extract(body, '<div class="io-block">')
    body, hv = extract(body, '<div class="hv-arm-block"')
    hv, calibration = extract(hv, '<div class="vbus-capture-block">')
    hv, switch = extract(hv, '<div class="arm-profile-toggle"')
    hv, hv_head = extract(hv, '<div class="hv-arm-head">')
    hv_head = once(hv_head, '<div class="hv-arm-head">', '<div class="hv-arm-head" id="powerState" hidden>')
    hv = once(hv, '<input', '''<details class="power-config">
            <summary>Профиль питания и калибровка</summary>
            ''' + switch + calibration + '''
          </details>
          <input''')
    hv = once(hv, '          <input\n            id="hvArmConfirm"', '''          <label class="hv-choice" id="hvChoice" hidden>
            <input id="hvConsent" type="checkbox" autocomplete="off" disabled />
            <span>Подтверждаю разрешение HV <strong id="hvPhrase"></strong></span>
          </label>
          <input hidden
            id="hvArmConfirm"''')
    hv = once(hv, 'id="hvArmBtn"', 'id="hvArmBtn" disabled')
    body, status = extract(body, '<div class="panel status">')
    status, updated = extract(status, '<div class="status-footer">')
    status = once(status, "<h2>Статус</h2>", "")
    _, logs = extract(body, '<section class="panel logs">', 'section')
    content = f"""
    <header class="hero"><h1>АИР56Б2</h1>{link}</header>
    <section class="panel controls" aria-label="Двигатель">
      <div class="overview">
        <div><span class="label">Задание</span><strong id="targetHz">—</strong></div>
        {state}
      </div>
      <p id="trialInfo">Нет данных</p>
      {mode}
      {buttons}
      {emergency}
      {notice}
      {hv_head}
    </section>
    <details class="panel options">
      <summary>Настройки и диагностика</summary>
      {access}
      {frequency}
      {hv}
      <details class="service"><summary>Сервисные выходы</summary>{io}</details>
      <details class="service"><summary>Телеметрия и журнал</summary>{status}{logs}</details>
    </details>
    {updated}
"""
    result = head + '<main class="shell compact">' + content + '</main>' + tail
    ids = lambda text: Counter(re.findall(r'\bid="([^"]+)"', text))
    require(ids(result) == ids(source) + Counter(["targetHz", "trialInfo", "powerState",
                                                 "hvChoice", "hvConsent", "hvPhrase"]), "Control IDs")
    return result


def prepare(folder=OUT):
    original = prepare_notice()
    files = snapshot(NOTICE / "web_hmi")
    require(original == hashes(files), "Start notice source")
    files["static/index.html"] = compact_html(files["static/index.html"].decode().replace("\r\n", "\n")).encode()
    files["static/style.css"] += b"\n" + (TOOLS / "air56_compact.css").read_bytes()
    js = files["static/app.js"].decode().replace("\r\n", "\n")
    js = once(js, 'if (hvArmBtn) {\n  hvArmBtn.addEventListener("click", async () => {',
              (TOOLS / "air56_hv_choice.js").read_text(encoding="utf-8") +
              '\nif (hvArmBtn) {\n  hvArmBtn.addEventListener("click", async () => {')
    js = once(js, '''    const confirm = hvArmConfirm ? hvArmConfirm.value.trim().toUpperCase() : "";
    const result = await apiHvArm(action, confirm);
    if (result.ok && hvArmConfirm) hvArmConfirm.value = "";
    await refreshStatus();''', '''    if (hvArmBtn.disabled || (action === "arm" && consentPending)) return;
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
    }''')
    js = once(js, 'reason = "Нет действующего разрешения на пуск.";',
              'reason = "Нет разрешения " + (data.hmi_arm_profile === "lv" ? "LV." : "HV.");')
    for marker, call in (("    showStartNotice(data, standaloneHv);", "    renderOverview(data);"),
                         ("    showStartNotice(null);", "    renderOverview(null);")):
        js = once(js, marker, marker + "\n" + call)
    files["static/app.js"] = js.encode() + b"\n" + (TOOLS / "air56_compact.js").read_bytes()
    for name, body in files.items():
        dest = folder / "web_hmi" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        require(not dest.is_symlink() and dest.resolve().is_relative_to(folder.resolve()), name)
        dest.write_bytes(body)
    return hashes(files)


if __name__ == "__main__":
    print(json.dumps(prepare(), indent=2))
