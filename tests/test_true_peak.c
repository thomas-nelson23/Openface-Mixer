/* The true peak meter's oversampling (engine/true_peak.h) on tones whose real peak is known. */
#include <stdio.h>

#include "../engine/true_peak.h"

static int failed;

static void check(const char *what, double got, double want, double within)
{
	if (fabs(got - want) > within) {
		fprintf(stderr, "FAIL %s: %g, not %g\n", what, got, want);
		failed = 1;
	}
}

/* Highest sample and true peak (dBFS) of a full-scale sine, freq in cycles per sample. The first
 * blocks, where the tone starts abruptly, don't count. */
static void tone(double freq, double phase, int oversample, double *sample, double *true_peak)
{
	struct true_peak s = { .silent = true };
	float in[TP_BLOCK], high = 0.0f, tp = 0.0f;
	for (int b = 0; b < 200; b++) {
		for (int n = 0; n < TP_BLOCK; n++)
			in[n] = (float)sin(2.0 * M_PI * (freq * (b * TP_BLOCK + n)) + phase);
		float v = tp_block(&s, in, oversample);
		for (int n = 0; b >= 2 && n < TP_BLOCK; n++)
			high = fabsf(in[n]) > high ? fabsf(in[n]) : high;
		if (b >= 2 && v > tp)
			tp = v;
	}
	*sample = 20.0 * log10(high);
	*true_peak = 20.0 * log10(tp);
}

int main(void)
{
	double sample, tp;
	float in[TP_BLOCK] = { 0 };
	struct true_peak s = { .silent = true };

	tp_init();
	/* the classic case: a quarter of the sample rate, sampled 45 degrees off its peaks */
	tone(0.25, M_PI / 4.0, 4, &sample, &tp);
	check("fs/4 sample peak", sample, -3.01, 0.01);
	check("fs/4 true peak", tp, 0.0, 0.1);
	/* 1 kHz at 48 kHz, and tones up to 20 kHz: BS.1770 meters read within +0.2/-0.4 dB */
	for (int hz = 1000; hz <= 20000; hz += 500) {
		char what[32];
		snprintf(what, sizeof(what), "%d Hz", hz);
		tone(hz / 48000.0, 0.3, 4, &sample, &tp);
		check(what, tp, -0.1, 0.3);
		/* the higher rates need less: the same points are closer together */
		tone(hz / 96000.0, 0.3, tp_oversample(96000), &sample, &tp);
		check(what, tp, -0.1, 0.35);
		tone(hz / 192000.0, 0.3, tp_oversample(192000), &sample, &tp);
		check(what, tp, -0.1, 0.4);
	}

	check("oversampling at 44.1 kHz", tp_oversample(44100), 4, 0);
	check("oversampling at 48 kHz", tp_oversample(48000), 4, 0);
	check("oversampling at 88.2 kHz", tp_oversample(88200), 2, 0);
	check("oversampling at 176.4 kHz", tp_oversample(176400), 1, 0);

	check("silence", tp_block(&s, in, 4), 0.0, 0.0);
	in[TP_BLOCK - 1] = 0.5f;
	check("a sample is a true peak too", tp_block(&s, in, 4), 0.5, 0.0);
	in[TP_BLOCK - 1] = 0.0f;
	check("the next block carries on from it", tp_block(&s, in, 4) > 0.3f, 1.0, 0.0);
	check("then silence again", tp_block(&s, in, 4), 0.0, 0.0);
	if (!failed)
		printf("true peak: ok\n");
	return failed;
}
