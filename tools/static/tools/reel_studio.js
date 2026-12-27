/* The page of one reel.
 *
 * The server keeps everything: the page sends the settings about a second
 * after a change and asks for the state while hooks or a reel are being made.
 */
(function () {
    'use strict';

    const SAVE_AFTER = 1000;
    const RETRY_AFTER = 5000;
    const POLL = 4000;

    const byId = id => document.getElementById(id);
    const words = window.reelWords;
    const urls = window.reelUrls;
    const token = document.querySelector('#reel [name=csrfmiddlewaretoken]').value;
    const fill = (text, values) => text.replace(/\{(\w+)\}/g, (all, key) => (key in values ? values[key] : all));
    const lang = document.documentElement.lang || 'de';
    const clock = (value, options) => new Date(value).toLocaleString(lang, options);
    const moment = value => clock(value, { dateStyle: 'medium', timeStyle: 'short' });

    let state = JSON.parse(byId('reelStart').textContent);
    let settings = state.settings;
    let dirty = false;
    let failing = false;
    let saving = null;
    let timer = null;
    let stopped = false;      // somebody else changed the reel: nothing is sent any more
    let busy = false;
    let pollTimer = null;
    let refreshPending = false;
    let reading = null;
    let ctas = [];
    let part = null;
    let suggest = null;

    async function ask(url, data, extra) {
        let response;
        try {
            response = await fetch(url, data === undefined ? { headers: { Accept: 'application/json' } } : {
                method: 'POST', body: JSON.stringify(data),
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token }, ...extra });
        } catch (error) {
            throw new Error(words.offline);
        }
        const answer = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error(answer.error || answer.detail || `${words.offline} (${response.status})`);
            error.code = answer.code;
            throw error;
        }
        return answer;
    }

    function complain(message, reload) {
        const box = byId('problem');
        box.hidden = !message;
        box.textContent = message || '';
        if (reload) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'editor-button';
            button.textContent = words.reload;
            button.style.marginLeft = '12px';
            button.onclick = () => location.reload();
            box.append(button);
        }
        if (message) box.scrollIntoView({ block: 'center' });
    }

    function showSaved(text, bad) {
        byId('saved').textContent = text;
        byId('saved').classList.toggle('is-error', Boolean(bad));
    }

    // ----- saving ---------------------------------------------------------

    function changed() {
        dirty = true;
        showSaved(words.saving);
        clearTimeout(timer);
        timer = setTimeout(save, SAVE_AFTER);
        showChoice();
    }

    /* Resolves to true when the server has what the page shows. */
    function save() {
        clearTimeout(timer);
        if (saving) return saving;
        if (stopped) return false;
        if (!dirty) return true;
        saving = flush();
        return saving;
    }

    // All callers wait for the same sequence of revisions.
    async function flush() {
        try {
            while (dirty) {
                clearTimeout(timer);
                if (!await saveOne()) return false;
            }
            return true;
        } finally {
            saving = null;
            if (refreshPending) poll();
        }
    }

    async function saveOne() {
        dirty = false;
        let answer;
        try {
            answer = await ask(urls.state, { settings, revision: state.revision }, { keepalive: true });
        } catch (error) {
            dirty = true;
            clearTimeout(timer);
            if (error.code === 'changed') {
                stopped = true;
                showSaved('');
                complain(error.message, true);
                showButtons();
            } else {
                failing = true;
                showSaved(words.unsaved, true);
                timer = setTimeout(save, RETRY_AFTER);
            }
            return false;
        }
        state.revision = answer.revision;
        state.saved = true;
        if (state.done) state.done.changed = answer.changed;
        failing = false;
        if (!dirty) showSaved(fill(words.saved, { time: clock(Date.now(), { timeStyle: 'short' }) }));
        byId('remove').hidden = Boolean(state.done);
        showChangedNote();
        return true;
    }

    function hide() {
        // A frozen request may finish long after the page returns.
        reading = null;
        clearTimeout(pollTimer);
        if (dirty) save();
    }

    function resume() {
        if (document.hidden) return;
        refreshPending = true;
        poll();
    }

    document.addEventListener('visibilitychange', () => document.hidden ? hide() : resume());
    addEventListener('pagehide', hide);
    addEventListener('pageshow', event => { if (event.persisted) resume(); });
    addEventListener('beforeunload', event => { if (dirty && !stopped && (saving || failing)) event.preventDefault(); });

    // ----- buttons --------------------------------------------------------

    const canAct = () => !busy && !stopped;

    async function act(name) {
        if (!canAct()) return;
        if (reading) {
            reading = null;
            pollTimer = setTimeout(poll, POLL);
        }
        busy = true;
        showButtons();
        complain('');
        try {
            if (await save()) {
                take(await ask(urls[name], { revision: state.revision }), name === 'restore' || name === 'discard');
            } else if (!stopped) {
                complain(words.offline);
            }
        } catch (error) {
            complain(error.message, error.code === 'changed');
        }
        busy = false;
        showButtons();
        if (refreshPending) poll();
    }

    byId('makeHooks').onclick = () => act('hooks');
    byId('render').onclick = async () => {
        if (!canAct()) return;
        // A frame moved by hand must not stay behind when the part was moved right before.
        busy = true;
        showButtons();
        byId('renderStatus').textContent = words.working;
        await part.ready();
        busy = false;
        await act('render');
        byId('renderStatus').textContent = state.rendering ? words.working : '';
    };
    for (const [id, question] of [['restore', words.sureRestore], ['discard', words.sureDiscard], ['remove', words.sureRemove]]) {
        const button = byId(id);
        button.onclick = async () => {
            if (!canAct() || button.disabled || button.hidden || !await window.reelAsk(question)) return;
            if (!canAct() || button.disabled || button.hidden) return;
            await act(id === 'remove' ? 'discard' : id);
            if (id === 'remove' && !state.saved) location.href = urls.list;
        };
    }

    // ----- the state of the server ----------------------------------------

    /* New settings are only taken over if nothing was typed here meanwhile. */
    function take(answer, force) {
        const other = answer.revision !== state.revision;
        const typed = dirty || saving || answer.revision < state.revision;
        if (other && typed && !force) answer = { ...answer, revision: state.revision };
        else if (other) {
            clearTimeout(timer);
            dirty = false;
            settings = answer.settings;
        }
        const show = settings === answer.settings;
        state = answer;
        if (show) showFields();
        showState();
    }

    /* An answer to a button; a question on its way since before must not undo it. */
    function takeNow(answer) {
        reading = null;
        take(answer, false);
        clearTimeout(pollTimer);
        pollTimer = setTimeout(poll, POLL);
    }

    async function poll() {
        clearTimeout(pollTimer);
        if (document.hidden || stopped || reading) return;
        if ((refreshPending || state.rendering || state.hooksRunning || suggest.preparing()) && !busy && !saving) {
            const request = ask(urls.state);
            reading = request;
            refreshPending = false;
            try {
                const answer = await request;
                if (reading === request && canAct()) take(answer, false);
            } catch (error) { /* the next round asks again */ }
            if (reading !== request) return;
            reading = null;
            refreshPending = false;
        }
        pollTimer = setTimeout(poll, POLL);
    }

    function showButtons() {
        byId('render').disabled = busy || stopped || state.rendering;
        byId('makeHooks').disabled = busy || stopped || state.hooksRunning;
        for (const id of ['restore', 'discard', 'remove']) byId(id).disabled = busy || stopped || state.rendering;
    }

    function setVideo(element, url) {
        if (element.dataset.url === url) return;
        element.dataset.url = url;
        if (url) element.src = url; else element.removeAttribute('src');
        element.load();
    }

    const made = version => !version.at ? '' : fill(version.by ? words.madeBy : words.made, { at: moment(version.at), name: version.by });

    function showChangedNote() {
        const note = state.done && state.done.known && state.done.changed;
        byId('doneChanged').hidden = !note;
        byId('discard').hidden = !note;
    }

    function showState() {
        const { done, previous, post } = state;
        byId('doneBox').hidden = !done;
        if (done) {
            // The name stays the same when the reel is made again.
            setVideo(byId('doneVideo'), `${done.url}?v=${encodeURIComponent(done.at)}`);
            byId('doneInfo').textContent = made(done);
            byId('doneHook').textContent = done.hook ? `„${done.hook}“` : '';
            byId('doneUnknown').hidden = done.known;
            byId('doneDownload').href = done.download;
        }
        showChangedNote();
        byId('previousBox').hidden = !previous;
        if (previous) {
            byId('previousInfo').textContent = [
                made(previous), previous.hook ? `„${previous.hook}“` : '',
                fill(words.until, { date: clock(previous.until, { dateStyle: 'medium' }) })].filter(Boolean).join(' · ');
            byId('previousWatch').href = previous.url;
        }
        byId('postBox').hidden = !post;
        if (post) {
            byId('postLink').textContent = post.label;
            byId('postLink').href = post.url;
            byId('postNoHook').hidden = !post.noHook;
        }
        byId('published').hidden = !(post && post.published);
        byId('render').textContent = done ? words.again : words.make;
        byId('renderStatus').textContent = state.rendering ? words.working : '';
        byId('renderError').hidden = !state.renderError;
        byId('renderError').textContent = state.renderError
            ? `${words.failed} ${state.renderError}${done ? `\n${words.kept}` : ''}` : '';
        byId('remove').hidden = Boolean(done) || !state.saved;
        suggest.show();
        showChoice();
        showButtons();
    }

    const typeName = type => [...byId('hookType').options].find(option => option.value === type)?.text || '';
    const chosen = one => settings.hook && one.zeile1 === settings.hook.zeile1 && one.zeile2 === settings.hook.zeile2;
    const visibleHooks = 3;
    let hookList = '';
    let hookLimit = 0;

    function hooksStatus() {
        if (state.hooksError) return state.hooksError;
        if (state.hooksRunning) return state.hooksListen ? words.hooksListening : words.hooksWorking;
        if (!state.hooks.length) return '';
        if (state.hooksType) {
            const label = fill(words.hooksFor, { type: typeName(state.hooksType) });
            return state.hooksListen ? `${label} ${words.hooksQuiet}` : label;
        }
        const { start } = settings;
        const seconds = settings.path ? null : video()?.seconds;
        const at = start.mode === 'manual' ? start.second : start.mode === 'zero' ? 0
            : seconds ? Math.max(0, seconds / 2 - 7.5) : null;
        const { second, source } = state.hooks[0];
        return source !== (settings.path || video()?.id) || (at !== null && Math.abs(at - second) > 2)
            ? fill(words.hooksMoved, { time: suggest.clock(second) }) : words.hooksSpoken;
    }

    function showHooks(limit) {
        const box = byId('hooks');
        const hooks = state.hooks;
        hookLimit = limit;
        box.replaceChildren(...hooks.slice(0, limit).map(hook => {
            const button = document.createElement('button');
            button.type = 'button';
            button.setAttribute('aria-pressed', 'false');
            const lines = [['b', hook.zeile1], ['span', hook.zeile2]];
            if (hook.type) lines.push(['small', typeName(hook.type)]);
            for (const [tag, text] of lines) {
                const line = document.createElement(tag);
                line.textContent = text;
                button.append(line);
            }
            button.onclick = () => {
                settings.hook = { zeile1: hook.zeile1, zeile2: hook.zeile2 };
                if (hook.type && hook.type !== settings.hook_type) {
                    byId('hookType').value = settings.hook_type = hook.type;
                    loadCtas();
                }
                byId('hook1').value = hook.zeile1;
                byId('hook2').value = hook.zeile2;
                changed();
            };
            return button;
        }));
        if (hooks.length > limit) {
            const more = document.createElement('button');
            more.type = 'button';
            more.textContent = `${words.more} (${hooks.length - limit})`;
            more.onclick = () => {
                showHooks(hooks.length);
                showChoice();
            };
            box.append(more);
        }
    }

    function showChoice() {
        byId('hooksStatus').textContent = hooksStatus();
        const key = JSON.stringify([state.hooksType, state.hooks]);
        const hooks = state.hooks;
        const all = state.hooksType || hooks.slice(visibleHooks).some(chosen);
        if (key !== hookList || (all && hookLimit < hooks.length)) {
            showHooks(all ? hooks.length : Math.min(visibleHooks, hooks.length));
        }
        hookList = key;
        hooks.slice(0, hookLimit).forEach((hook, index) => {
            byId('hooks').children[index].setAttribute('aria-pressed', String(Boolean(chosen(hook))));
        });
        for (const own of document.querySelectorAll('[data-own]')) own.hidden = !(own.dataset.own in settings.texts);
        part.showHook();
        suggest.showChoice();
    }

    // ----- the fields -----------------------------------------------------

    // MPEG-2 and other formats of the playout.
    byId('player').addEventListener('error', () => {
        if (!byId('player').dataset.url) return;
        showPlayer(false);
    });

    const textOf = key => (key in settings.texts ? settings.texts[key] : state.license[key]);
    const video = () => state.videos.find(one => one.id === settings.video) || state.videos[0];

    function showVideo() {
        const one = settings.path ? null : video();
        const url = one ? one.stream : '';
        setVideo(byId('player'), url);
        showPlayer(Boolean(url));
        part.show(one);
    }

    function showPlayer(good) {
        byId('player').hidden = byId('useTime').hidden = !good;
        byId('noPlayer').hidden = good;
    }

    function showFields() {
        for (const field of document.querySelectorAll('[data-text]')) field.value = textOf(field.dataset.text);
        byId('location').value = settings.location;
        byId('noVideo').hidden = state.videos.length > 0;
        byId('videoBox').hidden = !state.videos.length;
        byId('video').replaceChildren(...state.videos.map(one => {
            const length = !one.seconds ? '' : ` · ${Math.floor(one.seconds / 60)}:${String(Math.floor(one.seconds % 60)).padStart(2, '0')}`;
            return new Option(`${one.name} (${one.place})${length}`, one.id);
        }));
        if (video()) byId('video').value = video().id;
        byId('path').value = settings.path;
        if (settings.path) byId('pathBox').open = true;
        byId('hookType').value = settings.hook_type;
        byId('hook1').value = settings.hook ? settings.hook.zeile1 : '';
        byId('hook2').value = settings.hook ? settings.hook.zeile2 : '';
        byId('badge').checked = settings.badge;
        showCtas();
        showVideo();
        showChoice();
    }

    function showCtas() {
        const select = byId('cta');
        const label = one => [one.zeile1, one.zeile2].filter(Boolean).join(' — ');
        const chosen = settings.cta;
        const all = [...ctas];
        // The chosen text stays, also when another hook type offers others.
        if (chosen && !all.some(one => label(one) === label(chosen))) all.push(chosen);
        while (select.options.length > 1) select.remove(1);
        all.forEach((one, index) => {
            const option = new Option(label(one), index);
            option.cta = { zeile1: one.zeile1, zeile2: one.zeile2 };
            option.selected = Boolean(chosen && label(one) === label(chosen));
            select.add(option);
        });
        if (!chosen) select.value = '';
    }

    async function loadCtas() {
        try {
            ctas = (await ask(`${urls.cta}?hook_type=${encodeURIComponent(settings.hook_type)}`)).options || [];
        } catch (error) {
            ctas = [];
        }
        showCtas();
    }

    for (const field of document.querySelectorAll('[data-text]')) {
        field.oninput = () => {
            const key = field.dataset.text;
            if (field.value === state.license[key]) delete settings.texts[key]; else settings.texts[key] = field.value;
            changed();
        };
    }
    for (const button of document.querySelectorAll('[data-back]')) {
        button.onclick = () => {
            const key = button.dataset.back;
            delete settings.texts[key];
            byId(`text_${key}`).value = state.license[key];
            byId(`text_${key}`).focus();
            changed();
        };
    }
    byId('location').oninput = event => { settings.location = event.target.value; changed(); };
    byId('path').oninput = event => { settings.path = event.target.value.trim(); showVideo(); changed(); };
    byId('video').onchange = event => { settings.video = Number(event.target.value); showVideo(); changed(); };
    byId('hookType').onchange = event => { settings.hook_type = event.target.value; changed(); loadCtas(); };
    for (const id of ['hook1', 'hook2']) {
        byId(id).oninput = () => {
            const hook = { zeile1: byId('hook1').value.trim(), zeile2: byId('hook2').value.trim() };
            settings.hook = hook.zeile1 || hook.zeile2 ? hook : null;
            changed();
        };
    }
    byId('cta').onchange = event => { settings.cta = event.target.selectedOptions[0].cta || null; changed(); };
    byId('badge').onchange = event => { settings.badge = event.target.checked; changed(); };

    part = window.reelPart
        ? window.reelPart({ ask, words, urls, fill, changed, settings: () => settings, state: () => state })
        : { show() {}, showHook() {}, ready: () => Promise.resolve() };
    suggest = window.reelSuggest({
        ask, words, urls, fill, complain, settings: () => settings, state: () => state, take: takeNow, canAct,
        /* A part, and maybe one of its hooks, as if chosen below by hand. */
        choose(video, second, hook) {
            settings.path = '';
            settings.video = video;
            const length = (state.videos.find(one => one.id === video) || {}).seconds || null;
            const { start } = settings;
            if (start.mode !== 'manual' || start.second !== second) settings.frame = null;
            settings.start = { mode: 'manual', second, length };
            const other = hook && hook.type !== settings.hook_type;
            if (hook) {
                settings.hook = { zeile1: hook.zeile1, zeile2: hook.zeile2 };
                settings.hook_type = hook.type;
            }
            showFields();
            changed();
            if (other) loadCtas();
        },
    });
    showFields();
    showState();
    if (state.edited.at) showSaved(fill(words.saved, { time: moment(state.edited.at) }));
    loadCtas();
    poll();
}());
