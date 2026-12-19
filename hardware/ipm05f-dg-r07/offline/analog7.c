/* Offline nominal R07 + ISO06 inverse model. No ADC, HAL or drive interface.
 * Input units = calibrated cold-side volts, hot rail must be independently known.
 * Positive current here means positive ADC deviation, not validated phase polarity.
 */
#include <math.h>

static int valid(float v) {
    return isfinite(v) && v >= 0.25f && v <= 2.25f;
}
static int supply(float v) {
    return isfinite(v) && v >= 3.1f && v <= 3.5f;
}
float mic_bus_v(float sample, float hot) {
    if (!valid(sample) || !supply(hot)) return NAN;
    const float high=940000.f, low=4120.f, pull=39000.f;
    const float series=22.f+low*high/(low+high);
    return (sample*(series+pull)-hot*series)*(low+high)/(low*pull);
}
float mic_delta_a(float sample, float zero) {
    if (!valid(sample) || !valid(zero)) return NAN;
    return (sample-zero)/(0.100f*2.1f);
}
float mic_temp_c(float sample, float hot) {
    if (!valid(sample) || !supply(hot)) return NAN;
    float y=sample/hot;
    const float b=1.f/470.f+1.f/130.f;
    float t=(y*(1.f+112.022f*b)-112.022f/470.f)/(1.f-12.f/470.f+12.f*y*b);
    if (!(t>0 && t<1)) return NAN;
    float r=12.f*(1.f-t)/t;
    float temp=1.f/(1.f/298.15f+logf(r/85.f)/4092.f)-273.15f;
    return (temp>=-40.01f && temp<=125.01f) ? temp : NAN;
}
