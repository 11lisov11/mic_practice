"""Build the paired SD edge recorder offline, keeping the 1223/1224 tree intact."""

from prepare_air56_adc_advance import OUT as BASE, PAIR as BASE_PAIR
from air56_break_adc_timeline import SD_EDGES_PAIR as PAIR
from prepare_air56_regular_adc_slot import stage_release
from prepare_air56_vf_shadow import once
import prepare_air56_scalar_ramp50 as base

OUT = BASE.with_name("air56_sd_dual_edge")
TIMELINE = "Inc/air56_break_adc_timeline.inc"


def recorder(data):
    data = once(
        data,
        "static volatile bool air56_timeline_armed;",
        """enum { AIR56_SD_EDGES_PAGE = 315U, AIR56_SD_EDGES_MAGIC = 0x31454453U };
typedef struct {
  uint32_t magic, epoch, falling, rising, dma_isr, rg_status, remaining, final_level;
} air56_sd_edges;
_Static_assert(sizeof(air56_sd_edges) == 32, "capture page");
static air56_sd_edges air56_timeline_edges;
static volatile uint32_t air56_timeline_sd_rise;
static volatile bool air56_timeline_armed;""",
    )
    data = once(
        data,
        "  air56_timeline_break_entry.magic = 0U;",
        "  air56_timeline_break_entry.magic = 0U;\n  air56_timeline_edges.magic = 0U;",
    )
    data = once(
        data,
        "(DMA1_Channel3->CCR & DMA_CCR_EN) || (DMAMUX1_RequestGenerator0->RGCR & DMAMUX_RGxCR_GE)",
        """((DMA1_Channel3->CCR | DMA1_Channel4->CCR) & DMA_CCR_EN) ||
      ((DMAMUX1_RequestGenerator0->RGCR | DMAMUX1_RequestGenerator1->RGCR) & DMAMUX_RGxCR_GE)""",
    )
    data = once(
        data,
        "  DMA1->IFCR = DMA_IFCR_CGIF3;",
        """  air56_timeline_sd_rise = 0U;
  DMA1->IFCR = DMA_IFCR_CGIF3 | DMA_IFCR_CGIF4;
  DMA1_Channel4->CPAR = (uint32_t)(uintptr_t)&TIM2->CNT;
  DMA1_Channel4->CMAR = (uint32_t)(uintptr_t)&air56_timeline_sd_rise;
  DMA1_Channel4->CNDTR = 1U;
  DMAMUX1_Channel3->CCR = DMA_REQUEST_GENERATOR1;
  DMA1_Channel4->CCR = DMA_CCR_PSIZE_1 | DMA_CCR_MSIZE_1 | DMA_CCR_EN;""",
    )
    data = once(data, "DMAMUX_RGCFR_COF0;", "DMAMUX_RGCFR_COF0 | DMAMUX_RGCFR_COF1;")
    data = once(
        data,
        """  /* The selected signal rises when EXTI recognizes a falling edge on PA6. */
  DMAMUX1_RequestGenerator0->RGCR = HAL_DMAMUX1_REQ_GEN_EXTI6 | DMAMUX_RGxCR_GPOL_0 | DMAMUX_RGxCR_GE;""",
        """  /* GPOL sees the physical edge independently of FTSR (PA9 control).
   * Capture at most one DMA read per direction. Never rearm on a second Break.
   * An edge during setup invalidates pairing if the baseline is not HIGH. */
  const uint32_t initial_level = GPIOA->IDR & GPIO_PIN_6;
  DMAMUX1_RequestGenerator1->RGCR = HAL_DMAMUX1_REQ_GEN_EXTI6 | DMAMUX_RGxCR_GPOL_0 | DMAMUX_RGxCR_GE;
  DMAMUX1_RequestGenerator0->RGCR = HAL_DMAMUX1_REQ_GEN_EXTI6 | DMAMUX_RGxCR_GPOL_1 | DMAMUX_RGxCR_GE;""",
    )
    data = once(
        data,
        "air56_timeline_start_flags = (GPIOA->IDR & GPIO_PIN_6)",
        "air56_timeline_start_flags = (initial_level && (GPIOA->IDR & GPIO_PIN_6))",
    )
    data = once(data, "and the one DMA beat", "and both DMA channels")
    data = once(
        data,
        "  DMAMUX1_RequestGenerator0->RGCR = 0U;",
        "  DMAMUX1_RequestGenerator0->RGCR = 0U;\n  DMAMUX1_RequestGenerator1->RGCR = 0U;",
    )
    data = once(
        data,
        "  DMA1_Channel3->CCR &= ~DMA_CCR_EN;\n  __DSB();",
        """  DMA1_Channel3->CCR &= ~DMA_CCR_EN;
  DMA1_Channel4->CCR &= ~DMA_CCR_EN;
  __DSB();
  air56_timeline_edges = (air56_sd_edges){
    AIR56_SD_EDGES_MAGIC, air56_timeline_event_page.epoch,
    air56_timeline_sd_dma, air56_timeline_sd_rise,
    DMA1->ISR & 0xFF00U, DMAMUX1_RequestGenStatus->RGSR & 3U,
    (DMA1_Channel3->CNDTR & UINT16_MAX) | (DMA1_Channel4->CNDTR << 16),
    GPIOA->IDR & GPIO_PIN_6
  };""",
    )
    return data


def wire(data):
    data = once(
        data,
        "PAGE_TL_BREAK_ENTRY, PAGE_V_PROBE",
        "PAGE_TL_BREAK_ENTRY, PAGE_TL_EDGES, PAGE_V_PROBE",
    )
    data = once(
        data,
        "        if (number == AIR56_BREAK_ENTRY_PAGE &&",
        """        if (number == AIR56_SD_EDGES_PAGE &&
            air56_timeline_edges.magic == AIR56_SD_EDGES_MAGIC &&
            air56_timeline_edges.epoch == air56_lso_trace.start_ms) return PAGE_TL_EDGES;
        if (number == AIR56_BREAK_ENTRY_PAGE &&""",
    )
    data = once(
        data,
        "        else if (kind == PAGE_TL_LAST)",
        """        else if (kind == PAGE_TL_EDGES) { memcpy(p + 7, &air56_timeline_edges, 32); }
        else if (kind == PAGE_TL_LAST)""",
    )
    assert data.count("<= AIR56_BREAK_ENTRY_PAGE") == 3
    return data.replace("<= AIR56_BREAK_ENTRY_PAGE", "<= AIR56_SD_EDGES_PAGE")


def main():
    stage_release(BASE, OUT, BASE_PAIR)
    for path in (TIMELINE, base.WIRE, base.SKETCH, base.WEB):
        destination = OUT / path
        data = destination.read_text(encoding="utf-8")
        for old, new in zip(BASE_PAIR, PAIR):
            data = data.replace(str(old), str(new))
        if path == TIMELINE:
            data = recorder(data)
        elif path == base.WIRE:
            data = wire(data)
        elif path == base.SKETCH:
            data = once(
                once(data, "g_ma_value <= 314U", "g_ma_value <= 315U"),
                "page>314U",
                "page>315U",
            )
        else:
            data = once(data, "int(page[2]) <= 314", "int(page[2]) <= 315")
        destination.write_text(data, encoding="utf-8")
    for path in (
        base.TASKS,
        base.PWM_DRIVER,
        "Inc/air56_st_lso_limits.h",
        "Src/main.c",
        "Src/stm32g4xx_mc_it.c",
        "Src/regular_conversion_manager.c",
    ):
        assert base.digest(BASE / path) == base.digest(OUT / path), path
    base.OUT = OUT
    base.build()


if __name__ == "__main__":
    main()
