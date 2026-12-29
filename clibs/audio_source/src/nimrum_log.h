/******************************************************************************
 * Copyright (C) 2021-2026 AbtAudio AB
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

// nimrum_log.h — Minimal logging macros for nimRumAudioSource
//
// Levels match the RX/TX printLevel so the whole system reads the same:
//   0 = ERR, 1 = WARN, 2 = NOTE, 3 = DEBUG
//
// Default is WARN, not NOTE. An S/PDIF source emits a note per ALSA restart and
// per poll timeout, and on a device with a small journal an unconditional
// note flood evicts the history you need to investigate anything.
// Notes are still one call to nimrum_log_set_level away.

#pragma once

#include <stdio.h>

#define NIMRUM_LOG_LEVEL_ERR 0
#define NIMRUM_LOG_LEVEL_WARN 1
#define NIMRUM_LOG_LEVEL_NOTE 2
#define NIMRUM_LOG_LEVEL_DEBUG 3

// Defined in nimRumAudioSource.c. Runtime, so a deployed device can be made
// verbose without a rebuild.
extern int nimrum_log_level;

void nimrum_log_set_level(int level);

#define nimrum_debug(...)                                                      \
  do {                                                                         \
    if (nimrum_log_level >= NIMRUM_LOG_LEVEL_DEBUG) {                          \
      printf("[nimRum DEBUG] " __VA_ARGS__);                                   \
    }                                                                          \
  } while (0)

#define nimrum_note(...)                                                       \
  do {                                                                         \
    if (nimrum_log_level >= NIMRUM_LOG_LEVEL_NOTE) {                           \
      printf("[nimRum] " __VA_ARGS__);                                         \
    }                                                                          \
  } while (0)

#define nimrum_warn(...)                                                       \
  do {                                                                         \
    if (nimrum_log_level >= NIMRUM_LOG_LEVEL_WARN) {                           \
      fprintf(stderr, "[nimRum WARN] " __VA_ARGS__);                           \
    }                                                                          \
  } while (0)

// err is never gated — if it happened, we want to know.
#define nimrum_err(...)                                                        \
  do {                                                                         \
    fprintf(stderr, "[nimRum ERR] " __VA_ARGS__);                              \
  } while (0)
