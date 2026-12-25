/* Keeps the list of jobs up to date and sends the buttons. */
(() => {
    const box = document.getElementById('jobsRows'), note = document.getElementById('jobsNote');
    const BUSY = 5000, QUIET = 60000;
    let timer = 0, sending = false, round = 0;

    function tell(text, isError) {
        note.textContent = text;
        note.classList.toggle('is-error', isError);
        note.hidden = !text;
    }

    function show(html) {
        // What somebody reads or has under the keyboard must not jump away.
        const open = [...box.querySelectorAll('details[open]')].map((one) => one.id);
        const at = document.activeElement;
        const held = box.contains(at) ? [at.dataset.do, at.dataset.key] : null;
        box.innerHTML = html;
        open.forEach((id) => { const one = document.getElementById(id); if (one) one.open = true; });
        if (held && held[0]) box.querySelector(`[data-do="${held[0]}"][data-key="${held[1]}"]`)?.focus();
    }

    async function refresh() {
        clearTimeout(timer);
        const mine = ++round;
        try {
            const url = new URL(location.href);
            url.searchParams.set('part', '1');
            url.hash = '';
            const answer = await fetch(url, { credentials: 'same-origin', redirect: 'error' });
            const html = answer.ok ? await answer.text() : '';
            const selected = box.contains(getSelection().anchorNode) && !getSelection().isCollapsed;
            if (html && mine === round && !sending && !selected) show(html);
        } catch (error) { /* the next round tries again */ }
        if (mine === round) plan();
    }

    function plan() {
        clearTimeout(timer);
        timer = setTimeout(() => (document.hidden ? plan() : refresh()), box.querySelector('[data-busy]') ? BUSY : QUIET);
    }

    box.addEventListener('click', async (event) => {
        const button = event.target.closest('[data-do]');
        if (!button || sending) return;
        sending = true;
        button.disabled = true;
        tell('', false);
        try {
            const url = box.dataset.api.replace('KEY', button.dataset.key).replace('settle', button.dataset.do);
            const answer = await fetch(url, {
                method: 'POST', credentials: 'same-origin',
                headers: { 'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value },
            });
            const data = await answer.json().catch(() => ({}));
            if (!answer.ok) throw new Error(data.error || data.detail || box.dataset.lost);
            tell(data.message, false);
        } catch (error) {
            tell(error instanceof TypeError ? box.dataset.lost : error.message, true);
        }
        sending = false;
        button.disabled = false;
        refresh();
    });

    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    document.getElementById('jobsKind').addEventListener('change', (event) => event.target.form.submit());
    plan();
})();
