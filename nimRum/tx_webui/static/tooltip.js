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

/* Tooltips that survive the once-a-second re-render.
 *
 * The status cards are rebuilt with innerHTML on every poll, and a native
 * title= tooltip belongs to the element it was shown for: once that element is
 * replaced, the browser drops the tooltip, so it would flash up at most once.
 * This keeps one tooltip element of its own instead. After every render
 * adopt() moves title= into data-tip=, and the tooltip is re-attached to
 * whatever label is under the pointer now, so it stays put across rebuilds.
 *
 * Mouse: hover. Touch: tap a label to show its tip, tap anywhere else to close.
 */
(function () {
    'use strict';

    var tip = null;
    var pointerX = -1;
    var pointerY = -1;
    var pinned = null; // tip text pinned by a tap, kept across re-renders

    function ensureTip() {
        if (!tip) {
            tip = document.createElement('div');
            tip.className = 'nim-tip';
            tip.setAttribute('role', 'tooltip');
            document.body.appendChild(tip);
        }
        return tip;
    }

    function hide() {
        if (tip) {
            tip.style.display = 'none';
        }
    }

    function show(text, x, y) {
        var t = ensureTip();
        t.textContent = text;
        t.style.display = 'block';
        // Below-right of the pointer, kept inside the viewport.
        var pad = 12;
        var w = t.offsetWidth;
        var h = t.offsetHeight;
        var left = Math.min(x + pad, window.innerWidth - w - 4);
        var top = y + pad;
        if (top + h > window.innerHeight - 4) {
            top = Math.max(4, y - h - pad);
        }
        t.style.left = Math.max(4, left) + 'px';
        t.style.top = top + 'px';
    }

    function tipAt(x, y) {
        var el = document.elementFromPoint(x, y);
        var host = el && el.closest ? el.closest('[data-tip]') : null;
        return host ? host.getAttribute('data-tip') : null;
    }

    function refresh() {
        if (pinned !== null) {
            show(pinned, pointerX, pointerY);
            return;
        }
        if (pointerX < 0) {
            return;
        }
        var text = tipAt(pointerX, pointerY);
        if (text) {
            show(text, pointerX, pointerY);
        } else {
            hide();
        }
    }

    /* Call after replacing the content of root. */
    function adopt(root) {
        var els = (root || document).querySelectorAll('[title]');
        for (var i = 0; i < els.length; i++) {
            els[i].setAttribute('data-tip', els[i].getAttribute('title'));
            els[i].removeAttribute('title');
        }
        refresh();
    }

    document.addEventListener('mousemove', function (e) {
        pointerX = e.clientX;
        pointerY = e.clientY;
        if (pinned === null) {
            refresh();
        }
    });
    document.addEventListener('mouseleave', function () {
        pointerX = -1;
        if (pinned === null) {
            hide();
        }
    });
    document.addEventListener('click', function (e) {
        var host = e.target.closest ? e.target.closest('[data-tip]') : null;
        if (host && (e.pointerType === 'touch' || pinned !== null || 'ontouchstart' in window)) {
            pinned = host.getAttribute('data-tip');
            pointerX = e.clientX;
            pointerY = e.clientY;
            show(pinned, pointerX, pointerY);
        } else {
            pinned = null;
            refresh();
        }
    });
    window.addEventListener('scroll', function () {
        pinned = null;
        hide();
    }, true);

    window.nimTip = { adopt: adopt };
})();
