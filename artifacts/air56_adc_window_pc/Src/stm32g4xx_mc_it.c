
/**
  ******************************************************************************
  * @file    stm32g4xx_mc_it.c
  * @author  Motor Control SDK Team, ST Microelectronics
  * @brief   Main Interrupt Service Routines.
  *          This file provides exceptions handler and peripherals interrupt
  *          service routine related to Motor Control for the STM32G4 Family.
  ******************************************************************************
  * @attention
  *
  * <h2><center>&copy; Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.</center></h2>
  *
  * This software component is licensed by ST under Ultimate Liberty license
  * SLA0044, the "License"; You may not use this file except in compliance with
  * the License. You may obtain a copy of the License at:
  *                             www.st.com/SLA0044
  *
  ******************************************************************************
  * @ingroup STM32G4xx_IRQ_Handlers
  */

/* Includes ------------------------------------------------------------------*/
#include "mc_config.h"
#include "mc_type.h"
#include "mc_tasks.h"
#include "parameters_conversion.h"
#include "motorcontrol.h"

#include "stm32g4xx_ll_exti.h"
#include "stm32g4xx_hal.h"
#include "stm32g4xx.h"
#include "mcp_config.h"
#include "air56_adc_pair.h"
#include "air56_st_lso_limits.h"

#include "air56_off_dwt_irq.h"
/* USER CODE BEGIN Includes */

/* USER CODE END Includes */

/** @addtogroup MCSDK
  * @{
  */

/** @addtogroup STM32G4xx_IRQ_Handlers STM32G4xx IRQ Handlers
  * @{
  */

/* USER CODE BEGIN PRIVATE */

/* Private typedef -----------------------------------------------------------*/
/* Private define ------------------------------------------------------------*/
#define SYSTICK_DIVIDER (SYS_TICK_FREQUENCY/1000)
/* Private macro -------------------------------------------------------------*/
/* Private variables ---------------------------------------------------------*/
/* Private function prototypes -----------------------------------------------*/
/* Private functions ---------------------------------------------------------*/

/* USER CODE END PRIVATE */

/* Public prototypes of IRQ handlers called from assembly code ---------------*/
/* Only the injected handler claims a frame. TIM1 can abort it but
 * cannot enqueue a new pair until the current frame has retired. */
extern void AIR56_PinRead(unsigned apex);
volatile bool air56_adc_frame_busy;
volatile bool air56_adc_frame_aborted;
void ADC1_2_IRQHandler(void);
void TIMx_UP_M1_IRQHandler(void);
void TIMx_BRK_M1_IRQHandler(void);
extern void AIR56_TimelineObserveBreak(uint32_t sr);

void USART_IRQHandler(void);
void HardFault_Handler(void);
void SysTick_Handler(void);
void EXTI15_10_IRQHandler (void);

#if defined (CCMRAM)
#if defined (__ICCARM__)
#pragma location = ".ccmram"
#elif defined (__CC_ARM) || defined(__GNUC__)
__attribute__((section (".ccmram")))
#endif
#endif
/**
  * @brief  This function handles ADC1/ADC2 interrupt request.
  * @param  None
  */
void ADC1_2_IRQHandler(void)
{
  /* USER CODE BEGIN ADC1_2_IRQn 0 */

  /* USER CODE END ADC1_2_IRQn 0 */

#if !defined(ACIM_VF)
  const uint32_t began = DWT->CYCCNT;
  if (!(ADC1->ISR & AIR56_ADC_PAIR_FLAGS)) { return; }
  uint32_t status1, status2;
  const bool complete = AIR56_AwaitAdcs(ADC1, ADC2, began, &status1, &status2);
  const uint32_t mask = __get_PRIMASK();
  __disable_irq();
  /* A higher priority TIM1 update may already have rejected this epoch. */
  const uint32_t now1 = ADC1->ISR, now2 = ADC2->ISR;
  const bool still_ready = (now1 & now2 & ADC_ISR_JEOS) != 0U &&
      !((now1 | now2) & ADC_ISR_JQOVF) && !LL_TIM_IsActiveFlag_UPDATE(TIM1);
  air56_adc_frame_aborted = false;
  air56_adc_frame_busy = complete && still_ready;
  ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
  ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
  __set_PRIMASK(mask);
  if (!(complete && still_ready))
  {
    AIR56_AdcPairFault(status1, status2, 1U);
    return;
  }
  if (!air56_adc_frame_aborted) { AIR56_PinRead(1U); }
  if (!air56_adc_frame_aborted) { TSK_HighFrequencyTask(); }
  const bool aborted = air56_adc_frame_aborted;
  air56_adc_frame_busy = false;
  if (!aborted && DWT->CYCCNT - began > AIR56_LSO_FAST_CYCLES)
  {
    AIR56_AdcPairFault(status1, status2, 3U);
  }

 /* USER CODE BEGIN HighFreq */
#endif
 /* USER CODE END HighFreq  */

 /* USER CODE BEGIN ADC1_2_IRQn 1 */

 /* USER CODE END ADC1_2_IRQn 1 */
}

#if defined (CCMRAM)
#if defined (__ICCARM__)
#pragma location = ".ccmram"
#elif defined (__CC_ARM) || defined(__GNUC__)
__attribute__((section (".ccmram")))
#endif
#endif
/**
  * @brief  This function handles first motor TIMx Update interrupt request.
  * @param  None
  */
void TIMx_UP_M1_IRQHandler(void)
{
 /* USER CODE BEGIN TIMx_UP_M1_IRQn 0 */

 /* USER CODE END  TIMx_UP_M1_IRQn 0 */

    LL_TIM_ClearFlag_UPDATE(TIM1);
#if !defined(ACIM_VF)
    extern void AIR56_LsoWatchAdc(void);
    AIR56_LsoWatchAdc();
    const uint32_t status1 = ADC1->ISR, status2 = ADC2->ISR;
    /* A claimed frame remains live even after its JEOS flags are clear. */
    if (air56_adc_frame_busy)
    {
        air56_adc_frame_aborted = true;
        (void)AIR56_AdcPairFault(status1, status2, 2U);
        return;
    }
    /* Reject pending contexts on either converter before the SDK handler.
     * The SDK wait only checks ADC1 and has no deadline. */
    if (ADC1->JSQR || ADC2->JSQR)
    {
        (void)AIR56_AdcPairFault(status1, status2, 2U);
        return;
    }
    if ((status1 | status2) & AIR56_ADC_PAIR_FLAGS)
    {
        const bool stopped = AIR56_AdcPairFault(status1, status2, 2U);
        ADC1->ISR = AIR56_ADC_PAIR_CLEAR;
        ADC2->ISR = AIR56_ADC_PAIR_CLEAR;
        if (stopped) { return; }
    }
    R3_2_TIMx_UP_IRQHandler(&PWM_Handle_M1);
    AIR56_PinRead(0U);

 /* USER CODE BEGIN TIMx_UP_M1_IRQn 1 */
#else // V/f conytol is actived
   TSK_HighFrequencyTask();
#endif
 /* USER CODE END  TIMx_UP_M1_IRQn 1 */
}

void TIMx_BRK_M1_IRQHandler(void)
{
  /* USER CODE BEGIN TIMx_BRK_M1_IRQn 0 */

  /* USER CODE END TIMx_BRK_M1_IRQn 0 */
  if (LL_TIM_IsActiveFlag_BRK(TIM1))
  {
    AIR56_TimelineObserveBreak(TIM1->SR);
    MCI_FaultProcessing(&Mci[M1], MC_DP_FAULT, 0U);
    LL_TIM_ClearFlag_BRK(TIM1);
    PWMC_DP_Handler(&PWM_Handle_M1._Super);
  }
  if (LL_TIM_IsActiveFlag_BRK2(TIM1))
  {
    MCI_FaultProcessing(&Mci[M1], MC_OVER_VOLT, 0U);
    LL_TIM_ClearFlag_BRK2(TIM1);
    PWMC_OVP_Handler(&PWM_Handle_M1._Super, TIM1);
  }
  /* A Break is not a scheduler tick. Leave the state machine and
   * transport to SysTick. No start transition may run from this ISR. */

  /* USER CODE BEGIN TIMx_BRK_M1_IRQn 1 */

  /* USER CODE END TIMx_BRK_M1_IRQn 1 */
}

/* This section is present only when serial communication is used */
/**
  * @brief  This function handles USART interrupt request.
  * @param  None
  */
void USART2_IRQHandler(void)
{
  /* USER CODE BEGIN USART2_IRQHandler 0 */

  /* USER CODE END USART2_IRQHandler 0 */
  if (0U == LL_USART_IsActiveFlag_TC(USARTA))
  {
    /* Nothing to do */
  }
  else
  {
    /* Disable the DMA channel to prepare the next chunck of data*/
    LL_DMA_DisableChannel(DMA_TX_A, DMACH_TX_A);
    LL_USART_ClearFlag_TC(USARTA);
    /* Data Sent by UART*/
    /* Need to free the buffer, and to check pending transfer*/
    ASPEP_HWDataTransmittedIT(&aspepOverUartA);
  }

  /* USER CODE BEGIN USART2_IRQHandler 1 */

  /* USER CODE END USART2_IRQHandler 1 */
}

/**
  * @brief  This function handles Hard Fault exception.
  * @param  None
  */
void HardFault_Handler(void)
{
 /* USER CODE BEGIN HardFault_IRQn 0 */

 /* USER CODE END HardFault_IRQn 0 */
  TSK_HardwareFaultTask();

  /* Go to infinite loop when Hard Fault exception occurs */
  while (1)
  {
  }
 /* USER CODE BEGIN HardFault_IRQn 1 */

 /* USER CODE END HardFault_IRQn 1 */
}

void SysTick_Handler(void)
{
  const bool profiling = air56_dwt_irq_active;
  const uint32_t entered = profiling ? DWT->CYCCNT : 0U;

#ifdef MC_HAL_IS_USED
static uint8_t SystickDividerCounter = SYSTICK_DIVIDER;
  /* USER CODE BEGIN SysTick_IRQn 0 */

  /* USER CODE END SysTick_IRQn 0 */
  if (SystickDividerCounter == SYSTICK_DIVIDER)
  {
    HAL_IncTick();
    HAL_SYSTICK_IRQHandler();
    SystickDividerCounter = 0;
  }
  SystickDividerCounter ++;
#endif /* MC_HAL_IS_USED */

  /* USER CODE BEGIN SysTick_IRQn 1 */
  /* USER CODE END SysTick_IRQn 1 */
    MC_RunMotorControlTasks();

  if (profiling) { air56_dwt_systick_cycles += DWT->CYCCNT - entered; }
  /* USER CODE BEGIN SysTick_IRQn 2 */
  /* USER CODE END SysTick_IRQn 2 */
}

/**
  * @brief  This function handles Button IRQ on PIN PC13.
  */
void EXTI15_10_IRQHandler (void)
{
	/* USER CODE BEGIN START_STOP_BTN */
  if ( LL_EXTI_ReadFlag_0_31(LL_EXTI_LINE_13) )
  {
    LL_EXTI_ClearFlag_0_31 (LL_EXTI_LINE_13);
    UI_HandleStartStopButton_cb ();
  }

}

/* USER CODE BEGIN 1 */

/* USER CODE END 1 */

/**
  * @}
  */

/**
  * @}
  */
/******************* (C) COPYRIGHT 2026 STMicroelectronics *****END OF FILE****/
