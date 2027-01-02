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

// nimrum_queue.h — Thread-safe FIFO queue (Linux/pthread only)

#pragma once

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    unsigned char *data;
    int fifo_length;
    int item_length;
    int readIdx;
    int writeIdx;
    pthread_mutex_t lock;
    int fifoCnt;
    int silent;
    int noMutex;
} nimrum_queue_t;

int nimrum_q_init(nimrum_queue_t *Q, int size, int item_length,
                  unsigned char *data);
int nimrum_q_close(nimrum_queue_t *Q);
int nimrum_q_get_count(nimrum_queue_t *Q);
int nimrum_q_push_many(nimrum_queue_t *Q, unsigned char *data,
                       unsigned int count);
int nimrum_q_peek_top_many(nimrum_queue_t *Q, unsigned char *data,
                           unsigned int count);
int nimrum_q_remove_top_many(nimrum_queue_t *Q, unsigned int count);
