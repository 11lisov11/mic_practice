"""Build the offline AIR56B2 LSO no-load commissioning candidate."""
import json
import shutil
import subprocess
from pathlib import Path

from build_multi_native import IDE
from prepare_air56_start_clamp import OUT as BASE, NEW as OLD
from prepare_air56_start_pairs import replace, digest
from verify_air56_st_lso_reference import NAME, BIN

OUT = BASE.with_name("air56_torque_observer")
NEW = (2026112341, 2026112342)
LSO = Path("MCSDK_v6.4.2-Full/MotorControl/MCSDK/MCLibACIM/Any/Src/acim_lso_foc.c")


def prepare():
    saved = json.loads((BASE/"verification.json").read_text())
    for name, checksum in saved["images_sha256"].items():
        assert digest(BASE/"image"/name) == checksum
    if not OUT.exists():
        shutil.copytree(BASE, OUT, ignore=shutil.ignore_patterns(
            "Debug","Release","build","pc_workspace","image","*.log","verification.json",
            "rotor_guard_replay.json","__pycache__"))
    motor = json.loads((BASE/"AIR56B2_profile.json").read_text())["motor"]
    lso = (BASE/LSO).read_text(encoding="utf8")
    lso = replace(lso, "  pHandle->observerK3 =", """  /* Current innovation settles over eight ADC periods. */
  pHandle->observerK1 += TF_REGULATION_RATE / 8.0f;
  pHandle->observerK3 =""")
    lso = replace(lso, "void ACIM_LSO_CalcAngleVoltage(ACIM_LSO_Handle_t *pHandle, qd_t applied)",
                  "static void AIR56_LsoStep(ACIM_LSO_Handle_t *pHandle, qd_t applied, bool predict_torque)")
    target = "  pHandle->fRotorElSpeed_obs_rads = PI_Float_Calc(pHandle->fPI, fSpeedEstError);"
    lso = replace(lso, target, f"""  /* Mechanical prediction for the commissioned no-load motor. Iq is measured
   * in the rotor-flux frame. Speed reference is not an observer input. */
  if (predict_torque)
  {{
    const float inertia = {motor["inertia"]/1e6:.10g}f, friction = {motor["friction"]/1e6:.10g}f;
    const float accel = (1.5f * POLE_PAIR_NUM * POLE_PAIR_NUM * (LM * LM / LR) *
        fFlux_qdr_obs.fS_Component2 * Iqdmeas_A.fS_Component1 -
        friction * fRotorElSpeed_obs_rads) / inertia;
    pHandle->fPI->fIntegralTerm += accel * pHandle->fCalcAngleExecTime_s;
  }}
""" + target)
    lso = replace(lso,"void ACIM_LSO_CalcAngle(ACIM_LSO_Handle_t *pHandle)", """void ACIM_LSO_CalcAngleVoltage(ACIM_LSO_Handle_t *pHandle, qd_t applied)
{
  AIR56_LsoStep(pHandle, applied, true);
}

void ACIM_LSO_CalcAngle(ACIM_LSO_Handle_t *pHandle)""")
    lso = replace(lso,"ACIM_LSO_CalcAngleVoltage(pHandle, pHandle->pFOCVars->Vqd);",
                  "AIR56_LsoStep(pHandle, pHandle->pFOCVars->Vqd, false);")
    config = (BASE/"Src/mc_config.c").read_text(encoding="utf8")
    config = replace(config,".fDefKpGain = LSO_KP,", ".fDefKpGain = LSO_KP / 4.0f,")
    config = replace(config,".fDefKiGain = LSO_KI,", ".fDefKiGain = LSO_KI / 16.0f,")
    source = (BASE/"Src/mc_tasks.c").read_text(encoding="utf8")
    guard = Path(__file__).with_name("air56_reactive_guard.inc").read_text()
    source = replace(source,"static bool AIR56_FieldReady(void)", guard+"\nstatic bool AIR56_FieldReady(void)")
    source = replace(source, "else if (air56_flux_checks >= AIR56_FLUX_TIMEOUT_STEPS)",
                     """else if (air56_flux_checks >= AIR56_FLUX_TIMEOUT_STEPS ||
                     (!air56_step_window.response_tick &&
                      air56_clamp_diag.clamped >= 2U * AIR56_RESPONSE_TICKS))""")
    source = replace(source,"  if (air56_field_check(&air56_run_field",
                     "  if (air56_reactive_trip) { fault = air56_reactive_fault; }\n  else if (air56_field_check(&air56_run_field")
    source = replace(source, "              air56_flux_checks = 0;",
                     "              air56_reactive_trip = false;\n              memset(&air56_reactive, 0, sizeof(air56_reactive));\n              air56_flux_checks = 0;")
    source = replace(source,"            /* USER CODE BEGIN MediumFrequencyTask M1 2 */",
                     "            AIR56_CheckReactivePower();\n            /* USER CODE BEGIN MediumFrequencyTask M1 2 */")
    files = {LSO:lso, Path("Src/mc_config.c"):config, Path("Src/mc_tasks.c"):source}
    for name in ("Inc/air56_lso_uno.inc","web_hmi/server.py","UNOQ_MOTOR/UNOQ_MOTOR.ino"):
        files[Path(name)] = (BASE/name).read_text(encoding="utf8")
    for path, content in files.items():
        for old,new in zip(OLD,NEW):
            content = content.replace(str(old),str(new))
        (OUT/path).write_text(content, encoding="utf8")


def build():
    project = OUT/"STM32CubeIDE"
    args = [str(IDE/"stm32cubeidec.exe"), "-nosplash", "-application",
            "org.eclipse.cdt.managedbuilder.core.headlessbuild","-data",str(OUT/"pc_workspace")]
    if not (project/"Debug").exists():
        args += ["-import",str(project)]
    with (OUT/"build_nucleo.log").open("w") as log:
        subprocess.run(args+["-build",NAME+"/Debug"], stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
    assert "Build Finished. 0 errors" in (OUT/"build_nucleo.log").read_text(errors="replace")
    image = OUT/"image"
    image.mkdir(exist_ok=True)
    elf = image/(NAME+".elf")
    shutil.copyfile(project/"Debug"/elf.name,elf)
    for fmt,ext in (("binary",".bin"),("ihex",".hex")):
        subprocess.run([str(BIN/"arm-none-eabi-objcopy.exe"),"-O",fmt,elf,elf.with_suffix(ext)],check=True)


if __name__ == "__main__":
    prepare()
    build()
