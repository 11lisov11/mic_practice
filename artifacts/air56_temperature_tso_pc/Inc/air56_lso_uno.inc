/* Included by mc_tasks.c: use its scheduler and MCSDK motor handle. */
#include "uart_v3_transport.h"
#include "sd_live_status.h"

enum {
    AIR56_UNO_BUILD = 2026121610U,
    AIR56_UNO_RING = 512U,
    AIR56_UNO_MASK = AIR56_UNO_RING - 1U,
    AIR56_UNO_RING_DEADLINE = 680000U,
    AIR56_PROFILE_ID = 0x5F6C4A02U,
    AIR56_SOFTSTART_MS = 3500U
};

static UART_HandleTypeDef air56_uart;
static uint8_t air56_uart_ring[AIR56_UNO_RING];
static uint8_t air56_uart_reply[3U * UV3_FRAME];
static uv3_rx air56_rx;
static uint16_t air56_uart_tail, air56_good, air56_bad;
static uint32_t air56_uart_poll_cycles, air56_bus_since;
static bool air56_bus_stable, air56_bus_timing, air56_start_context;
static bool air56_off_seen, air56_clear_seen, air56_estopped, air56_uart_polled;
static uint16_t air56_page;

static void air56_uput(uint8_t *p, uint32_t v, unsigned n);
#include "air56_uart_startup.inc"

bool AIR56_UnoOwnsStart(void) { return air56_start_context; }

void AIR56_UnoInit(void)
{
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_USART1_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
    GPIO_InitTypeDef pins = {
        .Pin = GPIO_PIN_6 | GPIO_PIN_7, .Mode = GPIO_MODE_AF_PP,
        .Pull = GPIO_PULLUP, .Speed = GPIO_SPEED_FREQ_LOW, .Alternate = GPIO_AF7_USART1
    };
    HAL_GPIO_Init(GPIOB, &pins);
    air56_uart.Instance = USART1;
    air56_uart.Init = (UART_InitTypeDef){
        .BaudRate = 921600, .WordLength = UART_WORDLENGTH_8B, .StopBits = UART_STOPBITS_1,
        .Parity = UART_PARITY_NONE, .Mode = UART_MODE_TX_RX, .HwFlowCtl = UART_HWCONTROL_NONE,
        .OverSampling = UART_OVERSAMPLING_16, .OneBitSampling = UART_ONE_BIT_SAMPLE_DISABLE,
        .ClockPrescaler = UART_PRESCALER_DIV1
    };
    if (HAL_UART_Init(&air56_uart) != HAL_OK || HAL_UARTEx_EnableFifoMode(&air56_uart) != HAL_OK)
    {
        Error_Handler();
    }
    uv3_init(&air56_rx, false);
    DMA1_Channel1->CCR = 0;
    DMA1_Channel2->CCR = 0;
    DMA1->IFCR = 0xFFU;
    DMAMUX1_Channel0->CCR = DMA_REQUEST_USART1_TX;
    DMAMUX1_Channel1->CCR = DMA_REQUEST_USART1_RX;
    DMA1_Channel1->CPAR = (uint32_t)(uintptr_t)&USART1->TDR;
    DMA1_Channel1->CMAR = (uint32_t)(uintptr_t)air56_uart_reply;
    DMA1_Channel2->CPAR = (uint32_t)(uintptr_t)&USART1->RDR;
    DMA1_Channel2->CMAR = (uint32_t)(uintptr_t)air56_uart_ring;
    DMA1_Channel2->CNDTR = AIR56_UNO_RING;
    DMA1_Channel2->CCR = DMA_CCR_MINC | DMA_CCR_CIRC | DMA_CCR_EN;
    USART1->ICR = USART_ICR_ORECF | USART_ICR_NECF | USART_ICR_FECF | USART_ICR_PECF;
    USART1->CR3 |= USART_CR3_DMAR | USART_CR3_DMAT;
    air56_uart_poll_cycles = DWT->CYCCNT;
}

static bool air56_break_config(void)
{
    const uint32_t limits = TIM1->BDTR;
    return (limits & (TIM_BDTR_BKE | TIM_BDTR_BKF | TIM_BDTR_AOE | TIM_BDTR_BKP)) ==
               (TIM_BDTR_BKE | TIM_BDTR_BKP | (9U << TIM_BDTR_BKF_Pos)) &&
           (TIM1->AF1 & (TIM1_AF1_BKINE | TIM1_AF1_BKINP)) ==
               (TIM1_AF1_BKINE | TIM1_AF1_BKINP);
}

static bool air56_break_ready(void)
{
    return air56_break_config() && (GPIOA->IDR & GPIO_PIN_6) &&
           (TIM1->DIER & TIM_DIER_BIE) && !(TIM1->SR & TIM_SR_BIF);
}

#include "air56_start_guard.inc"

static void air56_uput(uint8_t *p, uint32_t v, unsigned n)
{
    for (unsigned i = 0; i < n; ++i) { p[i] = (uint8_t)(v >> (8U * i)); }
}

static uint32_t air56_frequency(const uint8_t *p)
{
    return (uint32_t)p[6] | (uint32_t)p[7] << 8 |
           (uint32_t)p[8] << 16 | (uint32_t)p[9] << 24;
}

/* The completed capture survives ACK and is overwritten only by an accepted new START. */
static bool air56_archived;
static uint32_t air56_drive_cookie, air56_receipt;
static uint32_t air56_exported[10];
enum air56_page_type { PAGE_NONE, PAGE_PIN_EVIDENCE, PAGE_TIM1_DIAG, PAGE_TL_EVENT, PAGE_TL_LAST, PAGE_TL_PREVIOUS, PAGE_TL_BREAK_ENTRY, PAGE_TL_EDGES, PAGE_V_PROBE, PAGE_UW_PROBE, PAGE_HISTORY, PAGE_CURRENT, PAGE_TRIP, PAGE_START, PAGE_GATE, PAGE_LEASE, PAGE_SHADOW, PAGE_Q, PAGE_CLAMP, PAGE_PAIRS, PAGE_AXIS, PAGE_AVERAGE, PAGE_ADC_PAIR, PAGE_STEP, PAGE_FLUX, PAGE_START_Q, PAGE_FIELD };
static enum air56_page_type air56_page_kind(uint16_t number)
{
    if (AIR56_Tim1Page(number) >= 0) return PAGE_TIM1_DIAG;
    if (air56_timeline_event_page.magic == AIR56_TIMELINE_EVENT_MAGIC &&
        air56_timeline_event_page.epoch == air56_lso_trace.start_ms) {
        if (number == AIR56_TIMELINE_EVENT) return PAGE_TL_EVENT;
        if (number == AIR56_SD_EDGES_PAGE &&
            air56_timeline_edges.magic == AIR56_SD_EDGES_MAGIC &&
            air56_timeline_edges.epoch == air56_lso_trace.start_ms) return PAGE_TL_EDGES;
        if (number == AIR56_BREAK_ENTRY_PAGE &&
            air56_timeline_break_entry.magic == AIR56_BREAK_ENTRY_MAGIC &&
            air56_timeline_break_entry.epoch == air56_lso_trace.start_ms) return PAGE_TL_BREAK_ENTRY;
        if (number == AIR56_TIMELINE_LAST && air56_timeline_last.magic) return PAGE_TL_LAST;
        if (number == AIR56_TIMELINE_PREVIOUS && air56_timeline_previous.magic) return PAGE_TL_PREVIOUS;
    }
    if (number == AIR56_UW_PROBE_PAGE && air56_uw_probe.magic == AIR56_UW_PROBE_MAGIC &&
        air56_uw_probe.start_ms == air56_lso_trace.start_ms) return PAGE_UW_PROBE;
    if (number == AIR56_V_PROBE_PAGE && air56_v_probe.magic == AIR56_V_PROBE_MAGIC &&
        air56_v_probe.start_ms == air56_lso_trace.start_ms) return PAGE_V_PROBE;
    const bool captured_break = air56_timeline_event_page.magic == AIR56_TIMELINE_EVENT_MAGIC &&
        air56_timeline_event_page.epoch == air56_lso_trace.start_ms &&
        (air56_timeline_event_page.flags & AIR56_TL_BREAK);
    if ((air56_trip_saved || captured_break) && number >= AIR56_HISTORY_FIRST_PAGE &&
        number - AIR56_HISTORY_FIRST_PAGE < AIR56_HistoryCount()) return PAGE_HISTORY;
    if (number == 292U && air56_lso_trace.reason == AIR56_END_LINK &&
        air56_lease_record.epoch == air56_lso_trace.start_ms) return PAGE_LEASE;
    if (number == 291U && air56_shadow_gate.samples && air56_shadow_gate.epoch == air56_lso_trace.start_ms) return PAGE_GATE;
    if (air56_trip_saved && (number == 257U || number == 258U)) return PAGE_TRIP;
    if (air56_start_record.magic == AIR56_START_RECORD_MAGIC &&
                            (number == 259U || number == 260U)) return PAGE_START;
    if (number >= 274U && number < 290U &&
        (unsigned)(number - 274U) < air56_shadow.count &&
        air56_shadow.epoch_ms == air56_lso_trace.start_ms) return PAGE_SHADOW;
    if (number == 273U &&
        air56_q_diag.magic == 0x31425153U && air56_q_diag.start_ms == air56_lso_trace.start_ms) return PAGE_Q;
    if (number == 272U &&
        air56_clamp_diag.magic == 0x31504D43U && air56_clamp_diag.start_ms == air56_lso_trace.start_ms) return PAGE_CLAMP;
    if (number == 271U &&
        air56_pair_diag.magic == AIR56_START_PAIRS_MAGIC && air56_pair_diag.start_ms == air56_lso_trace.start_ms) return PAGE_PAIRS;
    if (number >= 267U && number <= 270U &&
        air56_axis[0].magic == 0x31535841U && air56_axis[0].start_ms == air56_lso_trace.start_ms) return PAGE_AXIS;
    if (air56_avg_diag.magic == AIR56_START_WINDOW_MAGIC &&
        air56_avg_diag.start_ms == air56_lso_trace.start_ms && number == 266U) return PAGE_AVERAGE;
    if (air56_adc_pair.magic == AIR56_ADC_PAIR_MAGIC &&
        air56_adc_pair.start_ms == air56_lso_trace.start_ms && number == 265U) return PAGE_ADC_PAIR;
    if (air56_step_window.magic == AIR56_STEP_WINDOW_MAGIC &&
        air56_step_window.start_ms == air56_lso_trace.start_ms && number == 264U) return PAGE_STEP;
    if (air56_flux_record.magic == AIR56_FLUX_VOLTAGE_MAGIC &&
        air56_flux_record.start_ms == air56_lso_trace.start_ms && number == 263U) return PAGE_FLUX;
    if (air56_start_q.magic == AIR56_START_Q_MAGIC && number == 262U) return PAGE_START_Q;
    if (air56_first_field_fault.magic == AIR56_FIELD_MAGIC && number == 261U) return PAGE_FIELD;
    if (number == 261U && air56_tim1_short && air56_pins.epoch == air56_lso_trace.start_ms)
      return PAGE_PIN_EVIDENCE;
    if (number <= (air56_lso_trace.rows + 1U) / 2U) return PAGE_CURRENT;
    return PAGE_NONE;
}

static bool air56_all_pages_exported(void)
{
    if (air56_timeline_armed) return false;
    const unsigned last = (air56_lso_trace.rows + 1U) / 2U;
    for (unsigned i = 0; i < last / 32U; ++i)
        if (air56_exported[i] != UINT32_MAX) return false;
    const uint32_t tail = UINT32_MAX >> (31U - (last % 32U));
    if ((air56_exported[last / 32U] & tail) != tail) return false;
    for (unsigned i = 257U; i <= AIR56_SD_EDGES_PAGE; ++i) {
        if (air56_page_kind(i) != PAGE_NONE && !(air56_exported[i / 32U] & (1UL << (i % 32U)))) return false;
    }
    return true;
}

static void air56_manifest(uint32_t words[8])
{
    words[0] = 0x314B4341U; /* ACK1 */
    words[1] = air56_lso_trace.start_ms;
    words[2] = air56_lso_trace.start_cycles;
    words[3] = air56_lso_trace.end_ms;
    words[4] = words[5] = 0U;
    for (unsigned i = 0; i <= AIR56_SD_EDGES_PAGE - 257U; ++i)
        if (air56_page_kind(257U + i) != PAGE_NONE) words[4 + i / 32] |= 1UL << (i % 32);
    if (!air56_receipt) {
        uint32_t key = uv3_crc32c((const uint8_t *)words, 24U);
        if (!key || key == air56_drive_cookie) key = air56_drive_cookie == 1U ? 2U : 1U;
        air56_receipt = key;
    }
    words[6] = air56_receipt;
    words[7] = air56_archived;
}

static bool air56_reply(uint8_t seq, uint8_t mode, uint16_t volts)
{
    if (DMA1_Channel1->CNDTR != 0U || (DMA1->ISR & DMA_ISR_TEIF1))
    {
        return false;
    }
    DMA1_Channel1->CCR = 0;
    DMA1->IFCR = 0x0FU;

    const uint16_t current = MCI_GetCurrentFaults(&Mci[M1]);
    const uint16_t occurred = MCI_GetOccurredFaults(&Mci[M1]);
    const bool fault = current || occurred || air56_rx.fault_latched || air56_estopped;
    const bool pwm = (TIM1->BDTR & TIM_BDTR_MOE) != 0U;
    uint8_t *p = air56_uart_reply;
    memset(p, 0, sizeof(air56_uart_reply));
    p[0] = 0x55;
    p[1] = 0xAA;
    p[2] = UV3_VERSION;
    p[3] = (air56_uart_qualified && air56_rx.link_seen ? 1 : 0) | (air56_lso_trace.active && !fault ? 2 : 0) |
           (air56_estopped ? 4 : 0) | (fault ? 8 : 0) |
           (air56_rx.fault == UV3_LINK_TIMEOUT ? 16 : 0) | (pwm ? 0x60 : 0);
    p[4] = seq;
    air56_uput(p + 5, air56_good, 2);
    air56_uput(p + 7, air56_bad, 2);
    p[9] = fault ? (air56_estopped ? 3 : air56_rx.fault_latched ? 2 : 5) : 0;
    p[10] = mode;
    p[11] = fault ? 0x91 : 0xA0;
    if (!fault && air56_lso_trace.active)
    {
        const int16_t ref = STC_GetMecSpeedRefUnit(pSTC[M1]);
        air56_uput(p + 12, air56_algorithm == AIR56_MODE_VF ? air56_vf_millihz / 10U :
            ref > 0 ? (uint16_t)(ref * 10) : 0U, 2);
    }
    if (fault) { p[13] = (uint8_t)Mci[M1].State; }
    air56_uput(p + 15, current, 2);
    air56_uput(p + 17, volts * 10U, 2);
    /* 1610 diagnostic packet. PC2 is observable even with the cable open.
     * Do not assert sensor validity. Preserve overtemperature and every SD bit. */
    const uint32_t pc2_time = air56_pc2_tick;
    const uint16_t pc2 = air56_pc2_filtered;
    air56_uput(p + 19, (HAL_GetTick() - pc2_time < 10U && pc2_time == air56_pc2_tick)
                        ? pc2 : UINT16_MAX, 2);
    p[21] = ((current & MC_OVER_TEMP) ? 2U : 0U) |
            sd_live_encode((GPIOA->IDR & GPIO_PIN_6) != 0U, (TIM1->DIER & TIM_DIER_BIE) != 0U,
                           false, false, air56_break_config());
    air56_uput(p + 23, AIR56_UNO_BUILD, 4);
    air56_uput(p + 27, occurred, 2);
    p[29] = 0xD0 | (air56_bus_stable ? 0x20 : 0);
    uv3_reply_diagnostics(p, &air56_rx);
    uv3_seal(p);

    p += UV3_FRAME;
    p[0] = 0x55;
    p[1] = 0xAA;
    p[2] = 0xE4;
    p[3] = 4;
    p[4] = AIR56_MODE_VF | AIR56_MODE_FOC;
    p[5] = air56_algorithm;
    air56_uput(p + 6, AIR56_UNO_BUILD, 4);
    air56_uput(p + 10, 16000, 4);
    p[14] = 128; /* calculated, not identified */
    p[15] = AIR56_OffDwtReady();
    p[16] = fault ? 1 : 0;
    p[18] = 1;
    const ACIM_LSO_Handle_t *observer = pACIM_LSO[M1];
    if (observer && pwm && !fault && Mci[M1].State == RUN)
    {
        const float rpm = observer->fRotorSpeed_RPM;
        uint32_t serialized;
        memcpy(&serialized, &rpm, sizeof(serialized));
        if ((serialized & 0x7f800000U) != 0x7f800000U)
        {
            p[17] = 1;
            air56_uput(p + 27, serialized, sizeof(serialized));
        }
    }
    air56_uput(p + 19, air56_lso_trace.fast_max && air56_lso_trace.magic ?
              air56_lso_trace.fast_max : air56_off_dwt.max_cycles, 4);
    air56_uput(p + 23, air56_off_dwt.max_lso_cycles, 4);
    p[31] = air56_lso_trace.active != 0U;
    air56_uput(p + 32, AIR56_PROFILE_ID, 4);
    p[36] = (AIR56_OffDwtReady() ? 1U : 0U) | (air56_lso_trace.active ? 2U : 0U) |
            (air56_lso_trace.magic && !air56_lso_trace.active ? 4U : 0U) | (air56_archived ? 8U : 0U);
    p[37] = air56_off_dwt.failures || (air56_lso_trace.magic &&
            air56_lso_trace.fast_max > AIR56_LSO_FAST_CYCLES) ? 1U : 0U;
    p[38] = (uint8_t)air56_off_dwt.cases_done;
    /* Only a failed OFF test can tag the unused estimate slot. Never an RPM. */
    if (!pwm && !air56_lso_trace.magic && !p[17] && !p[31] &&
        p[38] == AIR56_DWT_CASES && air56_off_dwt.failures &&
        air56_off_dwt.max_cycles > AIR56_LSO_FAST_CYCLES)
    {
        air56_uput(p + 27, air56_off_peak_detail, 4);
    }
    uv3_seal(p);
    uint32_t size = 2U * UV3_FRAME;
    const enum air56_page_type kind = air56_page_kind(air56_page);
    if (!pwm && air56_lso_trace.magic && !air56_lso_trace.active &&
        !air56_timeline_armed && air56_lso_trace.reason && (air56_page == 290U || kind != PAGE_NONE))
    {
        p += UV3_FRAME;
        p[0] = 0x55;
        p[1] = 0xAA;
        p[2] = 0xB6;
        air56_uput(p + 3, air56_page, 2);
        air56_uput(p + 5, air56_lso_trace.start_ms, 2);
        if (air56_page == 290U) { uint32_t manifest[8]; air56_manifest(manifest); memcpy(p+7, manifest, 32); }
        else if (kind == PAGE_PIN_EVIDENCE) { memcpy(p + 7, (const void *)&air56_pins, 32); }
        else if (kind == PAGE_TIM1_DIAG) { AIR56_Tim1Export(p + 7, air56_page); }
        else if (kind == PAGE_TL_EVENT) { memcpy(p + 7, &air56_timeline_event_page, 32); }
        else if (kind == PAGE_TL_BREAK_ENTRY) { memcpy(p + 7, &air56_timeline_break_entry, 32); }
        else if (kind == PAGE_TL_EDGES) { memcpy(p + 7, &air56_timeline_edges, 32); }
        else if (kind == PAGE_TL_LAST) { memcpy(p + 7, &air56_timeline_last, 32); }
        else if (kind == PAGE_TL_PREVIOUS) { memcpy(p + 7, &air56_timeline_previous, 32); }
        else if (kind == PAGE_UW_PROBE) { memcpy(p + 7, &air56_uw_probe, 32); }
        else if (kind == PAGE_V_PROBE) { memcpy(p + 7, &air56_v_probe, 32); }
        else if (kind == PAGE_HISTORY) {
            unsigned oldest = air56_history.written - AIR56_HistoryCount();
            unsigned index = (oldest + air56_page - AIR56_HISTORY_FIRST_PAGE) % AIR56_HISTORY_LENGTH;
            memcpy(p + 7, &air56_history.samples[index], sizeof(air56_history_sample));
        }
        else if (kind == PAGE_LEASE) { memcpy(p + 7, &air56_lease_record, 32); }
        else if (kind == PAGE_GATE) { memcpy(p + 7, &air56_shadow_gate, 32); }
        else if (kind == PAGE_SHADOW) { memcpy(p + 7, &air56_shadow.records[air56_page - 274U], 32); }
        else if (kind == PAGE_Q) { memcpy(p + 7, &air56_q_diag, sizeof(air56_q_diag)); }
        else if (kind == PAGE_CLAMP)
        {
            memcpy(p + 7, &air56_clamp_diag, sizeof(air56_clamp_diag));
        }
        else if (kind == PAGE_PAIRS)
        {
            memcpy(p + 7, &air56_pair_diag, sizeof(air56_pair_diag));
        }
        else if (kind == PAGE_AXIS)
        {
            memcpy(p + 7, &air56_axis[air56_page - 267U], sizeof(air56_axis_sample));
        }
        else if (kind == PAGE_AVERAGE)
        {
            memcpy(p + 7, &air56_avg_diag, sizeof(air56_avg_diag));
        }
        else if (kind == PAGE_ADC_PAIR)
        {
            memcpy(p + 7, &air56_adc_pair, sizeof(air56_adc_pair));
        }
        else if (kind == PAGE_STEP)
        {
            memcpy(p + 7, &air56_step_window, sizeof(air56_step_window));
        }
        else if (kind == PAGE_FLUX)
        {
            memcpy(p + 7, &air56_flux_record, sizeof(air56_flux_record));
        }
        else if (kind == PAGE_START_Q)
        {
            memcpy(p + 7, &air56_start_q, sizeof(air56_start_q));
        }
        else if (kind == PAGE_FIELD)
        {
            memcpy(p + 7, &air56_first_field_fault, sizeof(air56_first_field_fault));
        }
        else if (kind == PAGE_START)
        {
            const uint8_t *raw = (const uint8_t *)&air56_start_record;
            const unsigned offset = 32U * (air56_page - 259U);
            for (unsigned i = 0; i < 32U; ++i) { p[7 + i] = raw[offset + i]; }
        }
        else if (kind == PAGE_TRIP)
        {
            const unsigned first = 8U * (air56_page - 257U);
            for (unsigned i = 0; i < 8U; ++i) { air56_uput(p + 7 + 4 * i, air56_trip_record[first + i], 4); }
        }
        else if (!air56_page)
        {
            const uint32_t meta[8] = {air56_lso_trace.magic, air56_lso_trace.start_ms,
                air56_lso_trace.end_ms, air56_lso_trace.rows, air56_lso_trace.reason,
                air56_lso_trace.fast_max, air56_lso_trace.first_fault, air56_lso_trace.injected_samples};
            for (unsigned i = 0; i < 8; ++i) { air56_uput(p + 7 + 4 * i, meta[i], 4); }
        }
        else
        {
            const unsigned first = 2U * (air56_page - 1U);
            const volatile uint8_t *raw = (const volatile uint8_t *)&air56_lso_trace.windows[first];
            const unsigned bytes = first + 1U < air56_lso_trace.rows ? 32U : 16U;
            for (unsigned i = 0; i < bytes; ++i) { p[7 + i] = raw[i]; }
        }
        uv3_seal(p);
        size += UV3_FRAME;
        air56_exported[air56_page / 32U] |= 1UL << (air56_page % 32U);
    }
    else if (!pwm && !air56_lso_trace.active)
    {
        air56_uart_decorate(p + UV3_FRAME);
        size += UV3_FRAME;
    }
    __DMB();
    DMA1_Channel1->CNDTR = size;
    DMA1_Channel1->CCR = DMA_CCR_DIR | DMA_CCR_MINC | DMA_CCR_EN;
    return true;
}

static void air56_transport_fault(uint32_t now)
{
    air56_off_seen = false;
    if (air56_lso_trace.active || (TIM1->BDTR & TIM_BDTR_MOE))
    {
        LL_TIM_DisableAllOutputs(TIM1);
        Mci[M1].DirectCommand = MCI_NO_COMMAND;
        if (air56_lso_trace.active) { air56_capture_finish(AIR56_END_LINK, now); }
        air56_run_started = false;
        MCI_FaultProcessing(&Mci[M1], MC_SW_ERROR, 0);
    }
}

static void air56_uno_message(uint32_t now, uint16_t bus)
{
    uint8_t *p = air56_rx.frame;
    const uint8_t flags = p[3], mode = p[4], seq = p[5];
    const bool off = mode == 0 && flags == 0;
    const bool clear = mode == 0 && flags == 8;
    const bool stop_now = (flags & 2U) != 0;
    const bool select = mode == 8 && flags == 0 && p[6] == 3 && (p[7] == AIR56_MODE_VF || p[7] == AIR56_MODE_FOC) &&
                        p[8] == 0 && p[9] == 0 && p[10] == 0 && p[11] == 0 &&
                        p[12] == 1 && p[13] == 0xA6;
    const unsigned page_index = p[8] | (unsigned)p[9] << 8;
    const bool page = mode == 8 && (flags == 0 || flags == 2U) && p[6] == 7 && p[7] == 0 &&
                      page_index <= AIR56_SD_EDGES_PAGE &&
                      p[10] == 0 && p[11] == 0 && p[12] == 1 && p[13] == 0xA6;
    const bool archive = mode == 8U && (flags == 0U || flags == 2U) && p[6] == 8U &&
        p[7] == 0U && p[12] == 1U && p[13] == 0xA6U;
    uint32_t receipt, drive_cookie;
    memcpy(&receipt, p+8, 4);
    memcpy(&drive_cookie, p+10, 4);
    const uint32_t requested = air56_frequency(p);
    const bool long_scalar = air56_algorithm == AIR56_MODE_VF && requested == 50000U;
    const bool approved_frequency = requested == 5000U || long_scalar;
    const bool drive = flags == 1 && mode == (air56_algorithm == AIR56_MODE_VF ? 3U : 6U) &&
                       approved_frequency && (!air56_lso_trace.active || long_scalar == air56_long_scalar);
    bool valid = off || clear || stop_now || select || drive || page || archive;
    for (unsigned i = 14; i < UV3_PAYLOAD; ++i) { if (p[i]) { valid = false; } }
    if (stop_now)
    {
        air56_estopped = true;
        LL_TIM_DisableAllOutputs(TIM1);
        if (air56_lso_trace.active)
        {
            air56_capture_finish(AIR56_END_ESTOP, now);
            TSK_MF_StopProcessing(M1);
            air56_run_started = false;
        }
        air56_off_seen = false;
    }
    if (!valid)
    {
        if (air56_bad < UINT16_MAX) { ++air56_bad; }
        uv3_trip(&air56_rx, UV3_BAD_VERSION);
        air56_transport_fault(now);
        (void)air56_reply(seq, mode, bus);
        return;
    }
    air56_uart_qualify_off(off && !air56_rx.fault_latched && !air56_estopped, seq);
    const bool no_pwm = !(TIM1->BDTR & TIM_BDTR_MOE);
    const bool selected = select && no_pwm && !air56_lso_trace.active &&
        Mci[M1].State == IDLE && Mci[M1].DirectCommand == MCI_NO_COMMAND;
    if (archive && no_pwm && !air56_lso_trace.active && air56_lso_trace.magic &&
        air56_lso_trace.reason && air56_receipt && receipt == air56_receipt &&
        (air56_archived || air56_all_pages_exported())) {
        air56_archived = true;
        air56_drive_cookie = receipt;
        air56_off_seen = false;
    }
    if (selected)
    {
        air56_algorithm = p[7];
    }
    if (page && no_pwm && !air56_lso_trace.active)
    {
        air56_page = (uint16_t)page_index;
    }
    const bool no_current = MCI_GetCurrentFaults(&Mci[M1]) == MC_NO_FAULTS;
    const bool without_fault = no_current && MCI_GetOccurredFaults(&Mci[M1]) == MC_NO_FAULTS;
    bool clear_transport = false;
    if (clear && !air56_clear_seen && no_pwm && no_current && air56_break_ready() &&
        (Mci[M1].State == IDLE || Mci[M1].State == FAULT_OVER) && !air56_lso_trace.active)
    {
        air56_estopped = false;
        clear_transport = true;
        if (Mci[M1].State == FAULT_OVER) { (void)MCI_FaultAcknowledged(&Mci[M1]); }
        air56_bad = 0;
    }
    air56_clear_seen = clear;
    if (off && air56_lso_trace.active)
    {
        LL_TIM_DisableAllOutputs(TIM1);
        air56_capture_finish(AIR56_END_OFF, now);
        TSK_MF_StopProcessing(M1);
        Mci[M1].DirectCommand = MCI_NO_COMMAND;
        air56_run_started = false;
    }
    if (drive && drive_cookie == air56_drive_cookie && !air56_lso_trace.active && !air56_estopped &&
        air56_trial_allowed(AIR56_OffDwtReady() && no_pwm && without_fault && air56_bus_stable &&
                           air56_lso_trace.fast_max <= AIR56_LSO_FAST_CYCLES,
                           air56_break_ready(), air56_uart_qualified && air56_off_seen && air56_rx.link_seen &&
                           !air56_rx.fault_latched, air56_rx.clean_run_frames,
                           approved_frequency, &air56_lso_trace, air56_archived) &&
        Mci[M1].State == IDLE && Mci[M1].DirectCommand == MCI_NO_COMMAND)
    {
        if (air56_algorithm == AIR56_MODE_FOC)
        {
            MCI_ExecSpeedRamp(&Mci[M1], 50, 1500); /* 0.1 Hz mechanical, one pole pair */
        }
        air56_start_context = true;
        bool accepted = MCI_StartMotor(&Mci[M1]);
        air56_start_context = false;
        if (accepted) {
            air56_long_scalar = long_scalar;
            air56_archived = false;
            air56_receipt = 0;
            memset(air56_exported, 0, sizeof(air56_exported));
            air56_page = 0;
            air56_trip_saved = false;
            air56_first_field_fault.magic = 0;
            air56_start_q.magic = air56_adc_pair.magic = 0;
            air56_shadow.count = 0;
            air56_shadow_gate.samples = 0;
            air56_run_field.initialized = false;
            air56_start_pair_max_q = 0;
            air56_plateau_index = 0;
            air56_run_started = false;
            air56_lso_trace.end_ms = air56_lso_trace.reason = 0;
            air56_lso_trace.ia = air56_lso_trace.ib = 0;
            air56_capture_begin(now);
        }
    }
    if (off || selected) { air56_off_seen = true; }
    else if (drive || stop_now) { air56_off_seen = false; }
    uv3_commit(&air56_rx, now, air56_lso_trace.active != 0U, air56_estopped, clear_transport);
    if ((drive && drive_cookie == air56_drive_cookie && air56_lso_trace.active) || off || selected || clear)
    {
        air56_last_packet_ms = now;
        air56_last_packet_cycles = DWT->CYCCNT;
    }
    if (air56_good < UINT16_MAX) { ++air56_good; }
    if (!air56_reply(seq, mode, bus))
    {
        const uint32_t dma = DMA1->ISR;
        air56_uart_record(AIR56_UART_TX_BUSY | (dma & DMA_ISR_TEIF1 ? AIR56_UART_DMA_TX : 0U),
                          now, 0, USART1->ISR, dma, 0, UV3_DROPPED, false);
        uv3_trip(&air56_rx, UV3_DROPPED);
        air56_transport_fault(now);
    }
}

static void AIR56_UnoService(void)
{
    const uint32_t now = HAL_GetTick();
    AIR56_TimelineFinalize(now);
    const uint32_t cycles = DWT->CYCCNT;
    const uint16_t head = (uint16_t)((AIR56_UNO_RING - DMA1_Channel2->CNDTR) & AIR56_UNO_MASK);
    if (!air56_uart_polled)
    {
        air56_uart_poll_cycles = cycles;
        air56_uart_tail = head;
        air56_uart_polled = true;
        return;
    }
    const uint32_t elapsed = cycles - air56_uart_poll_cycles;
    air56_uart_poll_cycles = cycles;
    const uint16_t bus = VBS_GetAvBusVoltage_V(&BusVoltageSensor_M1._Super);
    const bool in_bus_range = bus >= 250U && bus <= 350U;
    if (!in_bus_range)
    {
        air56_bus_timing = air56_bus_stable = false;
    }
    else if (!air56_bus_timing)
    {
        air56_bus_since = now;
        air56_bus_timing = true;
    }
    else if (now - air56_bus_since >= AIR56_SOFTSTART_MS)
    {
        air56_bus_stable = true;
    }

    uint8_t stop_causes = 0;
    if (air56_lso_trace.active)
    {
        if (MCI_GetCurrentFaults(&Mci[M1])) { stop_causes |= 1U; }
        if (MCI_GetOccurredFaults(&Mci[M1])) { stop_causes |= 2U; }
        if (!air56_break_config()) { stop_causes |= 4U; }
        if (!(GPIOA->IDR & GPIO_PIN_6)) { stop_causes |= 8U; }
        if (!(TIM1->DIER & TIM_DIER_BIE)) { stop_causes |= 16U; }
        if (TIM1->SR & TIM_SR_BIF) { stop_causes |= 32U; }
        if (!in_bus_range) { stop_causes |= 64U; }
    }
    if (stop_causes)
    {
        LL_TIM_DisableAllOutputs(TIM1);
        Mci[M1].DirectCommand = MCI_NO_COMMAND;
        air56_start_record.reserved = stop_causes;
        air56_capture_finish(AIR56_END_FAULT, now);
        air56_run_started = false;
        if (MCI_GetCurrentFaults(&Mci[M1]) == MC_NO_FAULTS)
        {
            MCI_FaultProcessing(&Mci[M1], MC_SW_ERROR, 0);
        }
    }
    else if (air56_lso_trace.active && (Mci[M1].State == STOP ||
        (Mci[M1].State == IDLE && Mci[M1].DirectCommand != MCI_START)))
    {
        air56_capture_finish(AIR56_END_OFF, now);
        air56_run_started = false;
    }
    if (air56_lso_trace.active &&
        air56_lso_stale(now, air56_last_packet_ms, AIR56_LSO_LINK_MS))
    {
        air56_uart_record(AIR56_UART_LEASE, now, elapsed, USART1->ISR,
                          DMA1->ISR, 0, UV3_LINK_TIMEOUT, false);
        uv3_trip(&air56_rx, UV3_LINK_TIMEOUT);
        air56_transport_fault(now);
    }
    const uint32_t usart = USART1->ISR;
    const uint32_t dma = DMA1->ISR;
    const uint16_t count = (head - air56_uart_tail) & AIR56_UNO_MASK;
    const unsigned causes = air56_uart_causes(usart, dma, elapsed, count);
    bool cold = air56_cold_safe();
    if (causes)
    {
        USART1->ICR = usart & (USART_ISR_PE | USART_ISR_FE | USART_ISR_NE | USART_ISR_ORE);
        const bool recover = cold && !(causes & (AIR56_UART_DMA_RX | AIR56_UART_DMA_TX));
        air56_uart_record(causes, now, elapsed, usart, dma, count, UV3_HARD_UART, recover);
        air56_uart_tail = head;
        if (!recover)
        {
            uv3_trip(&air56_rx, UV3_HARD_UART);
            air56_transport_fault(now);
        }
        return;
    }
    if (air56_uart_seeking_quiet)
    {
        air56_uart_tail = head;
        if (count) { air56_quiet_since = cycles; }
        else if (cycles - air56_quiet_since >= AIR56_UART_QUIET_CYCLES)
        {
            air56_uart_seeking_quiet = false;
        }
        return;
    }
    const uv3_result deadline = uv3_tick(&air56_rx, now);
    if (deadline != UV3_WAIT)
    {
        air56_uart_record(deadline == UV3_LINK_TIMEOUT ? AIR56_UART_LEASE : AIR56_UART_PARSER,
                          now, elapsed, usart, dma, count, deadline, cold);
        if (!cold)
        {
            air56_uart_tail = head;
            air56_transport_fault(now);
        }
        return;
    }
    /* At cold boot, preserve the unparsed request in RX DMA until the preceding
     * OFF reply drains. A stuck transmitter still faults within the ring deadline. */
    static bool waiting_tx;
    static uint32_t tx_wait_started;
    if (cold && count && DMA1_Channel1->CNDTR) {
        if (!waiting_tx) { waiting_tx = true; tx_wait_started = cycles; }
        if (cycles - tx_wait_started >= AIR56_UNO_RING_DEADLINE) {
            air56_uart_record(AIR56_UART_TX_BUSY, now, cycles - tx_wait_started, usart, dma,
                              count, UV3_DROPPED, false);
            uv3_trip(&air56_rx, UV3_DROPPED);
            air56_transport_fault(now);
        }
        return;
    }
    waiting_tx = false;
    __DMB();
    for (uint16_t i = 0; i < count; ++i)
    {
        const uint8_t value = ((volatile uint8_t *)air56_uart_ring)[air56_uart_tail];
        air56_uart_tail = (air56_uart_tail + 1U) & AIR56_UNO_MASK;
        uv3_result parsed = uv3_byte(&air56_rx, value, 0, now);
        if (parsed == UV3_READY)
        {
            const uint32_t after_usart = USART1->ISR;
            const uint32_t after_dma = DMA1->ISR;
            const uint32_t spent = DWT->CYCCNT - cycles;
            const unsigned late = air56_uart_causes(after_usart, after_dma, spent, 0);
            if (late)
            {
                USART1->ICR = after_usart & (USART_ISR_PE | USART_ISR_FE | USART_ISR_NE | USART_ISR_ORE);
                const bool recover = cold && !(late & (AIR56_UART_DMA_RX | AIR56_UART_DMA_TX));
                air56_uart_record(late, now, spent, after_usart, after_dma, count, UV3_HARD_UART, recover);
                if (!recover)
                {
                    uv3_trip(&air56_rx, UV3_HARD_UART);
                    air56_transport_fault(now);
                }
                return;
            }
            air56_uno_message(now, bus);
            cold = air56_cold_safe();
        }
        else if (parsed != UV3_WAIT)
        {
            air56_uart_record(AIR56_UART_PARSER, now, elapsed, usart, dma, count, parsed, cold);
            if (!cold)
            {
                if (air56_bad < UINT16_MAX) { ++air56_bad; }
                air56_transport_fault(now);
            }
            return;
        }
    }
}
