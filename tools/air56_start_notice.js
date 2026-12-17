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
    } else if (!standaloneHv || !hvArmed) reason = "Нет действующего разрешения на пуск.";
    else reason = "Контроллер не подтвердил готовность.";
  }
  const message = reason ? "Пуск заблокирован. " + reason : "";
  if (note.textContent !== message) note.textContent = message;
  note.hidden = !message;
}
