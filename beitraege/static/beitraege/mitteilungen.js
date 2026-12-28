(function () {
  'use strict';

  const byId = id => document.getElementById(id);
  const worker = navigator.serviceWorker;
  let busy = false;

  function edited(field) {
    if (field.type === 'checkbox' || field.type === 'radio') return field.checked !== field.defaultChecked;
    if (field.options) {
      const options = Array.from(field.options);
      if (!field.multiple && !options.some(o => o.defaultSelected)) return field.selectedIndex > 0;
      return options.some(o => o.selected !== o.defaultSelected);
    }
    return field.type !== 'hidden' && field.value !== field.defaultValue;
  }

  if (worker) worker.addEventListener('message', event => {
    const data = event.data;
    if (!data || data.type !== 'open' || typeof data.url !== 'string') return;
    let url;
    try { url = new URL(data.url, location.origin); } catch (_) { return; }
    if (url.origin !== location.origin || !url.pathname.startsWith('/beitraege/')
        || /%2f|%5c/i.test(url.pathname)) return;
    if (event.ports[0]) event.ports[0].postMessage('seen');
    if (busy || Array.from(document.querySelectorAll('input, textarea, select')).some(edited)) {
      const bar = byId('phone-bar');
      bar.querySelector('a').href = url.href;
      bar.hidden = false;
    } else {
      location.assign(url.href);
    }
  });

  const config = byId('phone-config');
  if (!config) return;
  const settings = config.dataset;
  const card = byId('phone-card');
  const state = byId('phone-state');
  const feedback = byId('phone-feedback');
  const enable = byId('phone-enable');
  const disable = byId('phone-disable');
  const test = byId('phone-test');
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent)
    || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  const laterKey = 'beitraege-phone-later-' + settings.owner;
  let subscription;
  let savedTimer;

  function read(key) {
    try { return localStorage.getItem(key); } catch (_) { return null; }
  }

  function write(key, value) {
    try { localStorage.setItem(key, value); } catch (_) {}
  }

  class RequestError extends Error {}

  async function post(url, body) {
    try {
      const response = await fetch(url, {
        method: 'POST', redirect: 'error', mode: 'same-origin',
        headers: {'Content-Type': 'application/json',
          'X-CSRFToken': config.querySelector('[name=csrfmiddlewaretoken]').value},
        body: JSON.stringify(body),
      });
      if (response.redirected || !response.headers.get('Content-Type')?.includes('application/json')) {
        throw new RequestError(settings.error);
      }
      const result = await response.json();
      if (url === settings.device && !body.new && response.status === 409 && result.off === true) return result;
      if (!response.ok || result.ok !== true) throw new RequestError(result.error || settings.error);
      return result;
    } catch (error) {
      if (error instanceof RequestError) throw error;
      throw new RequestError(settings.error);
    }
  }

  function report(target, error) {
    target.textContent = error instanceof RequestError ? error.message : settings.failed;
    target.classList.add('problems');
  }

  function lock(value) {
    busy = value;
    document.querySelectorAll('#phone-card button, .phone-section button, .phone-choice input')
      .forEach(control => { control.disabled = value; });
  }

  if (state) {
    const saved = byId('phone-saved');
    byId('phone-choices').addEventListener('change', async event => {
      const input = event.target;
      const kind = input.dataset.kind;
      lock(true);
      clearTimeout(savedTimer);
      saved.textContent = '';
      try {
        await post(settings.choice, kind ? {kind, on: input.checked} : {mail: input.checked});
        input.defaultChecked = input.checked;
        saved.classList.remove('problems');
        saved.textContent = saved.dataset.saved;
        savedTimer = setTimeout(() => { saved.textContent = ''; }, 2000);
      } catch (error) {
        input.checked = input.defaultChecked;
        report(saved, error);
      } finally { lock(false); }
    });
    document.querySelectorAll('[data-device-hash] form').forEach(form => {
      form.addEventListener('submit', () => { form.querySelector('button').disabled = true; });
    });
  }

  function show(status) {
    if (!state) return;
    state.textContent = state.dataset[status];
    if (status === 'blocked') state.textContent += ' ' + (ios ? state.dataset.ios : state.dataset.android);
    enable.hidden = status !== 'off';
    disable.hidden = test.hidden = status !== 'on';
  }

  if (ios && !standalone) return show('install');
  if (!worker || !window.PushManager || !window.Notification || !Notification.requestPermission) {
    return show('unsupported');
  }
  if (Notification.permission === 'denied') return show('blocked');

  function serverKey() {
    const base64 = settings.key.replace(/-/g, '+').replace(/_/g, '/');
    return Uint8Array.from(atob(base64), c => c.charCodeAt(0));
  }

  function matches(sub) {
    const current = sub.options && sub.options.applicationServerKey;
    if (!current) return true;
    const bytes = new Uint8Array(current);
    const key = serverKey();
    return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
  }

  async function fingerprint(sub) {
    const bytes = new TextEncoder().encode(sub.endpoint);
    const hash = await crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
  }

  async function register(sub, fresh, hash) {
    const key = 'beitraege-phone-sync-' + settings.owner + '-' + hash;
    // A new login has to ask the server: logging out switched this phone off there.
    if (!fresh && settings.checked && read('beitraege-phone-owner') === settings.owner) {
      let last;
      try { last = JSON.parse(read(key)); } catch (_) {}
      if (last && Date.now() - last.at < 12 * 3600000) return last.active;
    }
    const result = await post(settings.device, {endpoint: sub.endpoint, keys: sub.toJSON().keys, new: fresh});
    write('beitraege-phone-owner', settings.owner);
    write(key, JSON.stringify({at: Date.now(), active: !result.off}));
    return !result.off;
  }

  async function manager() {
    let timer;
    try {
      const registration = await Promise.race([
        worker.ready,
        new Promise((_, reject) => { timer = setTimeout(reject, 15000); }),
      ]);
      return registration.pushManager;
    } finally { clearTimeout(timer); }
  }

  async function disconnect(sub, push) {
    // Keep the browser subscription intact if the server cannot remove it.
    await post(settings.remove, {endpoint: sub.endpoint});
    write('beitraege-phone-owner', '');
    try {
      if (await sub.unsubscribe()) return;
    } catch (_) { /* Check whether it is still active. */ }
    const remaining = await push.getSubscription();
    if (remaining && remaining.endpoint === sub.endpoint) {
      await register(remaining, true, await fingerprint(remaining));
      throw new Error();
    }
  }

  async function turnOn() {
    // Safari needs the gesture before any asynchronous work.
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      if (permission === 'denied') {
        show('blocked');
        if (card) card.hidden = true;
      }
      return;
    }
    const push = await manager();
    let sub = await push.getSubscription();
    if (sub && !matches(sub)) {
      await disconnect(sub, push);
      sub = null;
    }
    if (!sub) sub = await push.subscribe({userVisibleOnly: true, applicationServerKey: serverKey()});
    try {
      await register(sub, true, await fingerprint(sub));
    } catch (error) {
      if (!subscription || subscription.endpoint !== sub.endpoint) await sub.unsubscribe().catch(() => {});
      throw error;
    }
    if (card) location.assign(settings.page);
    else location.reload();
  }

  function action(button, run) {
    button.addEventListener('click', async () => {
      if (busy) return;
      lock(true);
      feedback.textContent = '';
      feedback.classList.remove('problems');
      try {
        await run();
      } catch (error) {
        report(feedback, error);
        if (card) byId('phone-settings').hidden = false;
        if (Notification.permission === 'denied') show('blocked');
      } finally { lock(false); }
    });
  }

  if (enable) action(enable, turnOn);
  if (state) {
    action(disable, async () => {
      await disconnect(subscription, await manager());
      location.reload();
    });
    action(test, async () => {
      await post(settings.test, {endpoint: subscription.endpoint});
      feedback.textContent = feedback.dataset.sent;
    });
  }
  if (card) byId('phone-later').addEventListener('click', () => {
    write(laterKey, String(Date.now() + 30 * 86400000));
    card.hidden = true;
  });

  async function start() {
    if (!state && !card && Notification.permission !== 'granted') return;
    if (state) lock(true);
    let row;
    try {
      const push = await manager();
      subscription = await push.getSubscription();
      if (subscription && Notification.permission === 'granted') {
        const hash = await fingerprint(subscription);
        row = document.querySelector('[data-device-hash="' + hash + '"]');
        const active = await register(subscription, false, hash);
        if (active && matches(subscription) && (!state || row)) {
          if (row) {
            row.querySelector('.pill').hidden = false;
            // Use Turn off for this phone so the browser unsubscribes too.
            row.querySelector('form').hidden = true;
          }
          show('on');
          return;
        }
        // Switched off elsewhere: forget it here too, the invitation may show again.
        await subscription.unsubscribe().catch(() => {});
        subscription = null;
      }
      show('off');
      if (card && Date.now() >= Number(read(laterKey))) {
        byId('install').hidden = true;
        card.hidden = false;
      }
    } catch (error) {
      if (state) {
        show(row ? 'on' : 'off');
        report(feedback, error);
      }
    } finally { if (state) lock(false); }
  }

  start();
}());
