/* DisasterGuard — viewport zoom lock for the installed PWA.
 *
 * The viewport meta tag disables zoom on Android/Chrome, but iOS Safari
 * ignores `user-scalable=no` in standalone mode. These handlers close that
 * gap so opening or using the installed app never pinch/double-tap zooms the
 * page. Interactive maps keep their own zoom because Leaflet handles those
 * gestures in JavaScript and is explicitly excluded here.
 */
(function () {
    'use strict';

    var doc = document;
    var root = doc.documentElement;
    var ZOOMABLE_SELECTOR = '.leaflet-container, [data-allow-zoom]';

    function isZoomable(target) {
        return !!(target && target.closest && target.closest(ZOOMABLE_SELECTOR));
    }

    function isInteractive(target) {
        return !!(target && target.closest &&
            target.closest('a, button, input, select, textarea, label, [role="button"], [contenteditable="true"]'));
    }

    // iOS Safari emits proprietary gesture events for pinch-zoom.
    ['gesturestart', 'gesturechange', 'gestureend'].forEach(function (type) {
        doc.addEventListener(type, function (event) {
            if (isZoomable(event.target)) {
                return;
            }
            event.preventDefault();
        }, { passive: false, capture: true });
    });

    // Fallback for browsers that still deliver multi-touch moves to the page.
    doc.addEventListener('touchmove', function (event) {
        if (event.touches && event.touches.length > 1 && !isZoomable(event.target)) {
            event.preventDefault();
        }
    }, { passive: false, capture: true });

    // Safari's double-tap-to-zoom. Skip controls and drags so normal taps and
    // momentum scrolling still work.
    var lastTouchEnd = 0;
    var touchMoved = false;
    var touchStartAt = null;
    doc.addEventListener('touchstart', function (event) {
        touchMoved = false;
        if (event.touches && event.touches.length === 1) {
            touchStartAt = { x: event.touches[0].clientX, y: event.touches[0].clientY };
        } else {
            touchStartAt = null;
        }
    }, { passive: true, capture: true });
    doc.addEventListener('touchmove', function (event) {
        if (touchStartAt && event.touches && event.touches.length === 1) {
            var dx = event.touches[0].clientX - touchStartAt.x;
            var dy = event.touches[0].clientY - touchStartAt.y;
            if (Math.abs(dx) > 10 || Math.abs(dy) > 10) {
                touchMoved = true;
            }
        }
    }, { passive: true, capture: true });
    doc.addEventListener('touchend', function (event) {
        if (touchMoved || isZoomable(event.target) || isInteractive(event.target)) {
            lastTouchEnd = 0;
            return;
        }
        var now = Date.now();
        if (now - lastTouchEnd <= 320) {
            event.preventDefault();
        }
        lastTouchEnd = now;
    }, { passive: false, capture: true });

    doc.addEventListener('dblclick', function (event) {
        if (!isZoomable(event.target)) {
            event.preventDefault();
        }
    }, { passive: false, capture: true });

    // Desktop installs can be zoomed with Ctrl+wheel (trackpad pinch) or
    // Ctrl +/-. Keep the installed app at 100% without touching map zoom.
    var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
        window.navigator.standalone === true;

    if (standalone) {
        doc.addEventListener('wheel', function (event) {
            if (event.ctrlKey && !isZoomable(event.target)) {
                event.preventDefault();
            }
        }, { passive: false, capture: true });

        doc.addEventListener('keydown', function (event) {
            if (!(event.ctrlKey || event.metaKey)) {
                return;
            }
            if (event.key === '+' || event.key === '-' || event.key === '=' || event.key === '0') {
                event.preventDefault();
            }
        }, { passive: false, capture: true });
    }

    // (No inline touch-action on html/body: it can block touch scrolling in
    // installed mobile apps. Gesture handlers above cover the zoom cases.)
})();
