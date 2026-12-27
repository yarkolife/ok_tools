/* Prepared parts and hooks: cards above the strip.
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
                page.take(await page.ask(urls.suggestions, { action, made: mine().made || '' }));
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
            const hooks = part.hooks || [];
            const heading = [clock(part.second)];
            if (part.music) heading.push(words.music);
            if (part.face < 0.1) heading.push(words.noFace);
            text.append(element('b', '', heading.join(' · ')));
            text.append(part.music ? element('p', '', hooks.length ? words.musicHooks : words.musicFound) : spoken(part));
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

        function note(found) {
            if (found.moved) return words.suggestMoved;
            if (found.status === 'failed') return `${words.suggestFailed} ${found.error}`;
            if (found.status === 'waiting') return found.now ? words.nowWaiting : words.suggestWaiting;
            if (found.status === 'working') {
                if (found.now && found.step) return fill(words.nowHooks, found.step);
                return fill(found.now ? words.nowWorking : words.suggestWorking, { percent: `${found.heard} %` });
            }
            if (found.status === 'done') return found.doubtful ? words.suggestDoubt : words.suggestDone;
            return found.status === 'empty' ? words.suggestEmpty : '';
        }

        const running = found => found.status === 'waiting' || found.status === 'working';

        function show() {
            const found = mine();
            byId('suggestions').hidden = !found || !page.state().videos.length;
            if (!found) return;
            byId('suggestNote').textContent = note(found);
            byId('suggestNote').classList.toggle('is-warning', Boolean(found.doubtful || found.status === 'failed'));
            byId('suggestCheck').hidden = !found.parts.some(part => !part.music);
            byId('suggestDoubt').hidden = !found.parts.some(part => (part.doubt || []).length);
            again.hidden = found.on === false || running(found);
            again.textContent = found.status ? words.suggestAgain : words.suggestAsk;
            now.hidden = found.on === false || (found.now && running(found));
            now.textContent = fill(words.suggestNow, { minutes: found.minutes });
            // Progress alone must not stop a playing video.
            const key = JSON.stringify([found.video, found.made, found.moved, found.parts]);
            if (key === shown) return;
            shown = key;
            choices = [];
            open.clear();
            cards.replaceChildren(...(found.moved ? [] : found.parts.map((part, index) => card(part, index, found))));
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
        const now = byId('suggestNow');
        async function prepare(button, action, question) {
            if (!page.canAct() || !mine() || button.hidden || button.disabled) return;
            again.disabled = now.disabled = true;
            try {
                if (mine().parts.length && !await window.reelAsk(question)) return;
                if (page.canAct() && mine() && !button.hidden) await send(action);
            } finally {
                again.disabled = now.disabled = false;
            }
        }
        again.onclick = () => prepare(again, 'again', words.sureAgain);
        now.onclick = () => prepare(now, 'now', words.sureNow);

        return { show, showChoice, clock, preparing: () => mine()?.now && running(mine()) };
    };
}());
