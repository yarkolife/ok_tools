/* Page "Request a change" of a license: the signature, on the page or with the phone. */
(function () {
    'use strict';
    const form = document.getElementById('change-request-form');
    const box = document.getElementById('change-sign');
    if (!form || !box) return;
    const text = box.dataset;
    const canvas = document.getElementById('change-sign-pad');
    const qr = document.getElementById('change-sign-qr');
    const status = document.getElementById('change-sign-status');
    const input = name => form.elements[name];
    const pad = new SignaturePad(canvas, { minWidth: 1, maxWidth: 2.8, penColor: '#111111' });
    let method = 'mouse';
    let timer = null;

    function say(message, look) {
        status.textContent = message || '';
        status.className = 'mt-2 mb-0' + (look ? ' text-' + look : '');
    }

    function forget() {
        ['signature', 'signature_svg', 'signature_points', 'signature_metadata', 'signature_method']
            .forEach(name => { input(name).value = ''; });
    }

    function store(metadata) {
        if (pad.isEmpty()) { forget(); return; }
        input('signature').value = pad.toDataURL('image/png');
        input('signature_svg').value = pad.toSVG();
        input('signature_points').value = JSON.stringify(pad.toData());
        input('signature_method').value = method;
        input('signature_metadata').value = JSON.stringify(metadata || {
            user_agent: navigator.userAgent,
            canvas: { width: canvas.offsetWidth, height: canvas.offsetHeight },
            captured_at: new Date().toISOString(),
        });
    }

    let width = 0;
    function resize() {
        // Phones fire this also when the address bar hides; only the width matters.
        if (canvas.offsetWidth === width) return;
        width = canvas.offsetWidth;
        const points = pad.toData();
        const ratio = Math.max(window.devicePixelRatio || 1, 1);
        canvas.width = canvas.offsetWidth * ratio;
        canvas.height = canvas.offsetHeight * ratio;
        canvas.getContext('2d').scale(ratio, ratio);
        pad.clear();
        if (points.length) pad.fromData(points);
    }

    function stopPhone() {
        clearInterval(timer);
        timer = null;
        qr.hidden = true;
    }

    async function poll(token) {
        const answer = await fetch(text.statusUrl.replace('TOKEN', token) + '?consume=1').catch(() => null);
        // a short break of the network: the next round asks again
        if (!answer || !timer) return;
        const data = await answer.json().catch(() => ({}));
        if (data.status === 'pending') return;
        stopPhone();
        if (data.status !== 'signed') { say(text.expired, 'danger'); return; }
        pad.clear();
        if (data.signature_points) pad.fromData(data.signature_points);
        method = data.signature_method || 'qr_phone';
        store(data.signature_metadata);
        if (data.signature_svg) input('signature_svg').value = data.signature_svg;
        say(text.received, 'success');
    }

    async function phone() {
        stopPhone();
        try {
            const answer = await fetch(text.createUrl, {
                method: 'POST', headers: { 'X-CSRFToken': input('csrfmiddlewaretoken').value } });
            const data = await answer.json();
            if (!data.success) throw new Error();
            qr.querySelector('img').src = data.qr_url;
            qr.hidden = false;
            say(text.waiting);
            timer = setInterval(() => poll(data.token), 2500);
        } catch (error) {
            say(text.failed, 'danger');
        }
    }

    pad.addEventListener('beginStroke', event => {
        const kind = (event.detail.event || event.detail || {}).pointerType;
        method = { pen: 'stylus', touch: 'touch' }[kind] || 'mouse';
        stopPhone();
        say('');
    });
    pad.addEventListener('endStroke', () => store());
    document.getElementById('change-sign-clear').addEventListener('click', () => {
        stopPhone(); pad.clear(); forget(); say('');
    });
    document.getElementById('change-sign-phone').addEventListener('click', phone);
    window.addEventListener('resize', resize);
    resize();
    // After an error the signature that was sent is still there.
    try { if (input('signature_points').value) pad.fromData(JSON.parse(input('signature_points').value)); } catch (error) { forget(); }

    form.addEventListener('submit', event => {
        if (input('signature_svg').value) return;
        event.preventDefault();
        say(text.missing, 'danger');
        canvas.scrollIntoView({ block: 'center' });
    });

    const wrong = form.querySelector('.alert-danger, .invalid-feedback');
    if (wrong) wrong.scrollIntoView({ block: 'center' });

    const youth = input('youth_protection_necessary');
    const category = form.querySelector('[data-field=youth_protection_category]');
    function showCategory() { category.hidden = youth.value !== '1'; }
    if (youth && category) { youth.addEventListener('change', showCategory); showCategory(); }
})();
