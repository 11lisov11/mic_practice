#ifndef AIR56_VF_SCURVE_H
#define AIR56_VF_SCURVE_H

#include <stdbool.h>
#include <stdint.h>

/* One tick per 2 ms. The two 1 s transitions each cover 1.25 Hz.
 * Integrate the smoothstep rate 5*(3*x^2 - 2*x^3) mHz/tick, x=t/500.
 * Evaluate from absolute time, so fractional steps never accumulate error.
 * The product is at most 62,500,000,000. Only the medium task calls this.
 */
static inline uint16_t AIR56_VfEdge(uint32_t t)
{
    const uint64_t numerator = (uint64_t)t * t * t * (1000U - t);
    return (uint16_t)((numerator + 25000000ULL) / 50000000ULL);
}

static inline uint16_t AIR56_VfNext(uint16_t *elapsed, bool long_profile)
{
    const uint16_t target = long_profile ? 50000U : 5000U;
    const uint16_t end = long_profile ? 10500U : 1500U;
    if (*elapsed >= end) { return target; }
    const uint16_t t = ++*elapsed;
    if (t < 500U) { return AIR56_VfEdge(t); }
    if (t <= end - 500U) { return (uint16_t)(5U * t - 1250U); }
    return (uint16_t)(target - AIR56_VfEdge(end - t));
}
#endif
