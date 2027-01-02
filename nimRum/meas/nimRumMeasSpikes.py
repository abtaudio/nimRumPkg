#!/usr/bin/env python3

# Copyright (C) 2021-2027 AbtAudio AB
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# As a special exception, you may link this program with the nimRumLib
# shared libraries (libNimRumTx_ct.so, libNimRumRx_ct.so) provided by
# AbtAudio AB without those libraries being subject to the GPL-3.0.

import collections
import multiprocessing
import os
import statistics
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import wavio

from nimRum.meas import nimRumMeasJitter

# Largest step in synchDiffTime_us, between one accepted sample and the next,
# that can still be one continuous measurement of the same speaker pair.
#
# A step larger than this means the two channels latched onto different spike
# events, so the sample is not a measurement of anything. The clean and
# mispaired populations are separated by orders of magnitude, so the exact
# threshold is not critical: anything from a couple of hundred microseconds to
# several milliseconds separates them. A mispaired sample left in the running
# mean drags it far off the true value.
MISPAIR_STEP_LIMIT_US = 200

# Companion to the step limit above. The step test compares against the PREVIOUS
# sample, suspect or not, so it flags the jump INTO a mispair and then accepts
# the plateau after it: once the series sits far from the truth, consecutive
# samples differ by a few us and pass. This is the same judgement - the
# measurement itself, not pairDist_us - only integrated: how far is the level
# from where the series has been sitting.
#
# A mispair is orders of magnitude out against tens of us of real wander, so the
# threshold is not critical. A genuine excursion larger than this is also
# marked, which is acceptable: nothing is discarded irreversibly, the raw value
# stays in the log carrying its reason, exactly as for the step test.
MISPAIR_LEVEL_LIMIT_US = 2000

# Window used to establish where the series is sitting. Long enough to be
# unaffected by a single outlier, short enough to follow real slow wander.
#
# The reference is built from EVERY sample, accepted or not. Taking it from the
# accepted series instead is self-perpetuating: a burst of bad samples accepted
# before the window fills locks the reference onto the wrong level, after which
# the gate rejects correct samples indefinitely. A raw reference cannot latch;
# if the measurement genuinely relevels, the reference follows within half a
# window.
MISPAIR_LEVEL_WINDOW = 60

# The timescale plot (TDEV / peak-to-peak against tau) needs far more history
# than the time plot: the error that matters sits at minutes to an hour, and
# reading an hour-scale point needs several hours of record. So it keeps its own
# buffer, independent of maxTime_sec, at one float pair per spike (~1.4 MB/day).
JITTER_KEEP_S = 24 * 3600
JITTER_WINDOWS = ((3600, "last 1 h"), (6 * 3600, "last 6 h"), (24 * 3600, "last 24 h"))
JITTER_MIN_SAMPLES = 300      # below this a window is not plotted

class NIMRUM_MEAS_SPIKES():
    """Spike-pair timing measurement between two ADC channels.

    ON THE PRINTED STATISTICS - do your own maths
    -------------------------------------------------------------------------
    Only ONE printed column is a raw measurement: synchDiffTime_us, the spike
    separation between the two channels. Compute whatever you need from that,
    over the period you care about. The rest are convenience values with
    surprising windows, kept because they are useful at the console but not
    meant to be quoted:

    * Mean - a running mean over the RETAINED window, whose length is not a
      fixed number you can look up. It is nominally maxTime_sec (default 200 s),
      but _limitdata() drops one sample per add() once that is exceeded,
      including on calls that produced no sample - so under heavy rejection or
      dropout the window collapses towards its 20-sample floor. It also stays
      polluted for a long time after any change to levels, cabling or devices,
      and nothing in the output says how many samples it currently spans. It
      excludes mispaired samples.

    * pairDist_us - how far apart the two spike indices sat inside the same
      capture buffer. Useful for spotting a gross wiring or level problem, but
      NOT a mispairing test: both indices come from one buffer, so a pair can be
      mutually consistent and still be the wrong event.

    * N - a monotonic counter of accepted samples, for de-duplicating when a
      reader polls the log rather than following it.

    So: take synchDiffTime_us, decide your own window, and compute mean,
    median and spread yourself.

    No first-difference column is printed. The per-channel interval deviations
    both subtract the same expected interval, so their difference R-L is the
    first difference of synchDiffTime_us: averaged over a run it goes to ~0
    whatever the offset is, and it is easily misread as a level. It is used
    internally as the per-sample validity test (MISPAIR_STEP_LIMIT_US), which
    marks a sample SUSPECT and keeps it out of the mean, the plot and the .npy.

    A SUSPECT line carries its reason and is excluded from the series. Skip those
    lines when parsing; the accepted lines need no further gating.
    """


    def __init__(self, capRate=48000, maxTime_sec=200, maxDiff_us=250 * 1000,
                 maxInt=1, resultFolder=None, trigPeakFrac=0.25, trigDecay=0.98,
                 quietWarn_sec=60.0, verbose=False, strictSquare=True):
        # maxDiff_us = 250 ms is the pairing gate. Spikes are emitted once per
        # second and a working system is synchronised to microseconds, so two
        # spikes found in the same capture buffer more than a quarter of a
        # second apart cannot be the same event. It is a necessary condition,
        # not a sufficient one - a mispair can still read a small distance,
        # which is why MISPAIR_STEP_LIMIT_US stays alongside it - but with a
        # 1 s spike period there is no legitimate sample it can reject.
        #
        # Do not derive this bound from median(diff(rXArr)): rXArr holds a
        # position WITHIN the capture buffer, so its consecutive differences are
        # near zero rather than the ~1 s spike interval, and the bound would
        # come out tiny.
        #
        # strictSquare=True is the strict "middle of square" validation: EVERY
        # sample in the window must have the expected sign. Relaxing it to
        # all-but-one admits exactly the transitions where argmax(gradient) is
        # ambiguous between two adjacent samples - and then the walk-back lands
        # one sample out, putting a whole-sample (20.8 us at 48 kHz) error into
        # the reported crossing. Set False for the relaxed behaviour, to A/B
        # the same audio both ways.
        # verbose=True enables the per-candidate rejection prints. At fractions
        # of a line per second they can come to a quarter of a multi-day log,
        # one message repeated. Every one of them is already counted in
        # rejectCounts and summarised at each store, so nothing is lost by
        # default; turn this on when changing the detector itself.
        #
        # Volume is not only a readability problem. A measurement host can be a
        # very small board, and a print storm can starve the capture loop.
        self.verbose = verbose
        self.capRate = capRate

        # Pair-distance bound in us, or None for no limit. Samples beyond it are
        # not silently dropped: the distance is printed and the drop counted
        # (rejectCounts["pairFar"]), because an uncounted fixed bound close to
        # the signal would shape the distribution without anyone noticing.
        # Mispairing is decided by MISPAIR_STEP_LIMIT_US instead, whose clean
        # and mispaired populations are separated by orders of magnitude.
        self.maxDiff_us = maxDiff_us
        self.strictSquare = strictSquare

        # Trigger level, relative to the peak envelope this channel has recently
        # been showing rather than to full scale.
        #
        # Two simpler designs do not work:
        #
        # 1. A fixed fraction of full scale (e.g. maxInt/500). The spike shares
        #    the volume-controlled output path with the music, so turning the
        #    volume down puts the spike under the bar and every buffer becomes
        #    "just noise" - a long run can quietly stop measuring while the
        #    service still looks healthy.
        #
        # 2. peak > median(|x|) * factor, i.e. SNR against the buffer's own
        #    "noise floor". When the channel carries MUSIC as well as the
        #    spike, the median is program material, the spike sits only a few
        #    times above it, and a x10 factor rejects every buffer. The median
        #    is not a noise floor whenever anything else is playing.
        #
        # What works is neither absolute nor content-relative but *history*
        # relative: reject a buffer only if its peak is far below the peak
        # envelope recently seen on this channel. A level change moves the
        # envelope with it, so it cannot silence the measurement; an empty or
        # disconnected channel drops well under it and is still rejected. Being
        # permissive here is safe because level is not what identifies a spike -
        # the bipolar "middle of square" shape check below, the pair distance and
        # the mispair gates all still apply.
        self.trigPeakFrac = trigPeakFrac
        self.trigDecay = trigDecay
        self.refPeak = {}
        # Its ONLY job is to stop the threshold being 0 on digital silence, so it
        # has to be negligible against any real signal. Do not scale it to
        # something like maxInt/20000: callers pass maxInt as int32 full scale
        # while the spike peaks far below that, so anything derived from full
        # scale rejects everything.
        self.trigAbsFloor = max(1.0, maxInt / 1e9)

        self.synchDiff_X = np.array([])
        self.synchDiff_Y = np.array([])
        # Raw level history for the mispair LEVEL gate. Every sample enters
        # it, accepted or not, so the gate cannot latch - see
        # MISPAIR_LEVEL_WINDOW.
        self.levelHist = collections.deque(maxlen=MISPAIR_LEVEL_WINDOW)
        self.rXArr = np.array([])
        self.lXArr = np.array([])

        self.maxTime_sec = maxTime_sec # To limit size of stored data
        self.currentTime_sec = 0.0
        # _limitdata() rebases synchDiff_X to its first kept sample; this keeps
        # the total, so the jitter buffer below has a time axis that never moves.
        self.timeBase_sec = 0.0
        self.jitterT = collections.deque()
        self.jitterY = collections.deque()
        self.jitterProc = None

        self.storeInterval_sec = 10*60

        self.plotTitle = "Synch Diff - Px VS Py"
        plotFileName = self.plotTitle.replace(" ", "_") + ".pdf"
        if resultFolder is None:
            resultFolder = str(Path.home())
        self.plotFileName = os.path.join(resultFolder, plotFileName)
        self.jitterFileName = os.path.join(
            resultFolder, self.plotTitle.split(" - ")[0].replace(" ", "_") + "_-_Jitter.pdf")
        self.plotLabel = "Px VS Py"

        self.lastStorageTime = time.time()
        self.sampleN = 0

        # storeResult() renders a PDF and writes a .npy from inside the capture
        # path, which on a small board takes long enough to starve the PortAudio
        # callback — "Got callback status:input overflow" in the log. Samples are
        # dropped, so the very next inter-spike interval spans the gap and the
        # pair latches onto different spike events — drawn into the plot at full
        # height, it compresses a real signal into a flat line at zero.
        #
        # The sample after a store is therefore suspect by construction, whether
        # or not the interval test happens to catch it.
        self.storeGap = False

        # Why nothing is coming out, when nothing is coming out. A long run must
        # not be able to stop producing samples and still look healthy, so every
        # rejection path is counted and a warning is printed while the drought
        # lasts rather than once at the end.
        self.quietWarn_sec = quietWarn_sec
        self.lastAcceptTime = time.time()
        self.lastQuietWarnTime = 0.0
        self.rejectCounts = {
            "noise": 0,       # peak did not stand above the noise floor
            "noSpike": 0,     # no clean bipolar edge found
            "pairFar": 0,     # pair distance beyond maxDiff_us
            "mispair": 0,     # step in the measurement itself, see MISPAIR_STEP_LIMIT_US
            "suspect": 0,     # channels latched onto different spikes; printed,
                              # but kept out of the plotted/stored series
        }
        # Snapshot of rejectCounts at the previous store, so the periodic summary
        # can report the interval as well as the running total. A total alone
        # cannot distinguish "it was bad for ten minutes at the start" from
        # "it is bad right now", which is the question being asked of it.
        self.rejectCountsAtLastReport = dict(self.rejectCounts)
        self.acceptedAtLastReport = 0

    def _warnIfQuiet(self):
        """Print a warning while no samples are being accepted.

        Silence here is indistinguishable from a healthy idle system unless it
        says so, and a long run could otherwise be lost unnoticed.
        """
        quiet_sec = time.time() - self.lastAcceptTime
        if quiet_sec < self.quietWarn_sec:
            return
        if (time.time() - self.lastQuietWarnTime) < self.quietWarn_sec:
            return
        self.lastQuietWarnTime = time.time()
        print("WARNING: no accepted spike pair for {:.0f}s. "
              "Rejections since start: noise={} noSpike={} pairFar={} mispair={} "
              "suspect={}. N={} - check the output level and the cabling.".format(
                  quiet_sec, self.rejectCounts["noise"],
                  self.rejectCounts["noSpike"], self.rejectCounts["pairFar"],
                  self.rejectCounts["mispair"], self.rejectCounts["suspect"],
                  self.sampleN))

    def _reportRejections(self):
        """One line per store with what was rejected, as interval and total.

        This replaces per-candidate prints. Rejections are normal and
        expected - the detector sees every capture buffer, most of which hold no
        spike - so what matters is the rate and whether it is changing, not each
        event. `int` is the count since the previous report.
        """
        d = {k: self.rejectCounts[k] - self.rejectCountsAtLastReport.get(k, 0)
             for k in self.rejectCounts}
        acceptedInt = self.sampleN - self.acceptedAtLastReport

        print("Store {}s: accepted int={} tot={} | rejected int "
              "noise={} noSpike={} pairFar={} mispair={} suspect={} | tot "
              "noise={} noSpike={} pairFar={} mispair={} suspect={}".format(
                  self.storeInterval_sec, acceptedInt, self.sampleN,
                  d["noise"], d["noSpike"], d["pairFar"], d["mispair"], d["suspect"],
                  self.rejectCounts["noise"], self.rejectCounts["noSpike"],
                  self.rejectCounts["pairFar"], self.rejectCounts["mispair"],
                  self.rejectCounts["suspect"]))

        self.rejectCountsAtLastReport = dict(self.rejectCounts)
        self.acceptedAtLastReport = self.sampleN

    def storeResult(self):
        if len(self.synchDiff_X) == 2:
            print("No result to store")
            return

        ax1 = plt.subplot(111)
        ax1.clear()

        ax1.plot(self.synchDiff_X, self.synchDiff_Y, label=self.plotLabel,
                 color="black")#, marker=".")

        ax1.set_title(self.plotTitle)
        ax1.set_xlabel("Time [s]")
        ax1.set_ylabel("Channel accuracy [us]")

        # Autoscale to the bulk of the data, not to its extremes. One 0.5 s
        # excursion on an unclipped axis compresses a real +-100 us trace into a
        # flat line at zero — which is exactly how a plot can hide a good result
        # behind a couple of bad samples. Outliers are still drawn, they just
        # cannot dictate the scale, and the count goes in the title so nothing is
        # silently cropped.
        #
        # Median +- k*IQR, not percentiles: a percentile bound is only as robust
        # as the sample count allows, and a high percentile of a small sample
        # containing one wild value still lands on the wild value. IQR does not
        # care how few samples there are.
        y = np.asarray(self.synchDiff_Y, dtype=float)
        y = y[np.isfinite(y)]
        if y.size >= 10:
            q25, q50, q75 = np.percentile(y, [25.0, 50.0, 75.0])
            pad = max(50.0, 3.0 * (q75 - q25))
            lo, hi = q50 - pad, q50 + pad
            clipped = int(np.count_nonzero((y < lo) | (y > hi)))
            ax1.set_ylim(lo, hi)
            if clipped:
                ax1.set_title("{}  ({} of {} samples outside axis)".format(
                    self.plotTitle, clipped, y.size))

        plt.savefig(self.plotFileName, format="pdf", bbox_inches="tight")

        npyFileName = self.plotFileName+'.npy'
        with open(npyFileName, 'wb') as f:
            np.save(f, self.synchDiff_X)
            np.save(f, self.synchDiff_Y)

        print("Stored: {} and {}".format(self.plotFileName, npyFileName))
        self._storeJitter()

    def _keepForJitter(self, t_sec, y_us):
        """Append one accepted sample to the jitter buffer, dropping what is too old."""
        self.jitterT.append(t_sec)
        self.jitterY.append(y_us)
        while self.jitterT and (t_sec - self.jitterT[0]) > JITTER_KEEP_S:
            self.jitterT.popleft()
            self.jitterY.popleft()

    def _storeJitter(self):
        """Render the timescale plot in a child process.

        Not in this process: storeResult() already runs inside the capture path
        and starves the audio callback while it renders (see storeGap). A day of
        samples is far more work than the time plot, so it is forked onto
        another core at low priority, and skipped if the previous one is still
        running rather than queued.
        """
        if self.jitterProc is not None and self.jitterProc.is_alive():
            print("Jitter plot: previous render still running, skipped")
            return
        if len(self.jitterT) < JITTER_MIN_SAMPLES:
            return
        ctx = multiprocessing.get_context("fork")
        self.jitterProc = ctx.Process(
            target=_renderJitter,
            args=(self.jitterFileName, np.array(self.jitterT), np.array(self.jitterY),
                  self.plotTitle),
            daemon=True,
        )
        self.jitterProc.start()

    def _limitdata(self):
        """
        Just keep latest latest self.maxTime_sec seconds
        In case not spikes detected for a long time, or at least 20 data points
        """
        while (self.currentTime_sec > self.maxTime_sec) and (len(self.synchDiff_X) > 20):
            self.timeBase_sec += self.synchDiff_X[0]
            self.currentTime_sec -= self.synchDiff_X[0]
            self.synchDiff_X -= self.synchDiff_X[0]

            self.synchDiff_X = np.delete(self.synchDiff_X, 0)
            self.synchDiff_Y = np.delete(self.synchDiff_Y, 0)

            self.rXArr = np.delete(self.rXArr, 0)
            self.lXArr = np.delete(self.lXArr, 0)

    def _pairDistLimitSamples(self):
        """Largest allowed pair distance in samples, or None for no limit.

        Defaults to 250 ms (see __init__).

        Do not derive this bound from "half the observed spike interval" via
        median(diff(rXArr)): rXArr holds `(idx + frac) * time_per_sample`, a
        position *within the capture buffer*, not a point on an absolute
        timeline. Its consecutive differences are a small near-zero quantity,
        not the ~1 s spike interval, so such a bound comes out tiny and rejects
        about half of all pairs. A silent fixed bound is equally wrong in the
        other direction: it truncates the distribution without saying so,
        which is why drops here are printed and counted.

        Both indices necessarily come from the same capture buffer, so "is this
        one spike event" cannot be decided from their distance. It is decided from
        the step in the measurement itself - MISPAIR_STEP_LIMIT_US in add(), whose
        clean and mispaired populations are separated by orders of magnitude.
        pairDist_us is still printed, but as a wiring/level sanity value only: it
        can read 0 even on a known-mispaired sample.
        """
        if self.maxDiff_us is None:
            return None
        return (self.maxDiff_us * self.capRate) / 1000000

    def add(self, indata):
        capR = indata[:,0]
        capL = indata[:,1]

        capRIdx = self._find_spike(capR, "R")
        capLIdx = self._find_spike(capL, "L")

        if capRIdx is None or capLIdx is None:
            self.currentTime_sec += float(len(capR)) / float(self.capRate)
            self._limitdata()
            self._warnIfQuiet()
            return

        # Pair distance. Reported on every accepted line so the "same spike
        # event?" judgement can be made downstream, where it is reversible.
        sample_diff = abs(capRIdx - capLIdx)
        pairDist_us = (float(sample_diff) * 1000000.0) / float(self.capRate)

        max_allowed_diff = self._pairDistLimitSamples()
        if max_allowed_diff is not None and sample_diff > max_allowed_diff:
            # Beyond half a spike interval the two channels cannot be shown to be
            # the same event, so this one really is unusable — but it is counted.
            self.rejectCounts["pairFar"] += 1
            print("Spike pair too far apart: {} samples ({:.0f} us, max {}) "
                  "[pairFar={}]".format(sample_diff, pairDist_us,
                                        int(max_allowed_diff),
                                        self.rejectCounts["pairFar"]))
            self.currentTime_sec += float(len(capR)) / float(self.capRate)
            self._limitdata()
            self._warnIfQuiet()
            return

        # Sub-sample zero-crossing interpolation for both channels
        rX_us = self._zero_crossing_us(capR, capRIdx)
        lX_us = self._zero_crossing_us(capL, capLIdx)

        synchDiff_us = rX_us - lX_us

        # Raw level history for the LEVEL gate below. Appended for EVERY sample,
        # accepted or not, so the reference tracks the measurement rather than
        # the accepted subset and the gate cannot latch.
        self.levelHist.append(synchDiff_us)

        suspect = False
        suspectReason = ""

        # Validate: reject if inter-spike interval deviates too much from expected
        if len(self.rXArr) > 3:
            expected_interval = np.median(np.diff(self.rXArr))
            rInterval = rX_us - self.rXArr[-1]
            lInterval = lX_us - self.lXArr[-1]
            rD = rInterval - expected_interval
            lD = lInterval - expected_interval

            # A single-channel interval jump means the two channels latched onto
            # different spike events, so this sample's synchDiff is meaningless.
            # It is REPORTED, not rejected.
            #
            # Rejecting here would be wrong twice over. It throws the sample
            # away irreversibly at capture time, when the same judgement can be
            # made from the step in the measurement - and it self-perpetuates,
            # because a rejected sample is not appended to rXArr, so the next
            # interval spans two capture buffers and re-trips the gate. Once
            # tripped it would stay tripped until the process restarted, while
            # still printing plausible-looking numbers.
            #
            # So the sample is still kept in rXArr/lXArr and still printed; it
            # only stays out of the mean, the plot and the .npy, via `suspect`.
            # Nothing is discarded irreversibly - the raw value stays in the
            # log, marked.
            #
            # rD - lD is the step in synchDiffTime_us since the previous
            # sample: expected_interval cancels, leaving
            # (rX - lX) - (rX_prev - lX_prev). That is why it is the right
            # discriminator and pairDist_us is not - both spike indices come from
            # the same capture buffer, so a pair can be mutually consistent and
            # still belong to the wrong event, reading a small pairDist_us while
            # being the wrong event.
            #
            # Testing each channel's deviation against expected_interval
            # separately would only fire when ONE channel jumped, and would miss
            # events that moved both channels.
            step_us = abs(rD - lD)
            if step_us > MISPAIR_STEP_LIMIT_US:
                self.rejectCounts["mispair"] += 1
                if self.verbose:
                    print("Mispair: measurement stepped {:.0f} us (limit {}) "
                          "- suspect sample".format(step_us, MISPAIR_STEP_LIMIT_US))
                suspect = True
                suspectReason = "mispair, stepped {:.0f} us".format(step_us)

            # LEVEL test, the companion to the step test above. The step test
            # compares against the previous sample whether or not it was
            # suspect, so it cannot see a mispair that PERSISTS - see the comment
            # at MISPAIR_LEVEL_LIMIT_US. Checking the level against where the
            # accepted series has been sitting closes that.
            if not suspect and len(self.levelHist) >= MISPAIR_LEVEL_WINDOW:
                levelRef = float(np.median(self.levelHist))
                level_us = abs(synchDiff_us - levelRef)
                if level_us > MISPAIR_LEVEL_LIMIT_US:
                    self.rejectCounts["mispair"] += 1
                    if self.verbose:
                        print("Mispair: level {:.0f} us from the series "
                              "(limit {}) - suspect sample".format(
                                  level_us, MISPAIR_LEVEL_LIMIT_US))
                    suspect = True
                    suspectReason = "mispair, level {:.0f} us off".format(
                        level_us)

            meanY = statistics.mean(self.synchDiff_Y) if len(self.synchDiff_Y) else 0.0
        else:
            meanY = 0.0

        if self.storeGap:
            # Suspect by construction: the previous pass wrote the PDF/npy and
            # starved the capture. Do not rely on the mispair gate to notice.
            if self.verbose:
                print("First sample after a file store - suspect by construction")
            suspect = True
            suspectReason = "first after file store"
            self.storeGap = False

        # rXArr/lXArr get the sample even when it is suspect, deliberately.
        # Withholding it would make the gate self-perpetuating: a missing entry
        # makes the NEXT interval span two capture buffers, which re-trips the
        # test, and once tripped it would stay tripped until the process
        # restarted. Interval continuity must not depend on whether a sample was
        # usable.
        self.rXArr = np.append(self.rXArr, rX_us)
        self.lXArr = np.append(self.lXArr, lX_us)

        sTimeInt = int(np.round(synchDiff_us))

        if suspect:
            # Printed, so the log keeps the full raw record and nothing is hidden
            # — but kept out of synchDiff_X/Y, which feed the plot, the .npy and
            # the running mean. A mispaired sample is not a measurement of
            # anything, and at ~0.5 s it dwarfs the +-100 us signal on the plot.
            self.rejectCounts["suspect"] += 1
            print("synchDiffTime_us: {:4d}  SUSPECT ({}) pairDist_us:{:5.0f} "
                  "[suspect={}]".format(sTimeInt, suspectReason, pairDist_us,
                                        self.rejectCounts["suspect"]))
            self.currentTime_sec += float(len(capR)) / float(self.capRate)
            self._limitdata()
            self._maybeStore()
            return

        timestamp_sec = self.currentTime_sec + float(capRIdx) / float(self.capRate)
        self.synchDiff_X = np.append(self.synchDiff_X, timestamp_sec)
        self.synchDiff_Y = np.append(self.synchDiff_Y, synchDiff_us)
        self._keepForJitter(self.timeBase_sec + timestamp_sec, synchDiff_us)

        self.sampleN += 1
        self.lastAcceptTime = time.time()
        print("synchDiffTime_us: {:4d}  Mean: {:4.0f} pairDist_us:{:5.0f} N:{}".format(
            sTimeInt, np.round(meanY), pairDist_us, self.sampleN))

        self.currentTime_sec += float(len(capR)) / float(self.capRate)
        self._limitdata()
        self._maybeStore()

    def _maybeStore(self):
        """Store on schedule, and flag that the next sample crossed a capture gap."""
        if (self.lastStorageTime + self.storeInterval_sec) < time.time():
            self._reportRejections()
            self.storeResult()
            self.lastStorageTime = time.time()
            self.storeGap = True


    def _find_spike(self, channel, chName="?"):
        """Find a single spike in a channel buffer.

        Returns the sample index of the last negative sample before the
        zero-crossing (rising edge), or None if no valid spike found.
        """
        # Reject buffers whose peak is far below what this channel has recently
        # been producing. See the reasoning in __init__ — neither an absolute
        # level nor an SNR against the buffer median works here.
        peak = float(np.max(np.abs(channel.astype(np.float64))))
        ref = max(peak, self.refPeak.get(chName, 0.0) * self.trigDecay)
        self.refPeak[chName] = ref
        threshold = max(ref * self.trigPeakFrac, self.trigAbsFloor)
        if peak < threshold:
            self.rejectCounts["noise"] += 1
            if self.verbose:
                print("Just noise? {} peak:{:.0f} < {:.0f} (refPeak:{:.0f} x{:.2f}) "
                      "[noise={}]".format(chName, peak, threshold, ref,
                                          self.trigPeakFrac,
                                          self.rejectCounts["noise"]))
            return None

        # Find steepest rising edge (max positive gradient)
        grad = np.gradient(channel.astype(np.float64))
        idx = int(np.argmax(grad))

        # Walk back to find last negative sample before zero-crossing
        while idx > 0 and channel[idx] > 0:
            idx -= 1

        if idx == 0:
            self.rejectCounts["noSpike"] += 1
            if self.verbose:
                print("Max gradient at fishy position (walked back to sample 0)")
            return None

        # Validate: must be a clean bipolar transition
        # (negative samples before, positive samples after)
        w = min(10, idx, len(channel) - idx - 2)
        if self.strictSquare and w < 10:
            # A full 10-sample window is required on both sides, so a spike too
            # near a buffer edge is rejected rather than judged on a short
            # window. At w=3 the relaxed test only asks for 2 of 3 samples to
            # have the right sign, which is no test at all.
            self.rejectCounts["noSpike"] += 1
            if self.verbose:
                print("Spike too close to buffer edge for a strict window "
                      "(w={})".format(w))
            return None
        if w < 3:
            self.rejectCounts["noSpike"] += 1
            if self.verbose:
                print("Spike too close to buffer edge (window {})".format(w))
            return None

        num_high = int(np.sum(channel[idx + 1:idx + w + 1] >= 0))
        num_low = int(np.sum(channel[idx - w:idx] < 0))

        needed = w if self.strictSquare else (w - 1)
        if num_high < needed or num_low < needed:
            self.rejectCounts["noSpike"] += 1
            if self.verbose:
                print("Failed 'middle of square' check. L/H: {}/{} need {} of "
                      "{}".format(num_low, num_high, needed, w))
            return None

        return idx

    def _zero_crossing_us(self, channel, idx):
        """Compute sub-sample zero-crossing time in microseconds.

        Linear interpolation between channel[idx] (negative) and
        channel[idx+1] (positive).
        """
        time_per_sample = 1000000.0 / float(self.capRate)
        y0 = float(channel[idx])
        y1 = float(channel[idx + 1])
        if abs(y1 - y0) > 0:
            frac = -y0 / (y1 - y0)
        else:
            frac = 0.0
        return (idx + frac) * time_per_sample




def _renderJitter(path, t_sec, y_us, title):
    """Child process: TDEV and peak-to-peak per window, written to path."""
    try:
        os.nice(10)
        results = []
        prev_span = 0.0
        for length_s, label in JITTER_WINDOWS:
            keep = t_sec >= (t_sec[-1] - length_s)
            if keep.sum() < JITTER_MIN_SAMPLES:
                continue
            span = float(t_sec[keep][-1] - t_sec[keep][0])
            if span < 1.5 * prev_span:
                continue          # no more history than the shorter window
            prev_span = span
            r = nimRumMeasJitter.analyse(t_sec[keep], y_us[keep])
            results.append(("{} ({:.1f} h)".format(label, span / 3600.0), r))
        if results:
            nimRumMeasJitter.plot(path, results, title + " - timing error per timescale")
            print("Stored: {}".format(path))
    except Exception as e:  # a failed plot must never take the measurement down
        print("Jitter plot failed: {}".format(e))


def main():
    import sys

    f = wavio.read(sys.argv[1])
    print("Opened: {} ({},{})".format(sys.argv[1], f.rate, f.sampwidth))

    o = NIMRUM_MEAS_SPIKES(capRate=f.rate)
    o.add(f.data)

    o.storeResult()
    plt.show()

if __name__ == '__main__':
    main()
