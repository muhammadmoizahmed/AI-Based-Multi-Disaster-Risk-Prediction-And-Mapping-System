(function () {
    'use strict';

    if (window.__dgChatWidgetLoaded) {
        return;
    }
    window.__dgChatWidgetLoaded = true;

    var currentPath = (window.location.pathname || '').replace(/\\/g, '/');
    if (/\/pages\/live-chat\.html$/i.test(currentPath) || document.getElementById('dgChatWidgetPanel')) {
        return;
    }

    var script = document.currentScript;
    var scriptUrl = script && script.src
        ? new URL(script.src, window.location.href)
        : new URL(window.__dgChatWidgetSrc || '/js/chat-widget.js', window.location.href);
    var fullChatUrl = new URL('../pages/live-chat.html', scriptUrl).href;

    var STORAGE_PREFIX = 'disasterguard_chat_v2';
    var GUEST_SESSION_KEY = 'disasterguard_chat_session';
    var MAX_STORED_MESSAGES = 100;

    var ICONS = {
        chat: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path></svg>',
        close: '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>',
        headset: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18v-6a9 9 0 0 1 18 0v6"></path><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"></path></svg>',
        send: '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"></line><polygon points="22 2 15 22 11 13 2 9 22 2"></polygon></svg>',
        expand: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 3h6v6"></path><path d="M9 21H3v-6"></path><path d="M21 3l-7 7"></path><path d="M3 21l7-7"></path></svg>',
        user: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle></svg>'
    };

    var CSS = [
        '.dg-cw, .dg-cw * { box-sizing: border-box; }',
        '.dg-cw-toggle {',
        '    position: fixed;',
        '    right: calc(16px + env(safe-area-inset-right, 0px));',
        '    bottom: calc(16px + env(safe-area-inset-bottom, 0px));',
        '    z-index: 9100;',
        '    width: 56px;',
        '    height: 56px;',
        '    padding: 0;',
        '    border: 0;',
        '    border-radius: 50%;',
        '    display: inline-flex;',
        '    align-items: center;',
        '    justify-content: center;',
        '    color: #fff;',
        '    cursor: pointer;',
        '    background: linear-gradient(135deg, var(--accent-primary, #0F6BC0), var(--accent-secondary, #25B24C));',
        '    box-shadow: 0 10px 26px rgba(15, 107, 192, 0.34), 0 2px 6px rgba(14, 59, 110, 0.12);',
        '    transition: transform 0.18s ease, box-shadow 0.18s ease;',
        '    -webkit-tap-highlight-color: transparent;',
        '}',
        '.dg-cw-toggle:hover {',
        '    transform: translateY(-2px) scale(1.03);',
        '    box-shadow: 0 14px 32px rgba(15, 107, 192, 0.4), 0 4px 10px rgba(14, 59, 110, 0.14);',
        '}',
        '.dg-cw-toggle:active { transform: scale(0.97); }',
        '.dg-cw-toggle:focus-visible,',
        '.dg-cw-iconbtn:focus-visible,',
        '.dg-cw-chip:focus-visible,',
        '.dg-cw-send:focus-visible {',
        '    outline: 3px solid rgba(15, 107, 192, 0.35);',
        '    outline-offset: 2px;',
        '}',
        '.dg-cw-toggle-icon {',
        '    display: inline-flex;',
        '    align-items: center;',
        '    justify-content: center;',
        '    transition: opacity 0.18s ease, transform 0.18s ease;',
        '}',
        '.dg-cw-toggle .dg-cw-toggle-close {',
        '    position: absolute;',
        '    opacity: 0;',
        '    transform: rotate(-45deg) scale(0.6);',
        '}',
        '.dg-cw-toggle.is-open .dg-cw-toggle-chat {',
        '    opacity: 0;',
        '    transform: rotate(45deg) scale(0.6);',
        '}',
        '.dg-cw-toggle.is-open .dg-cw-toggle-close {',
        '    opacity: 1;',
        '    transform: rotate(0deg) scale(1);',
        '}',
        '.dg-cw svg {',
        '    width: 20px;',
        '    height: 20px;',
        '    fill: none;',
        '    stroke: currentColor;',
        '    stroke-width: 2;',
        '    stroke-linecap: round;',
        '    stroke-linejoin: round;',
        '}',
        '.dg-cw-toggle svg { width: 25px; height: 25px; }',
        'body:has(.pwa-install:not([hidden])) .dg-cw-toggle:not(.is-open),',
        'body:has(.pwa-ios-tip:not([hidden])) .dg-cw-toggle:not(.is-open) {',
        '    bottom: calc(5rem + env(safe-area-inset-bottom, 0px));',
        '}',
        '.dg-cw-panel {',
        '    position: fixed;',
        '    right: calc(16px + env(safe-area-inset-right, 0px));',
        '    bottom: calc(84px + env(safe-area-inset-bottom, 0px));',
        '    z-index: 9100;',
        '    width: min(380px, calc(100vw - 32px));',
        '    height: min(560px, calc(100vh - 116px));',
        '    height: min(560px, calc(100dvh - 116px));',
        '    display: flex;',
        '    flex-direction: column;',
        '    min-height: 0;',
        '    overflow: hidden;',
        '    border-radius: 18px;',
        '    border: 1px solid rgba(14, 59, 110, 0.12);',
        '    background: var(--bg-card, #ffffff);',
        '    color: var(--text-primary, #0E3B6E);',
        '    box-shadow: 0 24px 64px rgba(14, 59, 110, 0.24), 0 4px 14px rgba(14, 59, 110, 0.10);',
        '    font-family: var(--font-sans, "Inter", "Segoe UI", system-ui, -apple-system, sans-serif);',
        '    animation: dgCwIn 0.2s ease-out;',
        '}',
        '.dg-cw-panel[hidden] { display: none !important; }',
        '.dg-cw-header {',
        '    display: flex;',
        '    align-items: center;',
        '    justify-content: space-between;',
        '    gap: 10px;',
        '    padding: 12px 14px;',
        '    flex-shrink: 0;',
        '    border-bottom: 1px solid rgba(14, 59, 110, 0.10);',
        '    background: linear-gradient(135deg, rgba(15, 107, 192, 0.10), rgba(37, 178, 76, 0.08));',
        '}',
        '.dg-cw-ident {',
        '    display: flex;',
        '    align-items: center;',
        '    gap: 10px;',
        '    min-width: 0;',
        '}',
        '.dg-cw-avatar {',
        '    width: 38px;',
        '    height: 38px;',
        '    border-radius: 12px;',
        '    display: flex;',
        '    align-items: center;',
        '    justify-content: center;',
        '    flex-shrink: 0;',
        '    color: #fff;',
        '    background: linear-gradient(135deg, var(--accent-primary, #0F6BC0), var(--accent-secondary, #25B24C));',
        '    box-shadow: 0 6px 14px rgba(15, 107, 192, 0.22);',
        '}',
        '.dg-cw-avatar svg { width: 20px; height: 20px; }',
        '.dg-cw-heading { min-width: 0; }',
        '.dg-cw-heading h2 {',
        '    margin: 0;',
        '    font-size: 0.98rem;',
        '    line-height: 1.25;',
        '    font-weight: 800;',
        '    letter-spacing: -0.01em;',
        '    color: var(--text-primary, #0E3B6E);',
        '}',
        '.dg-cw-heading p {',
        '    margin: 2px 0 0;',
        '    font-size: 0.72rem;',
        '    line-height: 1.3;',
        '    color: var(--text-secondary, #5E7691);',
        '    white-space: nowrap;',
        '    overflow: hidden;',
        '    text-overflow: ellipsis;',
        '}',
        '.dg-cw-actions {',
        '    display: flex;',
        '    align-items: center;',
        '    gap: 6px;',
        '    flex-shrink: 0;',
        '}',
        '.dg-cw-iconbtn {',
        '    width: 34px;',
        '    height: 34px;',
        '    padding: 0;',
        '    display: inline-flex;',
        '    align-items: center;',
        '    justify-content: center;',
        '    border-radius: 10px;',
        '    border: 1px solid rgba(14, 59, 110, 0.12);',
        '    background: rgba(255, 255, 255, 0.72);',
        '    color: var(--text-secondary, #5E7691);',
        '    text-decoration: none;',
        '    cursor: pointer;',
        '    transition: background 0.16s ease, color 0.16s ease, border-color 0.16s ease;',
        '    -webkit-tap-highlight-color: transparent;',
        '}',
        '.dg-cw-iconbtn:hover {',
        '    color: var(--accent-primary, #0F6BC0);',
        '    background: #fff;',
        '    border-color: rgba(15, 107, 192, 0.28);',
        '}',
        '.dg-cw-iconbtn svg { width: 16px; height: 16px; }',
        '.dg-cw-messages {',
        '    flex: 1;',
        '    min-height: 0;',
        '    overflow-y: auto;',
        '    overscroll-behavior: contain;',
        '    display: flex;',
        '    flex-direction: column;',
        '    gap: 10px;',
        '    padding: 14px;',
        '    background: linear-gradient(180deg, rgba(232, 242, 252, 0.35), transparent 42%);',
        '    scrollbar-width: thin;',
        '}',
        '.dg-cw-messages::-webkit-scrollbar { width: 6px; }',
        '.dg-cw-messages::-webkit-scrollbar-thumb { background: rgba(14, 59, 110, 0.16); border-radius: 999px; }',
        '.dg-cw-msg { display: flex; align-items: flex-start; gap: 8px; }',
        '.dg-cw-msg-user { justify-content: flex-end; }',
        '.dg-cw-msg-avatar {',
        '    width: 28px;',
        '    height: 28px;',
        '    border-radius: 9px;',
        '    display: flex;',
        '    align-items: center;',
        '    justify-content: center;',
        '    flex-shrink: 0;',
        '    color: #fff;',
        '    background: linear-gradient(135deg, var(--accent-primary, #0F6BC0), var(--accent-secondary, #25B24C));',
        '}',
        '.dg-cw-msg-user .dg-cw-msg-avatar { background: var(--gradient-primary, linear-gradient(135deg, #0A4A9C, #25B24C)); }',
        '.dg-cw-msg-avatar svg { width: 14px; height: 14px; }',
        '.dg-cw-msg-body { max-width: calc(100% - 40px); min-width: 0; }',
        '.dg-cw-bubble {',
        '    padding: 9px 11px;',
        '    border-radius: 12px;',
        '    background: var(--bg-tertiary, #E8F2FC);',
        '    border: 1px solid rgba(14, 59, 110, 0.06);',
        '    font-size: 0.84rem;',
        '    line-height: 1.5;',
        '    overflow-wrap: anywhere;',
        '}',
        '.dg-cw-msg-bot .dg-cw-bubble { border-top-left-radius: 4px; }',
        '.dg-cw-msg-user .dg-cw-bubble {',
        '    border: 0;',
        '    border-top-right-radius: 4px;',
        '    color: #fff;',
        '    background: linear-gradient(135deg, var(--accent-primary, #0F6BC0), var(--accent-secondary, #25B24C));',
        '}',
        '.dg-cw-msg-error .dg-cw-bubble {',
        '    color: var(--text-primary, #0E3B6E);',
        '    background: rgba(217, 130, 130, 0.12);',
        '    border-color: rgba(217, 130, 130, 0.32);',
        '}',
        '.dg-cw-bubble p { margin: 0; }',
        '.dg-cw-bubble p + p { margin-top: 6px; }',
        '.dg-cw-bubble ul, .dg-cw-bubble ol { margin: 6px 0 0; padding-left: 1.1rem; }',
        '.dg-cw-bubble li + li { margin-top: 3px; }',
        '.dg-cw-bubble strong { font-weight: 700; }',
        '.dg-cw-bubble code {',
        '    padding: 1px 4px;',
        '    border-radius: 5px;',
        '    background: rgba(14, 59, 110, 0.08);',
        '    font-size: 0.88em;',
        '}',
        '.dg-cw-msg-meta {',
        '    display: block;',
        '    margin-top: 3px;',
        '    font-size: 0.66rem;',
        '    color: var(--text-muted, #7E93A9);',
        '}',
        '.dg-cw-msg-user .dg-cw-msg-meta { text-align: right; }',
        '.dg-cw-quick {',
        '    display: flex;',
        '    gap: 6px;',
        '    padding: 8px 12px 2px;',
        '    flex-shrink: 0;',
        '    overflow-x: auto;',
        '    border-top: 1px solid rgba(14, 59, 110, 0.07);',
        '    scrollbar-width: none;',
        '    -webkit-overflow-scrolling: touch;',
        '}',
        '.dg-cw-quick::-webkit-scrollbar { display: none; }',
        '.dg-cw-chip {',
        '    flex: 0 0 auto;',
        '    padding: 5px 10px;',
        '    border-radius: 999px;',
        '    border: 1px solid rgba(15, 107, 192, 0.18);',
        '    background: rgba(15, 107, 192, 0.06);',
        '    color: var(--text-primary, #0E3B6E);',
        '    font: inherit;',
        '    font-size: 0.72rem;',
        '    font-weight: 600;',
        '    white-space: nowrap;',
        '    cursor: pointer;',
        '    transition: background 0.16s ease, border-color 0.16s ease;',
        '    -webkit-tap-highlight-color: transparent;',
        '}',
        '.dg-cw-chip:hover {',
        '    background: rgba(15, 107, 192, 0.12);',
        '    border-color: rgba(15, 107, 192, 0.35);',
        '}',
        '.dg-cw-chip:disabled { opacity: 0.55; cursor: not-allowed; }',
        '.dg-cw-composer {',
        '    display: flex;',
        '    align-items: flex-end;',
        '    gap: 8px;',
        '    padding: 10px 12px 12px;',
        '    flex-shrink: 0;',
        '    background: rgba(255, 255, 255, 0.72);',
        '}',
        '.dg-cw-input {',
        '    flex: 1;',
        '    min-width: 0;',
        '    height: 42px;',
        '    padding: 0 12px;',
        '    border-radius: 12px;',
        '    border: 1px solid rgba(14, 59, 110, 0.16);',
        '    background: #fff;',
        '    color: var(--text-primary, #0E3B6E);',
        '    font: inherit;',
        '    font-size: 0.86rem;',
        '    outline: none;',
        '    transition: border-color 0.16s ease, box-shadow 0.16s ease;',
        '}',
        '.dg-cw-input:focus {',
        '    border-color: var(--accent-primary, #0F6BC0);',
        '    box-shadow: 0 0 0 3px rgba(15, 107, 192, 0.12);',
        '}',
        '.dg-cw-input::placeholder { color: var(--text-muted, #7E93A9); }',
        '.dg-cw-send {',
        '    width: 42px;',
        '    height: 42px;',
        '    padding: 0;',
        '    flex-shrink: 0;',
        '    display: inline-flex;',
        '    align-items: center;',
        '    justify-content: center;',
        '    border: 0;',
        '    border-radius: 12px;',
        '    color: #fff;',
        '    cursor: pointer;',
        '    background: linear-gradient(135deg, var(--accent-primary, #0F6BC0), var(--accent-secondary, #25B24C));',
        '    box-shadow: 0 6px 14px rgba(15, 107, 192, 0.24);',
        '    transition: transform 0.16s ease, opacity 0.16s ease;',
        '    -webkit-tap-highlight-color: transparent;',
        '}',
        '.dg-cw-send:hover { transform: translateY(-1px); }',
        '.dg-cw-send:disabled { opacity: 0.62; cursor: not-allowed; transform: none; }',
        '.dg-cw-send svg { width: 18px; height: 18px; }',
        '.dg-cw-sr {',
        '    position: absolute;',
        '    width: 1px;',
        '    height: 1px;',
        '    padding: 0;',
        '    margin: -1px;',
        '    overflow: hidden;',
        '    clip: rect(0, 0, 0, 0);',
        '    white-space: nowrap;',
        '    border: 0;',
        '}',
        '.dg-cw-typing .dg-cw-bubble { display: flex; align-items: center; gap: 8px; }',
        '.dg-cw-dots { display: inline-flex; gap: 3px; }',
        '.dg-cw-dots span {',
        '    width: 6px;',
        '    height: 6px;',
        '    border-radius: 50%;',
        '    background: var(--accent-primary, #0F6BC0);',
        '    animation: dgCwBounce 1s infinite ease-in-out;',
        '}',
        '.dg-cw-dots span:nth-child(2) { animation-delay: 0.12s; }',
        '.dg-cw-dots span:nth-child(3) { animation-delay: 0.24s; }',
        '.dg-cw-typing-label { font-size: 0.72rem; color: var(--text-secondary, #5E7691); }',
        '@keyframes dgCwIn {',
        '    from { opacity: 0; transform: translateY(8px) scale(0.98); }',
        '    to { opacity: 1; transform: none; }',
        '}',
        '@keyframes dgCwBounce {',
        '    0%, 80%, 100% { transform: translateY(0); opacity: 0.45; }',
        '    40% { transform: translateY(-3px); opacity: 1; }',
        '}',
        '@media (max-width: 480px) {',
        '    .dg-cw-toggle {',
        '        right: calc(14px + env(safe-area-inset-right, 0px));',
        '        bottom: calc(14px + env(safe-area-inset-bottom, 0px));',
        '        width: 54px;',
        '        height: 54px;',
        '    }',
        '    .dg-cw-panel {',
        '        left: calc(12px + env(safe-area-inset-left, 0px));',
        '        right: calc(12px + env(safe-area-inset-right, 0px));',
        '        width: auto;',
        '        bottom: calc(80px + env(safe-area-inset-bottom, 0px));',
        '        height: min(580px, calc(100vh - 108px));',
        '        height: min(580px, calc(100dvh - 108px));',
        '    }',
        '    body:has(.pwa-install:not([hidden])) .dg-cw-toggle.is-open,',
        '    body:has(.pwa-ios-tip:not([hidden])) .dg-cw-toggle.is-open {',
        '        bottom: calc(14px + env(safe-area-inset-bottom, 0px));',
        '    }',
        '    .dg-cw-input { font-size: 16px; }',
        '}',
        '@media (max-height: 500px) {',
        '    .dg-cw-quick { display: none; }',
        '    .dg-cw-panel {',
        '        bottom: calc(68px + env(safe-area-inset-bottom, 0px));',
        '        height: calc(100vh - 84px);',
        '        height: calc(100dvh - 84px);',
        '    }',
        '}',
        '@media (prefers-reduced-motion: reduce) {',
        '    .dg-cw-panel, .dg-cw-dots span, .dg-cw-toggle, .dg-cw-toggle-icon, .dg-cw-send {',
        '        animation: none !important;',
        '        transition: none !important;',
        '    }',
        '}',
        '@media print { .dg-cw { display: none !important; } }'
    ].join('\n');

    var history = [];
    var isOpen = false;
    var isSending = false;
    var els = {};

    function injectStyles() {
        if (document.getElementById('dgChatWidgetStyles')) {
            return;
        }
        var style = document.createElement('style');
        style.id = 'dgChatWidgetStyles';
        style.textContent = CSS;
        document.head.appendChild(style);
    }

    function buildUi() {
        var root = document.createElement('div');
        root.className = 'dg-cw';
        root.innerHTML = [
            '<button type="button" class="dg-cw-toggle" aria-label="Open live chat" aria-expanded="false" aria-controls="dgChatWidgetPanel">',
            '    <span class="dg-cw-toggle-icon dg-cw-toggle-chat">' + ICONS.chat + '</span>',
            '    <span class="dg-cw-toggle-icon dg-cw-toggle-close">' + ICONS.close + '</span>',
            '</button>',
            '<section id="dgChatWidgetPanel" class="dg-cw-panel" role="dialog" aria-modal="false" aria-label="Live chat" hidden>',
            '    <header class="dg-cw-header">',
            '        <div class="dg-cw-ident">',
            '            <div class="dg-cw-avatar" aria-hidden="true">' + ICONS.headset + '</div>',
            '            <div class="dg-cw-heading">',
            '                <h2>Live Chat</h2>',
            '                <p>Risk &amp; safety guidance</p>',
            '            </div>',
            '        </div>',
            '        <div class="dg-cw-actions">',
            '            <a class="dg-cw-iconbtn dg-cw-full" href="#" title="Open full chat" aria-label="Open full chat">' + ICONS.expand + '</a>',
            '            <button type="button" class="dg-cw-iconbtn dg-cw-close" title="Close chat" aria-label="Close chat">' + ICONS.close + '</button>',
            '        </div>',
            '    </header>',
            '    <div class="dg-cw-messages" role="log" aria-live="polite" aria-relevant="additions"></div>',
            '    <div class="dg-cw-quick" aria-label="Suggested questions">',
            '        <button type="button" class="dg-cw-chip" data-q="What is the current flood risk in Karachi?">Karachi flood risk</button>',
            '        <button type="button" class="dg-cw-chip" data-q="What should I do during an earthquake?">Earthquake safety</button>',
            '        <button type="button" class="dg-cw-chip" data-q="Emergency helpline numbers Pakistan">Emergency numbers</button>',
            '    </div>',
            '    <form class="dg-cw-composer" novalidate>',
            '        <label class="dg-cw-sr" for="dgChatWidgetInput">Message</label>',
            '        <input id="dgChatWidgetInput" class="dg-cw-input" type="text" maxlength="2000" placeholder="Ask about flood, earthquake or safety..." autocomplete="off">',
            '        <button type="submit" class="dg-cw-send" aria-label="Send message">' + ICONS.send + '</button>',
            '    </form>',
            '</section>'
        ].join('\n');

        document.body.appendChild(root);

        els.root = root;
        els.toggle = root.querySelector('.dg-cw-toggle');
        els.panel = root.querySelector('.dg-cw-panel');
        els.messages = root.querySelector('.dg-cw-messages');
        els.quick = root.querySelector('.dg-cw-quick');
        els.form = root.querySelector('.dg-cw-composer');
        els.input = root.querySelector('.dg-cw-input');
        els.send = root.querySelector('.dg-cw-send');
        els.close = root.querySelector('.dg-cw-close');
        els.full = root.querySelector('.dg-cw-full');
        els.full.href = fullChatUrl;
    }

    function getAuthToken() {
        try {
            return localStorage.getItem('auth_token') || '';
        } catch (error) {
            return '';
        }
    }

    function getCurrentUser() {
        try {
            var raw = localStorage.getItem('user_data') || localStorage.getItem('user');
            if (!raw) return null;
            var user = JSON.parse(raw);
            return user && typeof user === 'object' ? user : null;
        } catch (error) {
            return null;
        }
    }

    function generateGuestId() {
        try {
            if (window.crypto && typeof window.crypto.randomUUID === 'function') {
                return 'guest-' + window.crypto.randomUUID();
            }
        } catch (error) {
            // fall through to timestamp-based id
        }
        return 'guest-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12);
    }

    function getGuestSessionId() {
        try {
            var existing = localStorage.getItem(GUEST_SESSION_KEY);
            if (existing) return existing;
            var generated = generateGuestId();
            localStorage.setItem(GUEST_SESSION_KEY, generated);
            return generated;
        } catch (error) {
            return generateGuestId();
        }
    }

    function getSessionId() {
        return getGuestSessionId();
    }

    function getStorageKey() {
        var user = getCurrentUser();
        if (user && (user.id || user.email)) {
            return STORAGE_PREFIX + ':user:' + String(user.id || user.email).toLowerCase();
        }
        return STORAGE_PREFIX + ':guest:' + getGuestSessionId();
    }

    function authHeaders(extra) {
        var headers = extra || {};
        var token = getAuthToken();
        if (token) {
            headers['Authorization'] = 'Bearer ' + token;
        }
        return headers;
    }

    function mapServerMessages(messages) {
        if (!Array.isArray(messages)) return [];
        return messages
            .filter(function (msg) {
                return msg && typeof msg.content === 'string' &&
                    (msg.role === 'user' || msg.role === 'bot' || msg.role === 'assistant');
            })
            .map(function (msg) {
                return {
                    type: msg.role === 'user' ? 'user' : 'bot',
                    content: msg.content,
                    timestamp: msg.created_at || new Date().toISOString()
                };
            });
    }

    function syncHistoryFromServer() {
        return fetch('/api/ai/chat/history?limit=100&session_id=' + encodeURIComponent(getSessionId()), {
            headers: authHeaders()
        }).then(function (response) {
            if (!response.ok) return null;
            return response.json();
        }).then(function (data) {
            if (!data || !Array.isArray(data.messages)) return;
            var serverMessages = mapServerMessages(data.messages).filter(function (msg) {
                return msg.content;
            });
            if (!serverMessages.length) return;
            if (!history.length || serverMessages.length >= history.length) {
                history = serverMessages;
                saveHistory();
                renderConversation();
            }
        }).catch(function () {
            // Server sync is best-effort; local history still works offline.
        });
    }

    function loadHistory() {
        try {
            var storageKey = getStorageKey();
            var raw = localStorage.getItem(storageKey);
            if (!raw) {
                // One-time migration from the old shared (per-browser) key.
                var legacy = localStorage.getItem(STORAGE_PREFIX);
                if (legacy) {
                    raw = legacy;
                    localStorage.setItem(storageKey, legacy);
                    localStorage.removeItem(STORAGE_PREFIX);
                }
            }
            if (!raw) {
                return [];
            }
            var parsed = JSON.parse(raw);
            return Array.isArray(parsed)
                ? parsed.filter(function (msg) {
                    return msg && (msg.type === 'user' || msg.type === 'bot') && typeof msg.content === 'string';
                })
                : [];
        } catch (error) {
            return [];
        }
    }

    function saveHistory() {
        if (history.length > MAX_STORED_MESSAGES) {
            history = history.slice(-MAX_STORED_MESSAGES);
        }
        try {
            localStorage.setItem(getStorageKey(), JSON.stringify(history));
        } catch (error) {
            // Storage can be unavailable in private mode; chat still works in memory.
        }
    }

    function escapeHtml(text) {
        var div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }

    function formatInline(text) {
        return text
            .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
            .replace(/`([^`]+)`/g, '<code>$1</code>');
    }

    function formatMessage(message) {
        var escaped = escapeHtml(String(message || '')).replace(/\r\n?/g, '\n');
        var lines = escaped.split('\n');
        var out = [];
        var listType = null;

        function closeList() {
            if (listType) {
                out.push('</' + listType + '>');
                listType = null;
            }
        }

        lines.forEach(function (line) {
            var trimmed = line.trim();
            if (!trimmed) {
                closeList();
                return;
            }

            var bullet = trimmed.match(/^[*\-•]\s+(.+)$/);
            var numbered = trimmed.match(/^\d+[.)]\s+(.+)$/);

            if (bullet) {
                if (listType !== 'ul') {
                    closeList();
                    out.push('<ul>');
                    listType = 'ul';
                }
                out.push('<li>' + formatInline(bullet[1]) + '</li>');
            } else if (numbered) {
                if (listType !== 'ol') {
                    closeList();
                    out.push('<ol>');
                    listType = 'ol';
                }
                out.push('<li>' + formatInline(numbered[1]) + '</li>');
            } else {
                closeList();
                out.push('<p>' + formatInline(trimmed) + '</p>');
            }
        });

        closeList();
        return out.join('') || '<p></p>';
    }

    function formatTime(value) {
        var date = value ? new Date(value) : new Date();
        if (Number.isNaN(date.getTime())) {
            return 'just now';
        }
        return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    function scrollToBottom() {
        if (els.messages) {
            els.messages.scrollTop = els.messages.scrollHeight;
        }
    }

    function buildMessageRow(role, content, timestamp, isError) {
        var row = document.createElement('div');
        row.className = 'dg-cw-msg ' + (role === 'user' ? 'dg-cw-msg-user' : 'dg-cw-msg-bot') + (isError ? ' dg-cw-msg-error' : '');

        var avatar = document.createElement('div');
        avatar.className = 'dg-cw-msg-avatar';
        avatar.setAttribute('aria-hidden', 'true');
        avatar.innerHTML = role === 'user' ? ICONS.user : ICONS.headset;

        var body = document.createElement('div');
        body.className = 'dg-cw-msg-body';

        var bubble = document.createElement('div');
        bubble.className = 'dg-cw-bubble';
        bubble.innerHTML = role === 'user'
            ? '<p>' + escapeHtml(content) + '</p>'
            : formatMessage(content);

        var meta = document.createElement('span');
        meta.className = 'dg-cw-msg-meta';
        meta.textContent = (role === 'user' ? 'You' : 'DisasterGuard Support') + ' · ' + formatTime(timestamp);

        body.appendChild(bubble);
        body.appendChild(meta);

        if (role === 'user') {
            row.appendChild(body);
            row.appendChild(avatar);
        } else {
            row.appendChild(avatar);
            row.appendChild(body);
        }
        return row;
    }

    function buildWelcomeRow() {
        var row = document.createElement('div');
        row.className = 'dg-cw-msg dg-cw-msg-bot';

        var avatar = document.createElement('div');
        avatar.className = 'dg-cw-msg-avatar';
        avatar.setAttribute('aria-hidden', 'true');
        avatar.innerHTML = ICONS.headset;

        var body = document.createElement('div');
        body.className = 'dg-cw-msg-body';

        var bubble = document.createElement('div');
        bubble.className = 'dg-cw-bubble';
        bubble.innerHTML = [
            '<p><strong>Hello! How can I help you today?</strong></p>',
            '<p>Ask about live flood, earthquake and weather risk, or get practical safety guidance for emergencies in Pakistan.</p>'
        ].join('');

        var meta = document.createElement('span');
        meta.className = 'dg-cw-msg-meta';
        meta.textContent = 'DisasterGuard Support · ready';

        body.appendChild(bubble);
        body.appendChild(meta);
        row.appendChild(avatar);
        row.appendChild(body);
        return row;
    }

    function renderConversation() {
        els.messages.innerHTML = '';
        if (!history.length) {
            els.messages.appendChild(buildWelcomeRow());
        } else {
            history.forEach(function (msg) {
                els.messages.appendChild(buildMessageRow(
                    msg.type === 'user' ? 'user' : 'bot',
                    msg.content,
                    msg.timestamp,
                    Boolean(msg.error)
                ));
            });
        }
        scrollToBottom();
    }

    function appendMessage(role, content, timestamp, isError, persist) {
        var ts = timestamp || new Date().toISOString();
        els.messages.appendChild(buildMessageRow(role, content, ts, isError));
        scrollToBottom();
        if (persist) {
            history.push({
                type: role === 'user' ? 'user' : 'bot',
                content: content,
                timestamp: ts,
                error: Boolean(isError)
            });
            saveHistory();
        }
    }

    function showTyping() {
        removeTyping();
        var row = document.createElement('div');
        row.id = 'dgChatWidgetTyping';
        row.className = 'dg-cw-msg dg-cw-msg-bot dg-cw-typing';
        row.innerHTML = [
            '<div class="dg-cw-msg-avatar" aria-hidden="true">' + ICONS.headset + '</div>',
            '<div class="dg-cw-msg-body">',
            '    <div class="dg-cw-bubble">',
            '        <div class="dg-cw-dots" aria-hidden="true"><span></span><span></span><span></span></div>',
            '        <span class="dg-cw-typing-label">Preparing a response…</span>',
            '    </div>',
            '</div>'
        ].join('');
        els.messages.appendChild(row);
        scrollToBottom();
    }

    function removeTyping() {
        var indicator = document.getElementById('dgChatWidgetTyping');
        if (indicator) {
            indicator.remove();
        }
    }

    function setSending(sending) {
        els.send.disabled = sending;
        els.form.setAttribute('aria-busy', sending ? 'true' : 'false');
        var chips = els.quick.querySelectorAll('.dg-cw-chip');
        for (var i = 0; i < chips.length; i += 1) {
            chips[i].disabled = sending;
        }
    }

    function currentCity() {
        function usableCity(name) {
            if (!name || typeof name !== 'string') return null;
            var value = name.trim();
            if (!value) return null;
            var generic = ['pakistan', 'unknown', 'current location', 'none', 'null'];
            return generic.indexOf(value.toLowerCase()) === -1 ? value : null;
        }
        try {
            if (window.DisasterLocation) {
                if (DisasterLocation.getChatCity) {
                    var chatCity = usableCity(DisasterLocation.getChatCity());
                    if (chatCity) return chatCity;
                }
                if (DisasterLocation.getSelected) {
                    var selected = DisasterLocation.getSelected();
                    if (selected && usableCity(selected.city)) return usableCity(selected.city);
                }
            }
            var cached = JSON.parse(localStorage.getItem('disasterguard_user_location') || 'null');
            if (cached && cached.value && usableCity(cached.value.city)) return usableCity(cached.value.city);
        } catch (error) {
            // Ignore storage errors.
        }
        return null;
    }

    function resolveChatCity() {
        var city = currentCity();
        if (city) return Promise.resolve(city);
        if (window.DisasterLocation && DisasterLocation.resolveCity) {
            var timeout = new Promise(function (resolve) {
                window.setTimeout(function () { resolve(null); }, 6000);
            });
            return Promise.race([
                DisasterLocation.resolveCity().catch(function () { return null; }),
                timeout
            ]).then(function (resolved) {
                return resolved || currentCity();
            });
        }
        return Promise.resolve(null);
    }

    function requestReply(message, history) {
        return resolveChatCity().then(function (city) {
            return fetch('/api/ai/chat', {
                method: 'POST',
                headers: authHeaders({
                    'Content-Type': 'application/json'
                }),
                body: JSON.stringify({
                    message: message,
                    city: city,
                    session_id: getSessionId(),
                    history: (history || []).slice(-10).map(function (msg) {
                        return { role: msg.type === 'user' ? 'user' : 'bot', content: msg.content };
                    })
                })
            });
        }).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (!response.ok) {
                    return {
                        text: data.error || 'The chat service is temporarily unavailable. Please try again in a moment.',
                        error: true
                    };
                }
                if (data.response) {
                    return { text: data.response, error: false };
                }
                if (data.error) {
                    return { text: data.error, error: true };
                }
                return {
                    text: 'Sorry, I could not process that request right now. Please try again.',
                    error: true
                };
            });
        }).catch(function () {
            return {
                text: 'Connection problem. Please check your internet connection and try again.',
                error: true
            };
        });
    }

    function sendMessage(rawText) {
        var message = (rawText || '').trim();
        if (!message || isSending) {
            return;
        }

        isSending = true;
        setSending(true);
        appendMessage('user', message, null, false, true);
        els.input.value = '';
        showTyping();

        requestReply(message, history.slice(-10)).then(function (result) {
            removeTyping();
            appendMessage('bot', result.text, null, result.error, true);
            isSending = false;
            setSending(false);
            if (isOpen && window.matchMedia('(min-width: 768px)').matches) {
                try {
                    els.input.focus({ preventScroll: true });
                } catch (error) {
                    els.input.focus();
                }
            }
        });
    }

    function setOpen(next) {
        isOpen = Boolean(next);
        els.panel.hidden = !isOpen;
        els.toggle.classList.toggle('is-open', isOpen);
        els.toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        els.toggle.setAttribute('aria-label', isOpen ? 'Close live chat' : 'Open live chat');

        if (isOpen) {
            scrollToBottom();
            if (window.matchMedia('(min-width: 768px)').matches) {
                window.setTimeout(function () {
                    try {
                        els.input.focus({ preventScroll: true });
                    } catch (error) {
                        els.input.focus();
                    }
                }, 60);
            }
        } else if (els.panel.contains(document.activeElement)) {
            els.toggle.focus();
        }
    }

    function bindEvents() {
        els.toggle.addEventListener('click', function () {
            setOpen(!isOpen);
        });

        els.close.addEventListener('click', function () {
            setOpen(false);
        });

        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && isOpen) {
                setOpen(false);
            }
        });

        els.form.addEventListener('submit', function (event) {
            event.preventDefault();
            sendMessage(els.input.value);
        });

        els.quick.addEventListener('click', function (event) {
            var target = event.target;
            var chip = target && target.closest ? target.closest('.dg-cw-chip') : null;
            if (!chip || chip.disabled) {
                return;
            }
            sendMessage(chip.getAttribute('data-q') || '');
        });
    }

    function init() {
        if (!document.body || document.getElementById('dgChatWidgetPanel')) {
            return;
        }
        injectStyles();
        buildUi();
        history = loadHistory();
        bindEvents();
        renderConversation();
        syncHistoryFromServer();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init, { once: true });
    } else {
        init();
    }
})();
