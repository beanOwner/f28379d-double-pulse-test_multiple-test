//#############################################################################
//
// FILE:   DPT_main.c
//
// TITLE:  Double Pulse Test - two gate signals from one up-down counter
//
// EPWM4A (GPIO6) -> u_GS2 : DUT gate, two pulses (t1 and t3)
// EPWM4B (GPIO7) -> u_GSa : on from the start of t1 to the end of t3,
//                           then off so the inductor discharges during t4
//
// Both outputs share the EPWM4 time base, so their edges are exactly aligned.
//
//#############################################################################
//
// $Copyright:
// Copyright (C) 2013-2026 Texas Instruments Incorporated - http://www.ti.com/
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions
// are met:
//
//   Redistributions of source code must retain the above copyright
//   notice, this list of conditions and the following disclaimer.
//
//   Redistributions in binary form must reproduce the above copyright
//   notice, this list of conditions and the following disclaimer in the
//   documentation and/or other materials provided with the
//   distribution.
//
//   Neither the name of Texas Instruments Incorporated nor the names of
//   its contributors may be used to endorse or promote products derived
//   from this software without specific prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
// "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
// LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
// A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
// OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
// LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
// DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
// THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
// (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
// OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
// $
//#############################################################################

//
// Included Files
//
#include "driverlib.h"
#include "device.h"
#include "DPT_gui_config.h"

//
// Off time between the two DUT pulses (t2), in us.
// Can be overridden from DPT_gui_config.h.
//
#ifndef DPT_CONFIG_PULSE_OFF_TIME
#define DPT_CONFIG_PULSE_OFF_TIME   4.0f
#endif

//
// EPWMCLK = 50 MHz, TBCLK = EPWMCLK / 1 / 1  ->  1 count = 20 ns, 50 counts/us
//
#define EPWM_COUNTS_PER_US          50.0f
#define TBPRD_MAX                   65535.0f

//
// Configurable parameters (units: V, A, uH, us)
//
float32_t voltage        = DPT_CONFIG_VOLTAGE;
float32_t delta_current  = DPT_CONFIG_DELTA_CURRENT;
float32_t inductance     = DPT_CONFIG_INDUCTANCE;
float32_t pulse_on_time  = DPT_CONFIG_PULSE_ON_TIME;    // t3
float32_t pulse_off_time = DPT_CONFIG_PULSE_OFF_TIME;   // t2

//
// Calculated register values (add to the watch window to check them)
//
uint16_t dpt_cmpa    = 0U;
uint16_t dpt_cmpb    = 0U;
uint16_t dpt_tbprd   = 0U;
bool     dpt_cfg_ok  = false;

/*
 * Timing (up-down counter, one period = 2 * TBPRD counts)
 *
 *            CMPA (up)        CMPB (up)  TBPRD  CMPB (down)
 *               |                |        /\        |
 *   Counter   0 /---------------/--------/  \-------\------------------- 0
 *
 *   u_GS2  ____|‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾|_________|‾‾‾‾‾‾‾‾‾|______________________|‾
 *   (4A)        t1                 t2        t3        t4       idle
 *
 *   u_GSa  ____|‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾|______________________|‾
 *   (4B)
 *
 *   EPWM4A:  CTR = 0           -> HIGH   start t1
 *            CTR = CMPA (up)   -> LOW    end t1   (i_L = delta_current)
 *            CTR = CMPB (up)   -> HIGH   start t3
 *            CTR = CMPB (down) -> LOW    end t3
 *   EPWM4B:  CTR = 0           -> HIGH
 *            CTR = CMPB (down) -> LOW    end t3, start of t4
 *
 *   CMPA  = t1 counts                   t1 = L * dI / V
 *   CMPB  = CMPA + t2 counts
 *   TBPRD = CMPB + t3 counts / 2        (pulse t3 sits centred on the peak)
 *
 * The counter is symmetric, so the time after t3 equals the time before it:
 *   t4 + idle = t1 + t2
 * If the inductor discharges with the same voltage it charged with,
 *   t4 = t1 + t3   ->   idle = t2 - t3
 * so t2 must be longer than t3, otherwise i_L will not be back at 0 A when
 * the next cycle starts and the current ratchets up every cycle.
 *
 * Example from the target plot: V = 100 V, L = 15 uH, dI = 20 A, t2 = 4 us,
 * t3 = 1 us -> t1 = 3 us, i_L peak = 26.7 A, t4 = 4 us, idle = 3 us,
 * CMPA = 150, CMPB = 350, TBPRD = 375, period = 15 us.
 */

static bool computeDPTTiming(void);
void initEPWM4_DPT(void);

void main(void)
{
    // Initialize device clock and peripherals
    Device_init();

    // Initialize GPIO
    Device_initGPIO();

    // Calculate CMPA, CMPB and TBPRD from the configured parameters.
    // On an invalid configuration the ePWM is not started and both pins stay
    // as GPIO inputs (make sure the gate drivers have pull-downs).
    dpt_cfg_ok = computeDPTTiming();

    if(dpt_cfg_ok)
    {
        SysCtl_disablePeripheral(SYSCTL_PERIPH_CLK_TBCLKSYNC);

        initEPWM4_DPT();

        SysCtl_enablePeripheral(SYSCTL_PERIPH_CLK_TBCLKSYNC);
    }

    for(;;)
    {
        // ePWM hardware generates the waveforms on its own.
    }
}

//
// Convert the physical parameters into counter values.
// Returns false if the values do not fit or would not let i_L return to 0 A.
//
static bool computeDPTTiming(void)
{
    float32_t t1_us, cmpa_f, off_f, half_on_f, tbprd_f;

    if((voltage <= 0.0f) || (inductance <= 0.0f) || (delta_current <= 0.0f) ||
       (pulse_on_time <= 0.0f) || (pulse_off_time <= 0.0f))
    {
        return false;
    }

    // Idle time = t2 - t3 must be positive (see comment above)
    if(pulse_off_time <= pulse_on_time)
    {
        return false;
    }

    t1_us     = (inductance * delta_current) / voltage;   // dT = L * dI / V
    cmpa_f    = t1_us * EPWM_COUNTS_PER_US;
    off_f     = pulse_off_time * EPWM_COUNTS_PER_US;
    half_on_f = (pulse_on_time * EPWM_COUNTS_PER_US) / 2.0f;
    tbprd_f   = cmpa_f + off_f + half_on_f;

    if((cmpa_f < 1.0f) || (half_on_f < 1.0f) || (tbprd_f > TBPRD_MAX))
    {
        return false;
    }

    // Round each segment, then add, so the edges land where expected
    dpt_cmpa  = (uint16_t)(cmpa_f + 0.5f);
    dpt_cmpb  = dpt_cmpa + (uint16_t)(off_f + 0.5f);
    dpt_tbprd = dpt_cmpb + (uint16_t)(half_on_f + 0.5f);

    return true;
}

void initEPWM4_DPT(void)
{
    // EPWM4A -> GPIO6 (u_GS2), EPWM4B -> GPIO7 (u_GSa)
    GPIO_setPinConfig(GPIO_6_EPWM4A);
    GPIO_setPadConfig(6, GPIO_PIN_TYPE_STD);
    GPIO_setPinConfig(GPIO_7_EPWM4B);
    GPIO_setPadConfig(7, GPIO_PIN_TYPE_STD);

    // EPWMCLK is running at 50 MHz, no further division
    EPWM_setClockPrescaler(EPWM4_BASE, EPWM_CLOCK_DIVIDER_1, EPWM_HSCLOCK_DIVIDER_1);

    // Freeze the time-base counter and reset it to zero
    EPWM_setTimeBaseCounterMode(EPWM4_BASE, EPWM_COUNTER_MODE_STOP_FREEZE);
    EPWM_setTimeBaseCounter(EPWM4_BASE, 0U);
    EPWM_disablePhaseShiftLoad(EPWM4_BASE);

    // Period: peak of the triangle sits in the middle of t3
    EPWM_setPeriodLoadMode(EPWM4_BASE, EPWM_PERIOD_DIRECT_LOAD);
    EPWM_setTimeBasePeriod(EPWM4_BASE, dpt_tbprd);

    // Load the compare values immediately so the very first cycle is correct
    EPWM_disableCounterCompareShadowLoadMode(EPWM4_BASE, EPWM_COUNTER_COMPARE_A);
    EPWM_disableCounterCompareShadowLoadMode(EPWM4_BASE, EPWM_COUNTER_COMPARE_B);

    // CMPA: end of t1
    EPWM_setCounterCompareValue(EPWM4_BASE, EPWM_COUNTER_COMPARE_A, dpt_cmpa);

    // CMPB: start of t3 (counting up) and end of t3 (counting down)
    EPWM_setCounterCompareValue(EPWM4_BASE, EPWM_COUNTER_COMPARE_B, dpt_cmpb);

    //
    // EPWM4A = u_GS2 (DUT): two pulses
    //
    EPWM_setActionQualifierAction(EPWM4_BASE, EPWM_AQ_OUTPUT_A,
                                  EPWM_AQ_OUTPUT_HIGH, EPWM_AQ_OUTPUT_ON_TIMEBASE_ZERO);
    EPWM_setActionQualifierAction(EPWM4_BASE, EPWM_AQ_OUTPUT_A,
                                  EPWM_AQ_OUTPUT_LOW,  EPWM_AQ_OUTPUT_ON_TIMEBASE_UP_CMPA);
    EPWM_setActionQualifierAction(EPWM4_BASE, EPWM_AQ_OUTPUT_A,
                                  EPWM_AQ_OUTPUT_HIGH, EPWM_AQ_OUTPUT_ON_TIMEBASE_UP_CMPB);
    EPWM_setActionQualifierAction(EPWM4_BASE, EPWM_AQ_OUTPUT_A,
                                  EPWM_AQ_OUTPUT_LOW,  EPWM_AQ_OUTPUT_ON_TIMEBASE_DOWN_CMPB);

    //
    // EPWM4B = u_GSa: on through t1, t2 and t3, off at the end of t3
    //
    EPWM_setActionQualifierAction(EPWM4_BASE, EPWM_AQ_OUTPUT_B,
                                  EPWM_AQ_OUTPUT_HIGH, EPWM_AQ_OUTPUT_ON_TIMEBASE_ZERO);
    EPWM_setActionQualifierAction(EPWM4_BASE, EPWM_AQ_OUTPUT_B,
                                  EPWM_AQ_OUTPUT_LOW,  EPWM_AQ_OUTPUT_ON_TIMEBASE_DOWN_CMPB);

    // Start counting
    EPWM_setTimeBaseCounterMode(EPWM4_BASE, EPWM_COUNTER_MODE_UP_DOWN);
}

//
// End of File
//