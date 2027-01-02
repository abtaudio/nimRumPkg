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

// Shared packet definition for nimRumAudioSource → nimRumTx protocol

#pragma once

#include <stdint.h>

// Wire compatibility gate for the AudioSource protocol.
//
// PINNED, and deliberately not derived from any package version: a wire format is
// versioned by the wire format. Bump ONLY on an incompatible change to the packet
// layout or semantics, and then expect to accept both values for a while.
#define NIM_RUM_AUDIO_SOURCE_PKT_VERSION     1

// Package version, reported in the SRC ping for display only — it gates nothing.
// Fallback 0 on purpose: a build that does not define these should read as "unknown"
// rather than as a plausible wrong version.
#ifndef NIM_RUM_PKG_VERSION_MAJOR
#define NIM_RUM_PKG_VERSION_MAJOR  0
#endif
#ifndef NIM_RUM_PKG_VERSION_MINOR
#define NIM_RUM_PKG_VERSION_MINOR  0
#endif
#ifndef NIM_RUM_PKG_VERSION_PATCH
#define NIM_RUM_PKG_VERSION_PATCH  0
#endif
#define NIM_RUM_AUDIO_SOURCE_PKT_PORT        53473
#define NIM_RUM_AUDIO_SOURCE_MAX_CHANNELS    32

// Frames per packet, matched to TX interval for lowest latency.
// Both SRC and TX share this header — always in sync after deploy.
#define NIM_RUM_AUDIO_SOURCE_FRAMES_PER_PKT_48K   384   // 8ms @ 48000/44100
#define NIM_RUM_AUDIO_SOURCE_FRAMES_PER_PKT_96K   576   // 6ms @ 96000
#define NIM_RUM_AUDIO_SOURCE_FRAMES_PER_PKT_192K  1152  // 6ms @ 192000

// Currently hardcoded to 384 for all rates
#define NIM_RUM_AUDIO_SOURCE_FRAMES_PER_PKT  384

#define NIM_RUM_AUDIO_SOURCE_FLAG_START      0x01
#define NIM_RUM_AUDIO_SOURCE_FLAG_STOP       0x02
#define NIM_RUM_AUDIO_SOURCE_FLAG_NO_DATA    0x04
#define NIM_RUM_AUDIO_SOURCE_FLAG_SRC_PING   0x10
#define NIM_RUM_AUDIO_SOURCE_FLAG_REQUEST_ACTIVE   0x20  // SRC wants to become active
#define NIM_RUM_AUDIO_SOURCE_FLAG_REQUEST_DESELECT 0x40  // SRC wants to be deselected

#define NIM_RUM_AUDIO_SOURCE_NAME_LEN     32
#define NIM_RUM_AUDIO_SOURCE_HOST_NAME_LEN 16
#define NIM_RUM_AUDIO_SOURCE_SSH_USER_LEN  16
#define NIM_RUM_AUDIO_SOURCE_CHANNEL_LAYOUT_LEN 16

// TX→SRC reply flags
#define NIM_RUM_AUDIO_SOURCE_REPLY_START_STREAM  0x01
#define NIM_RUM_AUDIO_SOURCE_REPLY_STOP_STREAM   0x02

typedef struct __attribute__((packed)) {
  uint8_t  version;
  uint8_t  sourceId;
  uint8_t  numOfCh;
  uint8_t  flags;
  uint32_t sequenceNum;
  uint64_t timestamp_us;
  float    txPPM;
  uint32_t sampleRate;
  uint8_t  bytesPerSample;
} nim_rum_audio_source_pkt_header_t;

#define NIM_RUM_AUDIO_SOURCE_PKT_HEADER_SIZE sizeof(nim_rum_audio_source_pkt_header_t)

// SRC Ping packet — broadcast every PING_INTERVAL_US (or unicast if TX IP known)
// Carries identification, version, link stats, and streaming state.
// TX uses this to register the SRC in seenDevices and replies with
// a tx_to_src_reply packet.
typedef struct __attribute__((packed)) {
    uint8_t  version;        // Wire compat gate, pinned — see the #define above
    uint8_t  sourceId;       // Source ID (md5(hostname)[0])
    uint8_t  numOfCh;        // 0 (no audio payload)
    uint8_t  flags;          // NIM_RUM_AUDIO_SOURCE_FLAG_SRC_PING
    uint32_t sequenceNum;    // Ping counter
    uint64_t timestamp_us;   // Source monotonic clock
    // Identification
    char     sourceName[NIM_RUM_AUDIO_SOURCE_NAME_LEN];   // 32B
    char     hostName[NIM_RUM_AUDIO_SOURCE_HOST_NAME_LEN]; // 16B
    char     sshUser[NIM_RUM_AUDIO_SOURCE_SSH_USER_LEN];   // 16B
    // nimRumPkg version of the source, reported so TX can display which build a
    // source is running. Display only — the `version` byte above is the wire gate and
    // carries no package meaning. The major uses a byte a source without it leaves
    // zero, so the packet size is unchanged and a source that does not report it
    // sends 0.
    uint8_t  pkg_version_minor;
    uint8_t  pkg_version_patch;
    // Pre-fill depth, in packets, this source suggests for TX's input FIFO.
    // A source knows its own transport and TX does not: a local S/PDIF feeder
    // wants minimum latency, a Wi-Fi feeder wants headroom. 0 = no opinion, TX
    // keeps its default, which is also what a source that does not set it sends.
    uint8_t  fifoTargetSuggestion;
    uint8_t  pkg_version_major;   // 0 = source did not report it
    // Link stats
    int8_t   wifiSignalDbm;
    uint8_t  wifiLinkQuality;
    uint16_t wifiTxRetries;
    uint16_t wifiRxErrors;
    // State
    uint8_t  streaming;      // 1=streaming, 0=idle
    uint8_t  captureMode;    // 0=spdif, 2=file
    // Channel layout announced by this source (e.g. "stereo", "5.1")
    char     channelLayout[NIM_RUM_AUDIO_SOURCE_CHANNEL_LAYOUT_LEN]; // 16B
} nim_rum_audio_source_ping_header_t;

#define NIM_RUM_AUDIO_SOURCE_PING_HEADER_SIZE sizeof(nim_rum_audio_source_ping_header_t)

// TX→SRC reply packet — unicast to SRC in response to ping or on source switch.
// SRC uses this to learn TX IP, confirm registration, and react to
// start/stop commands.
typedef struct __attribute__((packed)) {
    uint8_t  version;          // nimRumPkg major version (wire compat gate)
    uint8_t  flags;            // REPLY_START_STREAM / REPLY_STOP_STREAM / 0
    uint8_t  activeSourceId;   // Which sourceId is currently active on TX
    uint8_t  targetSourceId;   // Which sourceId TX wants active (0xFF = no preference)
    uint32_t reserved;
} nim_rum_audio_source_reply_header_t;

#define NIM_RUM_AUDIO_SOURCE_REPLY_HEADER_SIZE sizeof(nim_rum_audio_source_reply_header_t)
