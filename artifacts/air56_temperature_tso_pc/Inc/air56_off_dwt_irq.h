#ifndef AIR56_OFF_DWT_IRQ_H
#define AIR56_OFF_DWT_IRQ_H

#include <stdbool.h>
#include <stdint.h>

extern volatile bool air56_dwt_irq_active;
extern volatile uint32_t air56_dwt_systick_cycles;
extern volatile uint32_t air56_dwt_scheduler_cycles;
extern volatile uint32_t air56_dwt_safety_cycles;

#endif
