/******************************************************************************
 * Copyright (C) 2021-2027 AbtAudio AB
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program. If not, see <https://www.gnu.org/licenses/>.
 *
 * As a special exception, you may link this program with the nimRumLib
 * shared libraries (libNimRumTx_ct.so, libNimRumRx_ct.so) provided by
 * AbtAudio AB without those libraries being subject to the GPL-3.0.
 ******************************************************************************/

(function() {
    'use strict';

    var ALSA_BUFFER_US = 40000; // Fallback if RX hasn't reported yet

    var clientGridEl = document.getElementById('client-grid');

    var rxState = window.nimRumRxState;

    // Network ring: 4 levels (0=poor, 1=marginal, 2=good, 3=excellent)
    var netRingColors = rxState.NET_RING_COLORS;
    var netRingNames = rxState.NET_RING_NAMES;

    // Wrap value in red if it's preventing "best" level
    // Three states: `bad` is red, `warn` is amber, so "just past the target" does
    // not look the same as "far out".
    function val(text, bad, warn) {
        if (bad) return '<span class="metric-val metric-bad">' + text + '</span>';
        if (warn) return '<span class="metric-val metric-warn">' + text + '</span>';
        return '<span class="metric-val">' + text + '</span>';
    }

    /* Cumulative counters need "is it happening now", not "has it ever happened".
     *
     * add/rem/haltedFill/srcUnderrun/srcOverflow are all totals that TX accumulates
     * and does not clear on its own - they survive an RX restart and only go away
     * when TX restarts or the user presses Reset counters. Colouring them on
     * `> 0` would leave the field red for the life of the process after a single
     * transient - which tells the reader nothing and trains them to ignore the colour.
     * Diff against the previous poll instead: amber only while the count is actually
     * moving. The total stays on screen as the record.
     */
    /* Colour a value by the grade IT ALONE implies, from rxstate's NET_LIMITS. So a
     * red Signal is exactly why the ring is red, and the legend needs no separate
     * rule. Grade 3 renders plain: the field is not holding the device back. */
    function netVal(text, kind, value) {
        var g = rxState.netFieldGrade(kind, value);
        if (g >= 3) return '<span class="metric-val">' + text + '</span>';
        return '<span class="metric-val" style="color:' + netRingColors[g]
             + ';font-weight:600">' + text + '</span>';
    }

    var prevCounters = {};
    function rising(key, value) {
        var prev = prevCounters[key];
        prevCounters[key] = value;
        return (prev !== undefined) && (value > prev);
    }

    /* Length of the day-long window actually covered: "1.5 h" until a full day is
     * in, then "24 h". One helper so every row labels it the same way. */
    function spanLabel(coveredS) {
        var h = coveredS / 3600;
        return (h >= 23.5) ? '24 h' : (h.toFixed(1) + ' h');
    }

    function poll() {
        fetch('/api/status')
            .then(function(r) { return r.json(); })
            .then(render)
            .catch(function() { render({txOnline: false}); });
    }

    function render(data) {
        /* TX reports whether its library provides full diagnostics. Without them
         * the developer-only rows are hidden rather than shown as zeros. */
        var fullDiag = (data.fullDiagnostics !== false);
        if (!data.txOnline) {
            clientGridEl.innerHTML = '<div class="client-card tx-card paused"><div class="client-header"><span class="client-name">TX</span><span class="client-state">Offline</span></div></div>';
            return;
        }

        var latUs = data.latency_us || 0;

        var clients = data.clients || [];
        var connected = clients.filter(function(c) { return !c.paused; }).length;

        var html = '';

        // SRC cards (all known sources, active one highlighted)
        var hasSource = (data.activeSourceId >= 0);
        var sources = data.sources || [];
        var srcLink = data.srcLinkStats || {};

        for (var si = 0; si < sources.length; si++) {
            var src = sources[si];
            var isActive = (src.id === data.activeSourceId);
            var srcSig = isActive ? (srcLink.signal || 0) : 0;
            var srcNetGrade = 3;
            if (srcSig) {
                if (srcSig < -80) srcNetGrade = 0;
                else if (srcSig < -70) srcNetGrade = 1;
                else if (srcSig < -60) srcNetGrade = 2;
            }
            var srcActiveClass = isActive ? '' : ' paused';
            html += '<div class="client-card src-card' + srcActiveClass + '">';
            html += '<div class="client-header">';
            html += '<span class="client-name">SRC: ' + (src.name || 'Source ' + src.id) + '</span>';
            if (isActive) {
                html += '<span class="client-state net-ring-badge" style="background:' + netRingColors[srcNetGrade] + '">Active</span>';
            } else {
                html += '<span class="client-state">Idle</span>';
            }
            html += '</div>';
            if (isActive) {
                html += '<div class="client-metrics">';
                html += '<span>Link</span>' + val(srcSig ? 'WiFi' : 'Wired/N/A', false);
                html += '<span>Signal</span>' + val(srcSig ? srcSig + ' dBm' : 'N/A', srcSig && srcSig < -60);
                html += '<span>Quality</span>' + val(srcSig ? (srcLink.quality || 0) + '/70' : 'N/A', false);
                html += '<span>TX Retries</span>' + val(srcSig ? (srcLink.txRetries || 0) : 'N/A', (srcLink.txRetries || 0) > 0);
                html += '<span>RX Errors</span>' + val(srcSig ? (srcLink.rxErrors || 0) : 'N/A', (srcLink.rxErrors || 0) > 0);

                // Latency is shown as two legs and their sum, never folded into one.
                // The TX->RX budget is sized from how good that link is; the source
                // FIFO is additive and depends on the source's own transport. The
                // total is what a listener actually hears, and matters for lip sync.
                var srcFifoUs = data.srcFifoLatencyUs || 0;
                var totalUs = data.totalLatencyUs || (latUs + srcFifoUs);
                html += '<span>FIFO depth</span>' + val((data.srcFifoCount || 0) + ' pkt', false);
                html += '<span>SRC buffer</span>' + val((srcFifoUs / 1000).toFixed(1) + ' ms', false);
                html += '<span>TX&rarr;RX latency</span>' + val((latUs / 1000).toFixed(0) + ' ms', false);
                html += '<span>Total latency</span>' + val((totalUs / 1000).toFixed(1) + ' ms', false);

                // Underrun injects silence, overflow throws audio away, and both can
                // happen in the same second, so both are shown.
                /* Totals since TX started - reset only in nimRumAudioSourceRx_init(),
                 * so never during a session. Note a SOURCE SWITCH necessarily adds
                 * underruns: the switch resets the FIFO and clears the pre-fill flag,
                 * so every read until the cushion is rebuilt counts one. A non-zero
                 * total after changing source is expected, not a fault. Coloured only
                 * while still rising. */
                var srcUnder = data.srcUnderrunCount || 0;
                var srcOver = data.srcOverflowCount || 0;
                html += '<span title="Total since TX started, never reset during a session. A source switch always adds some: it resets the FIFO and the pre-fill must be rebuilt, and every read until then counts an underrun. Coloured only while still rising.">Underruns (total)</span>'
                     + val(srcUnder, false, rising('srcUnder', srcUnder));
                html += '<span title="Total since TX started, never reset during a session. Overflow means the FIFO was full and captured audio was discarded. Coloured only while still rising.">Overflows (total)</span>'
                     + val(srcOver, false, rising('srcOver', srcOver));
                html += '</div>';
            }
            html += '</div>';
        }

        // If no sources at all
        if (sources.length === 0) {
            html += '<div class="client-card src-card paused">';
            html += '<div class="client-header">';
            html += '<span class="client-name">SRC</span>';
            html += '<span class="client-state">No sources</span>';
            html += '</div></div>';
        }

        // TX card
        var txLink = data.txLinkStats || {};
        var txSig = txLink.signal || 0;
        var txNetGrade = 3;
        if (txSig) {
            if (txSig < -80) txNetGrade = 0;
            else if (txSig < -70) txNetGrade = 1;
            else if (txSig < -60) txNetGrade = 2;
        }
        var txPpm = (data.txPPM || 0).toFixed(1);
        var txPausedClass = hasSource ? '' : ' paused';

        html += '<div class="client-card tx-card' + txPausedClass + '">';
        html += '<div class="client-header">';
        html += '<span class="client-name">TX</span>';
        if (hasSource) {
            html += '<span class="client-state net-ring-badge" style="background:' + netRingColors[txNetGrade] + '">' + netRingNames[txNetGrade] + '</span>';
        } else {
            html += '<span class="client-state">No source</span>';
        }
        html += '</div>';
        html += '<div class="client-metrics">';
        html += '<span>Source</span>' + val(hasSource ? (data.activeSourceName || 'Source ' + data.activeSourceId) : 'No source', !hasSource);
        /* The nimRumPkg version each source reports in its ping.
         *
         * Listed per source rather than for the active one because a source is
         * identified on the wire by sourceName while seenDevices is keyed by hostname,
         * and the two are not the same string. Worth showing at all because it is the
         * only confirmation TX gives that it accepted a source and which build it is
         * talking to — the thing you want when the source is one you wrote yourself.
         *
         * It is the PACKAGE version, not nimRumLib: a source links no nimRumLib. An
         * older source reports nothing and reads as "unknown".
         */
        var srcVers = (data.seenDevices || []).filter(function(d) {
            return (d.roles & 2) !== 0;
        }).map(function(d) {
            var v = d.libVersion;
            return d.hostName + ' ' + (v && v !== '0.0.0' ? v : 'unknown');
        });
        if (srcVers.length) {
            html += '<span>Source pkg</span>' + val(srcVers.join(', '), false,
                                                    srcVers.join(',').indexOf('unknown') >= 0);
        }
        html += '<span>Source PPM</span>' + val(txPpm, false);
        /* A source can be selected and still be gone: its FIFO stays empty, every
         * read underruns and txPPM reads exactly 0.00. The UI used to show that as
         * a healthy source playing silence. Red while the underruns keep rising. */
        var srcGone = hasSource && (data.txPPM === 0) && ((data.srcFifoCount || 0) === 0)
                      && rising('srcGoneUnder', data.srcUnderrunCount || 0);
        if (srcGone) {
            html += '<span title="The selected source sends no audio: FIFO empty, every read '
                 + 'underruns, source PPM exactly 0.00. Check the source device and its input.">'
                 + 'Source state</span>' + val('SELECTED BUT SILENT', true);
        }
        html += '<span>Latency</span>' + val((latUs / 1000).toFixed(0) + ' ms', false);
        /* Every receiver plays at the same latency_us, so the fleet is limited by
         * its worst receiver. Name it and the term, so the reason a lower latency
         * is not possible is visible: usually one receiver's Wi-Fi. */
        var fl = data.fleetLatency;
        if (fl && fl.limitedBy) {
            var flSpan = spanLabel(fl.coveredS);
            html += '<span title="Lowest latency every receiver could keep up with since they '
                 + 'locked (the time in brackets, at most 24 h), and the receiver and part '
                 + '(PCM or net) that set it.">'
                 + 'Fleet min latency (' + flSpan + ')</span>'
                 + val((fl.floorUs / 1000).toFixed(0) + ' ms, set by ' + fl.limitedBy
                       + ' (' + (fl.term === 'network' ? 'net' : 'PCM') + ')',
                       (latUs > 0) && (fl.floorUs > latUs));
            html += '<span title="Starvation summed over all receivers.">'
                 + 'Starvation 1 h / ' + flSpan + '</span>'
                 + val(fl.gaps1h + ' / ' + fl.gaps24h, fl.gaps1h > 0);
        }
        html += '<span>Clients</span>' + val(connected + ' / ' + clients.length, false);
        /* Every device that sends to TX takes a slot in its sender table, whether it
         * is configured or not - a spare board that is only switched on counts. When
         * the table is full, devices share slots and timing for some clients becomes
         * unreliable. Shown so that cause is visible instead of the system just
         * looking broken. Red while new overflows are still happening. */
        var st = data.senderTable;
        if (st && st.slots) {
            var stFullNow = rising('senderFull', st.fullCount || 0);
            html += '<span title="Devices sending to TX (configured or not) against the slots TX has for them. '
                 + 'Full: more devices on the network than TX can track - switch off unused boards.">Devices heard</span>'
                 + val(st.used + ' / ' + st.slots + (st.fullCount ? ' - TABLE FULL, switch off unused devices' : ''),
                       stFullNow, st.fullCount > 0);
        }
        html += '<span>Link</span>' + val(txSig ? 'WiFi' : 'Wired', false);
        html += '<span>Signal</span>' + val(txSig ? txSig + ' dBm' : 'N/A', txSig && txSig < -60);
        html += '<span>Quality</span>' + val(txSig ? (txLink.quality || 0) + '/70' : 'N/A', false);
        html += '<span>TX Retries</span>' + val(txSig ? (txLink.txRetries || 0) : 'N/A', (txLink.txRetries || 0) > 0);
        html += '<span>RX Errors</span>' + val(txSig ? (txLink.rxErrors || 0) : 'N/A', (txLink.rxErrors || 0) > 0);
        html += '</div></div>';

        // Speakers heading
        html += '<h2 class="section-heading">Speakers</h2>';

        // RX cards
        for (var i = 0; i < clients.length; i++) {
            var c = clients[i];
            var lost = rxState.isLost(c);
            // A lost device is dimmed like a paused one: in both cases nothing
            // is coming back and every metric shown is stale.
            var pausedClass = (c.paused || lost) ? ' paused' : '';
            var name = c.location || c.name || ('Client ' + i);
            if (c.name && c.location) name += ' (' + c.name + ')';
            var state = rxState.stateName(c);
            var stateColor = rxState.stateColor(c);

            var loss = c.nqLossPermille || 0;
            var burstMs = c.nqBurstMs || 0;
            var jitP95 = c.nqJitterP95 || 0;
            var jitMax = c.nqJitterMax || 0;
            var jitP95Ms = (jitP95 / 1000).toFixed(1);
            var jitMaxMs = (jitMax / 1000).toFixed(1);
            var alsaBufUs = (c.alsaBufferMs || 0) > 0 ? c.alsaBufferMs * 1000 : ALSA_BUFFER_US;
            /* How low latency_us could be set if this receiver were the only limit.
             * Two terms, added:
             *
             *   PCM     audio that must be queued for the output so it cannot run
             *           empty between two refills: twice the receiver's worst loop
             *           pass, or its output reserve if that is larger.
             *   network what the link forces us to hold: worst recent jitter, plus
             *           the longest loss burst, plus a small margin.
             *
             * The output buffer size is deliberately not a term: it is a capacity,
             * not a delay, and a latency below it just runs the buffer part full.
             * A live poll covers seconds, so the day-long row below is the one to
             * set the latency from. */
            var silenceThrUs = (c.silenceThrMs || 0) * 1000;
            // Shared by the latency row above and the loop margin row below.
            var loopMaxUs = c.rxLoopMaxUs || 0;
            var xrunFloorUs = 2 * loopMaxUs;
            var pcmFloorUs = Math.max(xrunFloorUs, silenceThrUs);
            var minPossibleUs = pcmFloorUs + (c.nqRecLatency || 0);
            var minPossibleMs = (minPossibleUs / 1000).toFixed(0);
            var latencyExceeded = (latUs > 0) && (minPossibleUs > latUs);

            // How much slack the receiver's main loop has before the output buffer
            // runs dry. Negative means the loop already overran the buffer.
            var haveMargin = (c.alsaBufferMs || 0) > 0 && loopMaxUs > 0;
            var marginUs = alsaBufUs - loopMaxUs;
            var marginMs = (marginUs / 1000).toFixed(1);
            // Warn below half the buffer: low enough to stay quiet on a healthy
            // receiver, high enough to flag one that is close to glitching.
            var marginBad = haveMargin && (marginUs < alsaBufUs / 2);

            var wifiSig = c.wifiSignal || 0;
            var wifiQual = c.wifiQuality || 0;
            var wifiRetries = c.wifiTxRetries || 0;
            var wifiErrors = c.wifiRxErrors || 0;
            var linkType = wifiSig ? 'WiFi' : 'Wired/N/A';
            var netGrade = rxState.netRingGrade(c);

            var coFiltStdDev = c.coFiltStdDevUs || 0;
            var avgTta = c.avgTtaUs || 0;
            var coStable = c.coStable || 0;
            var coFiltersFull = !!c.coFiltersFull;

            // Degrade sync color if latency exceeded. Not for a lost device:
            // its metrics are stale, so grey ("Lost") is the honest colour.
            if (latencyExceeded && !c.paused && !lost) {
                stateColor = '#ef4444';
            }

            // "Red" = anything preventing best level
            // Only mark coFiltStdDev/avgTta red once the estimate is stable
            /* Two levels, matching the two lock limits, so the colour means something
             * a listener would recognise:
             *   <= 35 us  inside the design target (50 us pair over sqrt(2)) - plain
             *   35..70    amber: past the target, still comfortably inaudible. A pair
             *             within ~100 us is fine for most listening, which is why
             *             this is not red.
             *   > 70 us   red: outside the locked limit as well. */
            var coFiltStdDevBad  = (coStable >= 2) && coFiltStdDev > 70;
            var coFiltStdDevWarn = (coStable >= 2) && coFiltStdDev > 35;
            var avgTtaBad = (coStable >= 2) && avgTta > 35;
            // Filter status is red if not stable and RX is actively trying.
            // A lost device is not trying — it is not answering at all.
            var filterBad = (c.status >= 0 && coStable < 2 && !c.paused && !lost);

            // Signal, loss and retries are coloured by netVal() from the single
            // NET_LIMITS table, so their thresholds live in rxstate.js and cannot
            // drift from the grade. Only these two remain local, because neither
            // feeds the grade: amber when non-zero, worth noticing but not a grade.
            var burstBad = burstMs > 0;
            var errBad = wifiErrors > 0;

            html += '<div class="client-card' + pausedClass + '">';
            html += '<div class="client-header">';
            html += '<span class="client-name">' + name + '</span>';
            html += '<span class="client-state">' + state + '</span>';
            html += '</div>';
            if (c.ipAddr) {
                html += '<div class="client-ip">' + c.ipAddr + '</div>';
            }

            // Sync section
            html += '<div class="section-label sync-label" style="border-top-color:' + stateColor + '">Sync</div>';
            html += '<div class="client-metrics">';
            var filterText = coStable >= 2 ? 'Stable' : (coStable === 1 ? 'PPM converging...' : 'Filters filling...');
            html += '<span>Filter</span>' + val(filterText, filterBad);
            // How long ago this receiver's last reply reached TX. TX keeps serving
            // the last status it got, so without this a receiver that went away
            // kept looking healthy. Amber past 2 s, red past 10 s ("Lost").
            var ageLvl = rxState.replyAgeLevel(c);
            if (ageLvl >= 0) {
                var ageS = c.replyAgeMs / 1000;
                var ageTxt = ageLvl === 0 ? 'now'
                           : (ageS < 120 ? ageS.toFixed(0) + ' s ago'
                                         : (ageS / 60).toFixed(0) + ' min ago');
                html += '<span title="Time since this receiver\'s last status reply reached TX. '
                     + 'It replies several times a second while running; the values on this card '
                     + 'are from that reply.">Last reply</span>'
                     + val(ageTxt, ageLvl === 2, ageLvl === 1);
            } else if (c.replyAgeMs === null && !c.paused) {
                html += '<span>Last reply</span>' + val('none since TX started', false, true);
            }
            // degradationFlags bit 6: this receiver hears more transmitters than it has
            // slots for (in the last minute), so its timing is unreliable for a reason
            // that is outside the receiver. Usually a second TX on the network.
            if ((c.degradationFlags || 0) & 0x40) {
                html += '<span title="This receiver hears more transmitters than it can track. '
                     + 'Usually a second TX on the same network. Its sync is unreliable until '
                     + 'the extra transmitter is switched off.">Transmitters</span>'
                     + val('too many on network', true);
            }
            // Separate from the line above: the estimate is usable before its window
            // is full. Not marked red while filling - nothing is wrong, it is early.
            if (fullDiag) {
                html += '<span>Filter Window</span>' + val(coFiltersFull ? 'Full' : 'Filling...', false);
            }
            // An estimator self-assessment, not measured playback sync - the
            // tooltip says so, because a µs figure invites that reading.
            html += '<span title="Standard deviation of the receiver\'s own clock-offset estimate. Estimator self-assessment - NOT measured playback sync.">CO est stdDev</span>'
                 + val(coFiltStdDev + ' µs', coFiltStdDevBad, coFiltStdDevWarn);
            // Control error against the receiver's own target, also not playback sync.
            if (fullDiag) html += '<span title="Moving average of the control error: how far the playout actuator is from the receiver\'s own target. Estimator self-assessment - NOT measured playback sync.">Actuator err (est)</span>'
                 + val((avgTta >= 32767 ? '≥ 32767' : avgTta) + ' µs', avgTtaBad);
            if (fullDiag) {
                html += '<span>Filter Margin</span>' + val((c.marginSct || 0) + '/' + (c.marginCst || 0) + ' µs', false);
            }
            html += '<span>Source PPM</span>' + val((c.ppmTx || 0).toFixed(1), false);
            html += '<span>CPU PPM</span>' + val((c.ppmCpu || 0).toFixed(1), false);
            html += '<span>PCM PPM</span>' + val((c.ppmPcm || 0).toFixed(1), false);
            var totalPpm = ((c.ppmTx || 0) + (c.ppmCpu || 0) + (c.ppmPcm || 0)).toFixed(1);
            html += '<span>Total PPM</span>' + val(totalPpm, false);
            // Shown as the sum it is, e.g. "61 ms = 21 PCM + 40 net".
            var netMs = ((c.nqRecLatency || 0) / 1000);
            var pcmMs = pcmFloorUs / 1000;
            var minLatDetail = ' ms = ' + pcmMs.toFixed(0) + ' PCM + '
                             + netMs.toFixed(0) + ' net';
            var minLatTitle = 'Lowest latency this receiver could run at right now: '
                + 'PCM (audio that must be queued for the output) + net (recent network '
                + 'jitter and lost-packet bursts).';
            html += '<span title="' + minLatTitle + '">Min possible latency</span>'
                 + val(minPossibleMs + minLatDetail, latencyExceeded);

            /* The live figure covers seconds; the network that sets the real floor
             * is bad for a minute now and then. These rows come from the WebUI's
             * day-long history (latency_history.py), and the gaps are measured, not
             * estimated: a silence gap is audio this receiver did not have in time. */
            var lh = c.latencyHistory;
            if (lh && lh.h24.coveredS === 0) {
                html += '<span title="Shown once the receiver has locked after a (re)start.">Min latency (24 h)</span>'
                     + val('waiting for lock', false);
            } else if (lh) {
                var d = lh.h24;
                var dDevMs = Math.max(2 * d.loopMaxUs, d.reserveUs) / 1000;
                var dNetMs = d.netMaxUs / 1000;
                var dSpan = spanLabel(d.coveredS);
                var dTitle = 'As above, from the worst values since the receiver locked '
                    + '(the time in brackets, at most 24 h). Set the latency from this one.';
                html += '<span title="' + dTitle + '">Min latency (' + dSpan + ')</span>'
                     + val((d.floorUs / 1000).toFixed(0) + ' ms = ' + dDevMs.toFixed(0)
                           + ' PCM + ' + dNetMs.toFixed(0) + ' net',
                           (latUs > 0) && (d.floorUs > latUs));
                var gapTitle = 'Times the receiver ran out of audio and played silence: '
                    + 'last hour / since it locked (the second time shown, at most 24 h).';
                html += '<span title="' + gapTitle + '">Starvation 1 h / ' + dSpan + '</span>'
                     + val(lh.h1.fills + ' / ' + d.fills, lh.h1.fills > 0);
            }
            // Buffer time left after the worst loop pass, with both numbers shown.
            // Not the same question as the latency row: this one asks whether the
            // current setup is close to running dry, and wants to be large.
            if (haveMargin && fullDiag) {
                html += '<span>Loop margin</span>' + val(
                    marginMs + ' ms (' + (loopMaxUs / 1000).toFixed(1) + '/'
                    + (alsaBufUs / 1000).toFixed(0) + ' ms)', marginBad);
            }
            // Running minimum output buffer fill. -1 means the backend does not
            // report it, which is not the same as an empty buffer, so it is shown
            // as n/a rather than 0. Shown as a percentage of the buffer because
            // the raw frame count means nothing without the depth.
            var minDly = (c.minDlyFrames === undefined) ? -1 : c.minDlyFrames;
            if (minDly >= 0) {
                // bufferSize in frames, from the reported ms at the RX sample rate.
                var bufFrames = Math.round(((c.alsaBufferMs || 0) / 1000) * 48000);
                var pct = bufFrames > 0 ? (minDly / bufFrames * 100) : 0;
                // Below 25% of the buffer the receiver is close to running dry.
                var minDlyBad = bufFrames > 0 && pct < 25;
                html += '<span>Min buffer fill</span>' + val(
                    minDly + ' fr' + (bufFrames > 0 ? ' (' + pct.toFixed(0) + '%)' : ''),
                    minDlyBad);
            }
            /* Only audio that actually changed is counted: samples added (repeated)
             * or removed to stay in sync, and silence played because audio was
             * missing. Shown as event counts; the frame totals stay in the status
             * API. Adds and removes are shown together because their balance is
             * what tells a receiver that is holding steady from one that drifts. */
            /* Hard adjustments and starvation, counted from the day-long history
             * (latency_history.py) so that start-up is left out: a receiver is
             * counted from the first time it reports Locked after a (re)start. The
             * raw totals since TX start (addCnt, remCnt, haltedFillCnt) stay in the
             * status API. */
            var lhA = c.latencyHistory;
            if (lhA && lhA.h24.coveredS > 0) {
                var aSpan = spanLabel(lhA.h24.coveredS);
                html += '<span title="Times the receiver added (add) or dropped (rem) a sample '
                     + 'to stay in sync: last hour / since it locked (the second time shown, '
                     + 'at most 24 h).">'
                     + 'Hard adj. 1 h / ' + aSpan + '</span>'
                     + val('add ' + lhA.h1.adds + ', rem ' + lhA.h1.rems + ' / add '
                           + lhA.h24.adds + ', rem ' + lhA.h24.rems, false,
                           (lhA.h1.adds + lhA.h1.rems) > 0);
            }
            html += '</div>';

            // Network section
            html += '<div class="section-label net-label" style="border-top-color:' + netRingColors[netGrade] + '">Network</div>';
            html += '<div class="client-metrics">';
            // The grade is coloured with its own legend colour, so the two cannot disagree.
            html += '<span>Quality</span>'
                 + '<span class="metric-val" style="color:' + netRingColors[netGrade]
                 + ';font-weight:600">' + netRingNames[netGrade] + '</span>';
            html += '<span>Jitter P95</span>' + val(jitP95Ms + ' ms', false);
            html += '<span>Jitter Max</span>' + val(jitMaxMs + ' ms', false);
            html += '<span>Loss</span>' + netVal(loss + ' ‰', 'lossPermil', loss);
            // Loss Length does not feed the grade at all, so it cannot be coloured
            // from NET_LIMITS. Amber when non-zero: worth noticing, not a grade.
            html += '<span>Loss Length</span>' + val(burstMs + ' ms', false, burstBad);
            html += '<span>Link</span>' + val(linkType, false);
            html += '<span>Signal</span>'
                 + netVal(wifiSig ? wifiSig + ' dBm' : 'N/A', 'signalDbm', wifiSig);
            html += '<span>WiFi Quality</span>' + val(wifiSig ? wifiQual + '/70' : 'N/A', false);
            html += '<span>TX Retries</span>'
                 + netVal(wifiSig ? wifiRetries : 'N/A', 'txRetries', wifiRetries);
            // RX errors are not in the grade either.
            html += '<span>RX Errors</span>' + val(wifiSig ? wifiErrors : 'N/A', false, errBad);
            html += '</div></div>';
        }

        // Legend
        html += '<div class="legend">';
        html += '<div class="legend-title">Legend</div>';
        html += '<div class="legend-row"><b>Sync:</b> ';
        html += '<span style="color:#94a3b8">■</span> Waiting &nbsp;';
        html += '<span style="color:#ef4444">■</span> Collecting &nbsp;';
        html += '<span style="color:#3b82f6">■</span> Finetuning &nbsp;';
        html += '<span style="color:#22c55e">■</span> Locked/+ &nbsp;';
        html += '<span style="color:' + rxState.COLOR_LOST + '">■</span> Lost/No contact</div>';
        // Generated from NET_RING_NAMES/COLORS, so the legend cannot drift from what
        // the cards actually render.
        html += '<div class="legend-row"><b>Network:</b> ';
        for (var gi = 0; gi < netRingNames.length; gi++) {
            html += '<span style="color:' + netRingColors[gi] + '">■</span> '
                 + netRingNames[gi] + (gi < netRingNames.length - 1 ? ' &nbsp;' : '');
        }
        html += '</div>';
        html += '<div class="legend-row">Green is best level. <b>Any other colour on a '
             + 'value is what is preventing it</b>, in that value\'s own grade colour.</div>';
        /* Reset the accumulating counters. Only these are resettable, because they are
         * the only status fields TX sums rather than mirrors: one transient leaves a
         * non-zero total for the life of the TX process, so without this the Status tab
         * can only ever say "has happened at some point". Everything else is mirrored
         * from the RX and would reappear on its next reply. */
        html += '<div class="legend-row">'
             + '<button id="reset-counters-btn" class="reset-counters-btn">'
             + 'Reset counters</button>'
             + ' <span class="legend-note">Zeroes missed packets, starve, XRUN and the '
             + 'silence totals, so what appears next is what is happening now. '
             + 'Does not touch anything mirrored live from a receiver.</span></div>';
        html += '</div>';

        clientGridEl.innerHTML = html;
        if (window.nimTip) {
            window.nimTip.adopt(clientGridEl);
        }

        var resetBtn = document.getElementById('reset-counters-btn');
        if (resetBtn) {
            resetBtn.addEventListener('click', function() {
                resetBtn.disabled = true;
                resetBtn.textContent = 'Resetting...';
                fetch('/api/status', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({cmd: 'resetCounters'})
                }).then(function() {
                    // Drop the client-side "is it rising" baselines too, or every
                    // counter would look like it jumped on the next poll.
                    prevCounters = {};
                    poll();
                }).catch(function() {
                    resetBtn.disabled = false;
                    resetBtn.textContent = 'Reset counters';
                });
            });
        }
    }

    poll();
    setInterval(poll, 1000);
})();
