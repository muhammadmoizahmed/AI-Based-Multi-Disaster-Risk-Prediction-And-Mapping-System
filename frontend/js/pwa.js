(function () {
    'use strict';

    var script = document.currentScript;
    var scriptUrl = script && script.src
        ? new URL(script.src, window.location.href)
        : new URL('/js/pwa.js', window.location.origin);
    var swUrl = new URL('../sw.js', scriptUrl);
    var swScope = new URL('../', scriptUrl).pathname;

    var DISMISS_KEY = 'dg_pwa_install_dismissed_at';
    var INSTALLED_KEY = 'dg_pwa_installed_at';
    var DISMISS_DAYS = 14;
    var deferredPrompt = null;
    var installUi = null;
    var iosTip = null;

    function isStandalone() {
        return window.matchMedia('(display-mode: standalone)').matches ||
            window.navigator.standalone === true;
    }

    function wasInstalled() {
        if (isStandalone()) {
            return true;
        }
        try {
            return !!window.localStorage.getItem(INSTALLED_KEY);
        } catch (error) {
            return false;
        }
    }

    function isDismissed() {
        try {
            var dismissedAt = Number(window.localStorage.getItem(DISMISS_KEY) || 0);
            return dismissedAt && (Date.now() - dismissedAt) < DISMISS_DAYS * 24 * 60 * 60 * 1000;
        } catch (error) {
            return false;
        }
    }

    var SPLASH_KEY = 'dg_splash_shown';

    function showSplash() {
        var params = new URLSearchParams(window.location.search);
        var preview = params.has('splash');
        if (!preview && !isStandalone()) {
            return;
        }
        try {
            if (!preview && window.sessionStorage.getItem(SPLASH_KEY)) {
                return;
            }
            if (!preview) {
                window.sessionStorage.setItem(SPLASH_KEY, '1');
            }
        } catch (error) {
            // Storage can be blocked; showing the splash is still harmless.
        }
        if (document.querySelector('.dg-splash')) {
            return;
        }

        var splash = document.createElement('div');
        splash.className = 'dg-splash';
        splash.setAttribute('role', 'status');
        splash.setAttribute('aria-label', 'DisasterGuard is loading');
        splash.innerHTML = [
            '<div class="dg-splash-inner">',
            '<img class="dg-splash-logo" src="/assets/logo-mark.png" alt="" aria-hidden="true">',
            '<div class="dg-splash-word"><span>Disaster</span><span>Guard</span></div>',
            '<p class="dg-splash-tag">AI-Powered Disaster Risk Prediction</p>',
            '<div class="dg-splash-bar"><span class="dg-splash-bar-fill"></span></div>',
            '</div>'
        ].join('');
        document.body.appendChild(splash);

        var startedAt = Date.now();
        var hiding = false;
        function hideSplash() {
            if (hiding) {
                return;
            }
            hiding = true;
            var wait = Math.max(0, 1800 - (Date.now() - startedAt));
            window.setTimeout(function () {
                splash.classList.add('dg-splash-hide');
                window.setTimeout(function () {
                    splash.remove();
                }, 600);
            }, wait);
        }

        if (document.readyState === 'complete') {
            hideSplash();
        } else {
            window.addEventListener('load', hideSplash);
        }
        window.setTimeout(hideSplash, 4500);
    }

    showSplash();

    function rememberDismissal() {
        try {
            window.localStorage.setItem(DISMISS_KEY, String(Date.now()));
        } catch (error) {
            console.warn('Install preference could not be saved:', error);
        }
    }

    function promptInstall() {
        if (deferredPrompt) {
            var prompt = deferredPrompt;
            deferredPrompt = null;
            try {
                prompt.prompt();
                if (prompt.userChoice) {
                    prompt.userChoice.then(function (choice) {
                        window.dispatchEvent(new CustomEvent('dg:pwa-install-result', {
                            detail: { outcome: choice.outcome }
                        }));
                    }).catch(function (error) {
                        console.warn('Install prompt closed without a choice:', error);
                    });
                }
            } catch (error) {
                console.warn('Install prompt failed:', error);
                window.dispatchEvent(new CustomEvent('dg:pwa-install-result', {
                    detail: { outcome: 'error' }
                }));
            }
            hideInstallUi();
            return true;
        }
        if (isIosSafari()) {
            showIosTip();
        }
        return false;
    }

    // Public hook so landing-page and in-app install buttons can use the same
    // native install prompt as the floating banner.
    window.DisasterGuardPWA = {
        install: promptInstall,
        canInstall: function () { return !!deferredPrompt; },
        isStandalone: isStandalone,
        wasInstalled: wasInstalled,
        isIosSafari: isIosSafari
    };

    function createInstallUi() {
        if (installUi) {
            return installUi;
        }

        installUi = document.createElement('div');
        installUi.className = 'pwa-install';
        installUi.hidden = true;
        installUi.innerHTML = [
            '<button class="pwa-install-main" type="button">',
            '<i class="fas fa-download" aria-hidden="true"></i>',
            '<span>Install app</span>',
            '</button>',
            '<button class="pwa-install-close" type="button" aria-label="Dismiss install prompt">',
            '<i class="fas fa-xmark" aria-hidden="true"></i>',
            '</button>'
        ].join('');

        installUi.querySelector('.pwa-install-main').addEventListener('click', function () {
            promptInstall();
        });

        installUi.querySelector('.pwa-install-close').addEventListener('click', function () {
            rememberDismissal();
            hideInstallUi();
        });

        document.body.appendChild(installUi);
        return installUi;
    }

    function showInstallUi() {
        if (isStandalone() || isDismissed()) {
            return;
        }
        // The landing page has its own dedicated mobile-app install section.
        if (document.getElementById('mobile-app')) {
            return;
        }
        createInstallUi().hidden = false;
    }

    function hideInstallUi() {
        if (installUi) {
            installUi.hidden = true;
        }
        if (iosTip) {
            iosTip.hidden = true;
        }
    }

    function showIosTip() {
        if (installUi) {
            installUi.hidden = true;
        }
        if (iosTip) {
            iosTip.hidden = false;
            return;
        }

        iosTip = document.createElement('div');
        iosTip.className = 'pwa-ios-tip';
        iosTip.innerHTML = [
            '<button class="pwa-ios-tip-close" type="button" aria-label="Close install instructions">',
            '<i class="fas fa-xmark" aria-hidden="true"></i>',
            '</button>',
            '<strong>Install DisasterGuard</strong>',
            '<span>Tap the Share button, then choose <b>Add to Home Screen</b>.</span>'
        ].join('');
        iosTip.querySelector('.pwa-ios-tip-close').addEventListener('click', function () {
            rememberDismissal();
            hideInstallUi();
        });
        document.body.appendChild(iosTip);
    }

    function isIosSafari() {
        var ua = window.navigator.userAgent;
        var isIos = /iPad|iPhone|iPod/.test(ua) || (ua.includes('Macintosh') && 'ontouchend' in document);
        var isSafari = /Safari/.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS/.test(ua);
        return isIos && isSafari;
    }

    function registerServiceWorker() {
        if (!('serviceWorker' in navigator) || !window.isSecureContext) {
            return;
        }
        navigator.serviceWorker.register(swUrl.href, { scope: swScope }).catch(function (error) {
            console.warn('Service worker registration failed:', error);
        });
    }

    if ('serviceWorker' in navigator && window.isSecureContext) {
        if (document.readyState === 'complete') {
            registerServiceWorker();
        } else {
            window.addEventListener('load', registerServiceWorker);
        }
    }

    if (window.top !== window.self || isStandalone()) {
        return;
    }

    window.addEventListener('beforeinstallprompt', function (event) {
        event.preventDefault();
        deferredPrompt = event;
        showInstallUi();
        window.dispatchEvent(new CustomEvent('dg:pwa-install-available'));
    });

    window.addEventListener('appinstalled', function () {
        deferredPrompt = null;
        try {
            window.localStorage.setItem(INSTALLED_KEY, String(Date.now()));
        } catch (error) {
            // Storage can be blocked; the install still happened.
        }
        hideInstallUi();
        window.dispatchEvent(new CustomEvent('dg:pwa-installed'));
    });

    if (isIosSafari() && !isDismissed()) {
        window.setTimeout(showInstallUi, 2200);
    }
})();
