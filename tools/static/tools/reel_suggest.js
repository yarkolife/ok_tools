/* Parts and hooks prepared at night: cards above the strip.
 *
 * A click on a card or a hook only fills in the page; nothing is made.
 */
(function () {
    'use strict';

    const SHOWN = 3;      // hooks of a card before "More hooks"

    const byId = id => document.getElementById(id);

    function element(tag, className, text) {
        const one = document.createElement(tag);
        if (tag === 'button') one.type = 'button';
        if (className) one.className = className;
        if (text !== undefined) one.textContent = text;
        return one;
    }

    const clock = seconds => {
        const whole = Math.floor(seconds);
        const pad = number => String(number).padStart(2, '0');
        const [h, m, s] = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60];
        return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
    };

    window.reelSuggest = function (page) {
        const { words, urls, fill } = page;
        const cards = byId('suggestCards');
        const open = new Set();   // cards that show all hooks
        let shown = '';
        let choices = [];         // [button, part, hook]
        let fitting = false;

        const mine = () => page.state().suggestions;

        async function send(action) {
            try {
                page.take(await page.ask(urls.suggestions, { action }), false);
            } catch (error) {
                page.complain(error.message);
            }
        }

        function picture(part, index, found) {
            const button = element('button', 'reel-card-picture');
            const image = element('img');
            image.alt = '';
            image.src = `${urls.suggestions}?part=${index}&v=${encodeURIComponent(found.made)}`;
            button.append(image, element('span', '', '▶'));
            button.setAttribute('aria-label', words.listen);
            button.onclick = () => {
                for (const other of cards.querySelectorAll('video')) other.pause();
                const video = element('video', 'reel-card-picture');
                video.controls = video.playsInline = true;
                // The small copy is made on the first request, that takes some seconds.
                video.poster = image.src;
                video.src = `${urls.part}?video=${found.video}&second=${part.second}`;
                button.replaceWith(video);
                video.closest('.reel-card').classList.add('is-playing');
                video.play().catch(() => { /* Sound may need a tap on the controls. */ });
            };
            return button;
        }

        function hookButton(part, hook, found) {
            const button = element('button', 'reel-card-hook');
            const type = [...byId('hookType').options].find(option => option.value === hook.type);
            button.append(element('b', '', hook.zeile1), element('span', '', hook.zeile2), element('small', '', type ? type.text : ''));
            button.onclick = () => page.choose(found.video, part.second, hook);
            choices.push([button, part, hook]);
            return button;
        }

        /* Words understood differently the second time are underlined. */
        function spoken(part) {
            const line = element('p');
            for (const piece of part.text.split(/([\p{L}]+)/u)) {
                if ((part.doubt || []).includes(piece.toLowerCase())) {
                    const word = element('u', '', piece);
                    word.title = words.doubt;
                    line.append(word);
                } else line.append(piece);
            }
            return line;
        }

        function card(part, index, found) {
            const box = element('article', 'reel-card');
            const side = element('div', 'reel-card-side');
            const take = element('button', 'editor-button', words.take);
            take.onclick = () => page.choose(found.video, part.second, null);
            choices.push([box, part, null]);
            side.append(picture(part, index, found), take);
            const text = element('div', 'reel-card-text');
            text.append(element('b', '', `${clock(part.second)}${part.face < 0.1 ? ` · ${words.noFace}` : ''}`), spoken(part));
            const hooks = part.hooks || [];
            text.append(...hooks.slice(0, open.has(index) ? hooks.length : SHOWN).map(hook => hookButton(part, hook, found)));
            if (hooks.length > SHOWN && !open.has(index)) {
                const more = element('button', 'editor-button', `${words.more} (${hooks.length - SHOWN})`);
                more.onclick = () => {
                    open.add(index);
                    more.replaceWith(...hooks.slice(SHOWN).map(hook => hookButton(part, hook, found)));
                    showChoice();
                };
                text.append(more);
            }
            box.append(side, text);
            return box;
        }

        /* Again only if something is different: a playing video must not stop. */
        function show() {
            const found = mine();
            byId('suggestions').hidden = !found || !page.state().videos.length;
            if (!found) return;
            const now = JSON.stringify(found);
            if (now === shown) return;
            shown = now;
            choices = [];
            byId('suggestNote').textContent = found.moved ? words.suggestMoved
                : found.status === 'failed' ? `${words.suggestFailed} ${found.error}`
                    : { waiting: words.suggestWaiting, empty: words.suggestEmpty,
                        working: fill(words.suggestWorking, { percent: `${found.heard} %` }),
                        done: found.doubtful ? words.suggestDoubt : words.suggestDone }[found.status] || '';
            byId('suggestNote').classList.toggle('is-warning', Boolean(found.doubtful || found.status === 'failed'));
            byId('suggestCheck').hidden = !found.parts.length;
            byId('suggestDoubt').hidden = !found.parts.some(part => (part.doubt || []).length);
            cards.replaceChildren(...(found.moved ? [] : found.parts.map((part, index) => card(part, index, found))));
            const again = byId('suggestAgain');
            again.hidden = found.on === false || found.status === 'waiting' || found.status === 'working';
            again.textContent = found.status ? words.suggestAgain : words.suggestAsk;
            showChoice();
            if (found.moved && !fitting) {
                fitting = true;
                send('fit').finally(() => { fitting = false; });
            }
        }

        function showChoice() {
            const { start, hook, video } = page.settings();
            const found = mine();
            for (const [item, part, one] of choices) {
                const here = start.mode === 'manual' && Math.abs(start.second - part.second) < 0.02 && video === found.video;
                if (one) item.setAttribute('aria-pressed', String(Boolean(here && hook && hook.zeile1 === one.zeile1 && hook.zeile2 === one.zeile2)));
                else item.classList.toggle('is-chosen', here);
            }
        }

        const again = byId('suggestAgain');
        again.onclick = async () => {
            if (!page.canAct() || !mine() || again.hidden || again.disabled) return;
            if (mine().parts.length && !await window.reelAsk(words.sureAgain)) return;
            if (!page.canAct() || !mine() || again.hidden || again.disabled) return;
            again.disabled = true;
            try {
                await send('again');
            } finally {
                again.disabled = false;
            }
        };

        return { show, showChoice };
    };
}());
