/* Included after air56_break_ready() in mc_tasks.c. Single gate for all
 * R3_2 output enable sites, including the optional SDK callbacks. */
static bool AIR56_OutputReady(void)
{
    return !Mci[M1].CurrentFaults && !Mci[M1].PastFaults &&
           !PWM_Handle_M1._Super.driverProtectionFlag &&
           !PWM_Handle_M1._Super.OverCurrentFlag &&
           !PWM_Handle_M1._Super.OverVoltageFlag &&
           air56_break_ready() && !(TIM1->SR & TIM_SR_B2IF);
}

bool AIR56_EnableOutputs(TIM_TypeDef *tim)
{
    /* Serialize with the ADC and update handlers. Hardware Break stays active.
     * BIF can arrive while interrupts are masked, so check both sides of MOE.
     * This is not a hardware-atomic test-and-set. */
    const uint32_t mask = __get_PRIMASK();
    __disable_irq();
    bool ok = tim == TIM1 && AIR56_OutputReady();
    if (ok)
    {
        /* OSSI is already set in MX_TIM1_Init. Keep it in the same write. */
        SET_BIT(TIM1->BDTR, TIM_BDTR_OSSI | TIM_BDTR_MOE);
        __DSB();
        ok = AIR56_OutputReady() && LL_TIM_IsEnabledAllOutputs(TIM1);
    }
    if (!ok)
    {
        LL_TIM_DisableAllOutputs(TIM1);
        if (!Mci[M1].CurrentFaults && !Mci[M1].PastFaults)
        {
            const bool driver = (TIM1->SR & TIM_SR_BIF) || PWM_Handle_M1._Super.driverProtectionFlag;
            MCI_FaultProcessing(&Mci[M1], driver ? MC_DP_FAULT : MC_SW_ERROR, 0U);
        }
    }
    __set_PRIMASK(mask);
    return ok;
}

