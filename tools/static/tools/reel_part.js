/* The 15 seconds of a reel: choosing them and placing the upright frame.
 *
 * The server prepares a small copy of the part and says where its shots begin
 * and where the faces are. Only positions moved by hand are kept in the draft;
 * without them the server places the frame the same way when it makes the reel.
 * A shot with a path has a frame that goes with a face.
 */
(function () {
    'use strict';

    const SECONDS = 15;
    const FPS = 25;
    const PATH_STEP = 5;      // frames between two points of a path
    const WAIT = 700;
    const HOOK_SECONDS = 3.5;
    const CENTRED = ['intrige', 'emotion'];   // hook types with the text in the middle

    const byId = id => document.getElementById(id);
    const limit = (value, low, high) => Math.max(low, Math.min(high, value));

    function clock(seconds) {
        const tenths = Math.round(seconds * 10);
        const pad = number => String(number).padStart(2, '0');
        const [h, m, s] = [Math.floor(tenths / 36000), Math.floor(tenths / 600) % 60, Math.floor(tenths / 10) % 60];
        return `${h ? `${h}:${pad(m)}` : m}:${pad(s)}${tenths % 10 ? `,${tenths % 10}` : ''}`;
    }

    /* 754,5 or 12:34,5 or 1:02:03; NaN if it is no time. */
    function seconds(text) {
        const parts = text.trim().replace(',', '.').split(':');
        if (parts.length > 3 || !parts.every(part => /^\d+(\.\d+)?$/.test(part))) return NaN;
        return Math.round(parts.reduce((sum, part) => sum * 60 + Number(part), 0) * 100) / 100;
    }

    window.reelPart = function (page) {
        const { words, fill } = page;
        const player = byId('partVideo');
        const canvas = byId('reelCanvas');
        const picture = canvas.getContext('2d');
        let video = null;         // the chosen video file
        let part = null;          // what the server found: size, seconds, shots
        let shots = [];           // with the positions as they are now
        let loaded = '';          // which part is shown
        let wanted = '';
        let timer = null;
        let drawing = 0;
        let dragged = null;       // while the window is pulled along the strip
        let resting = false;      // the page has folded this up
        let stripLeft = false;    // and pictures of the strip are still missing
        const waiting = [];       // who wants to know when the part is ready

        const latest = () => (video.seconds ? Math.max(0, video.seconds - SECONDS) : 86400);
        const second = () => {
            const start = page.settings().start;
            if (start.mode === 'zero') return 0;
            if (start.mode === 'manual') return start.second;
            return video.seconds ? Math.round(Math.max(0, video.seconds / 2 - SECONDS / 2) * 100) / 100 : null;
        };

        // ----- the place in the video -------------------------------------

        function choose(value, final) {
            value = Math.round(limit(value, 0, latest()) * 100) / 100;
            if (!final) {
                dragged = value;
                showPlace();
                return;
            }
            dragged = null;
            const start = page.settings().start;
            Object.assign(start, { mode: 'manual', second: value, length: video.seconds });
            // A place belongs to the file it was chosen in, also if a better one is added later.
            page.settings().video = video.id;
            page.changed();
            showPlace();
            load();
        }

        function showPlace() {
            const at = dragged ?? second();
            const total = video.seconds;
            byId('startTime').value = at === null ? '' : clock(at);
            byId('totalTime').textContent = total ? fill(words.ofTotal, { time: clock(total) }) : '';
            byId('toMiddle').hidden = page.settings().start.mode === 'auto';
            const strip = byId('strip');
            strip.hidden = !total;
            if (total && at !== null) {
                const mark = byId('stripWindow');
                mark.style.left = `${at / total * 100}%`;
                mark.style.width = `${Math.min(SECONDS, total) / total * 100}%`;
                strip.setAttribute('aria-valuemax', Math.round(latest()));
                strip.setAttribute('aria-valuenow', Math.round(at));
                strip.setAttribute('aria-valuetext', clock(at));
            }
            const { mode, length } = page.settings().start;
            const beyond = mode === 'manual' && total && at >= total;
            const replaced = mode === 'manual' && length && total && Math.abs(length - total) > 1;
            byId('partNote').hidden = !beyond && !replaced;
            byId('partNote').textContent = beyond ? words.beyond : replaced ? words.replaced : '';
        }

        /* One picture after the other: the network storage is slow with several at once. */
        async function loadStrip(goOn) {
            const mine = video;
            const all = [...document.querySelectorAll('#strip img')];
            stripLeft = false;
            if (!goOn) for (const box of all) box.removeAttribute('src');
            const boxes = all.map((box, number) => [number, box]).filter(([, box]) => !box.hasAttribute('src'));
            if (!mine.seconds) return;
            for (const [number, box] of boxes) {
                await new Promise(done => {
                    box.onload = box.onerror = done;
                    box.src = `${page.urls.strip}?video=${mine.id}&frame=${number}`;
                });
                if (video !== mine || resting) {
                    if (video === mine) stripLeft = true;
                    return;
                }
            }
        }

        // Both controls share one pointer. Safari can take it back to scroll.
        let grip = null;
        function track(box, begin, slide, finish, cancel) {
            const active = event => grip && grip.box === box && grip.id === event.pointerId;
            box.onpointerdown = event => {
                if (event.button || grip || event.isPrimary === false) return;
                grip = { box, id: event.pointerId, from: event.clientX, top: event.clientY,
                    touch: event.pointerType === 'touch', moved: false };
                box.setPointerCapture(grip.id);
                begin(event, grip);
            };
            box.onpointermove = event => {
                if (!active(event)) return;
                const dx = event.clientX - grip.from;
                if (grip.touch && !grip.moved && (Math.abs(dx) < 6 || Math.abs(dx) <= Math.abs(event.clientY - grip.top))) return;
                slide(event, grip, dx);
            };
            box.onpointerup = event => {
                if (!active(event)) return;
                const last = grip;
                grip = null;
                finish(event, last);
            };
            box.onpointercancel = box.onlostpointercapture = event => {
                if (!active(event)) return;
                const last = grip;
                grip = null;
                cancel(last);
            };
        }

        const strip = byId('strip');
        const under = event => {
            const box = strip.getBoundingClientRect();
            return (event.clientX - box.left) / box.width * video.seconds - SECONDS / 2;
        };
        track(strip, (event, drag) => {
            if (!drag.touch) choose(under(event), false);
        }, (event, drag) => {
            drag.moved = true;
            choose(under(event), false);
        }, event => choose(dragged ?? under(event), true), () => {
            dragged = null;
            showPlace();
        });
        const steps = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -15, PageUp: 15 };
        strip.onkeydown = event => {
            const step = steps[event.key] ?? { Home: -1e9, End: 1e9 }[event.key];
            if (!step) return;
            event.preventDefault();
            choose((second() ?? 0) + step, true);
        };
        for (const button of document.querySelectorAll('[data-step]')) {
            button.onclick = () => choose((second() ?? 0) + Number(button.dataset.step), true);
        }
        byId('startTime').onchange = event => {
            const value = seconds(event.target.value);
            event.target.classList.toggle('is-wrong', Number.isNaN(value));
            if (!Number.isNaN(value)) choose(value, true);
        };
        byId('startOnlyTime').onchange = event => {
            const empty = !event.target.value.trim();
            const value = empty ? null : seconds(event.target.value);
            event.target.classList.toggle('is-wrong', Number.isNaN(value));
            if (Number.isNaN(value)) return;
            page.settings().start = { mode: empty ? 'auto' : 'manual', second: value, length: null };
            page.changed();
        };
        byId('toMiddle').onclick = () => {
            page.settings().start = { mode: 'auto', second: null, length: null };
            page.changed();
            showPlace();
            load();
        };
        byId('useTime').onclick = () => choose(byId('player').currentTime, true);

        // ----- the small copy ---------------------------------------------

        let firstTimer = null;
        let warming = null;
        let seekTo = null;

        function applySeek() {
            if (seekTo === null || !player.readyState || warming) return;
            player.currentTime = seekTo;
            seekTo = null;
        }

        function stopWarmup() {
            clearTimeout(firstTimer);
            if (!warming) return;
            player.pause();
            player.muted = warming.muted;
            warming = null;
            applySeek();
        }

        function warmUp() {
            clearTimeout(firstTimer);
            if (loaded && loaded === wanted) firstTimer = setTimeout(() => firstPicture(loaded), 600);
        }

        // Safari may wait for play() before decoding even the first picture.
        async function firstPicture(key) {
            if (key !== wanted || resting || document.hidden || !player.paused || player.readyState >= 2) return;
            const attempt = { muted: player.muted };
            warming = attempt;
            player.muted = true;
            try {
                await player.play();
            } catch {
                // Autoplay may need a user gesture.
                if (warming === attempt) stopWarmup();
                return;
            }
            if (warming !== attempt) return;
            seekTo = seekTo ?? 0;
            stopWarmup();
            showFrame();
        }

        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) {
                warmUp();
                return;
            }
            stopWarmup();
            player.pause();
        });

        function tell(text, bad) {
            byId('partStatus').textContent = text;
            byId('partStatus').classList.toggle('reels-error', Boolean(bad));
        }

        /* What is shown belongs to another part until the new one is there: nobody may change it. */
        function pause(on) {
            byId('part').classList.toggle('is-waiting', on);
            byId('part').inert = on;
        }

        const tellReady = () => { for (const done of waiting.splice(0)) done(); };

        function load() {
            const at = video ? second() : null;
            const key = at !== null && !(video.seconds && at >= video.seconds) ? `${video.id}|${at}` : '';
            if (key === wanted) return;
            wanted = key;
            clearTimeout(timer);
            seekTo = null;
            stopWarmup();
            player.pause();
            byId('part').hidden = !key;
            pause(true);
            tell(key ? words.preparing : '');
            if (!key) tellReady();
            if (key) timer = setTimeout(() => fetchPart(key, video.id, at), loaded ? WAIT : 0);
        }

        async function fetchPart(key, id, at) {
            try {
                const answer = await page.ask(page.urls.part, { video: id, second: at });
                if (key !== wanted) return;
                const response = await fetch(`${page.urls.part}?video=${id}&second=${at}`);
                if (!response.ok) throw new Error(words.offline);
                const file = await response.blob();
                if (key !== wanted) return;
                stopWarmup();
                const previous = player.src;
                player.src = URL.createObjectURL(file);
                if (previous) URL.revokeObjectURL(previous);
                part = answer;
                loaded = key;
                warmUp();
                pause(false);
                byId('wide').style.aspectRatio = `${part.width} / ${part.height}`;
                tell('');
                takeShots(id, at);
                tellReady();
            } catch (error) {
                if (key !== wanted) return;
                wanted = '';      // the next change tries again
                tellReady();
                tell(error.message, true);
            }
        }

        const cuts = () => page.state().cuts;
        const end = index => (index + 1 < shots.length ? shots[index + 1].at : part.seconds);

        /* Positions set by hand stay with their shot when the part is moved a little. */
        function takeShots(id, at) {
            if (grip && grip.box !== strip) grip = null;
            const frame = page.settings().frame;
            shots = part.shots.map(shot => ({ ...shot }));
            const same = frame && Math.abs(frame.second - at) < .02 && frame.shots.length === shots.length
                && shots.every((shot, index) => Math.abs(shot.at - frame.shots[index].at) < .02);
            if (!cuts()) for (const shot of shots) Object.assign(shot, { x: .5, by: 'middle', path: undefined });
            // Exactly what the reel will be made with, also from an older version.
            else if (frame && frame.video === id && same) shots = frame.shots.map(shot => ({ ...shot }));
            else if (frame && frame.video === id) {
                let kept = false;
                shots.forEach((shot, index) => {
                    const [from, to] = [at + shot.at, at + end(index)];
                    frame.shots.forEach((old, number) => {
                        if (old.by !== 'hand') return;
                        const begin = frame.second + old.at;
                        const stop = frame.second + (number + 1 < frame.shots.length ? frame.shots[number + 1].at : SECONDS);
                        if (Math.min(to, stop) - Math.max(from, begin) > Math.min(to - from, stop - begin) / 2) {
                            Object.assign(shot, { x: old.x, by: 'hand', path: undefined });
                            kept = true;
                        }
                    });
                });
                if (kept) keep();
            }
            showShots();
        }

        // ----- the frame --------------------------------------------------

        const current = () => {
            const frame = Math.floor(player.currentTime * FPS + .1);
            let index = 0;
            while (index + 1 < shots.length && Math.round(shots[index + 1].at * FPS) <= frame) index += 1;
            return index;
        };
        /* Middle of the frame in the picture shown now, as ffmpeg calculates it too. */
        const place = () => {
            const shot = shots[current()];
            if (!shot.path) return shot.x;
            const step = Math.max(0, Math.floor(player.currentTime * FPS + .1) - Math.round(shot.at * FPS)) / PATH_STEP;
            const last = shot.path.length - 1;
            const index = Math.min(Math.floor(step), last);
            const next = shot.path[Math.min(index + 1, last)];
            return shot.path[index] + (next - shot.path[index]) * (step - index);
        };
        const share = () => Math.min(1, part.height * 9 / 16 / part.width);

        /* The draft gets all shots as soon as one was moved, else nothing. */
        function keep() {
            const [id, at] = loaded.split('|').map(Number);
            const moved = shots.some(shot => shot.by === 'hand');
            if (moved) page.settings().video = id;
            page.settings().frame = moved
                ? { video: id, second: at, shots: shots.map(({ at: begin, x, by, path }) => ({ at: begin, x, by, path })) } : null;
            page.changed();
        }

        function move(x) {
            const half = share() / 2;
            Object.assign(shots[current()], { x: Math.round(limit(x, half, 1 - half) * 1e4) / 1e4, by: 'hand', path: undefined });
            showFrame();
        }

        function showShots() {
            byId('shots').replaceChildren(...shots.map((shot, index) => {
                const button = document.createElement('button');
                button.type = 'button';
                button.style.flexGrow = end(index) - shot.at;
                button.onclick = () => {
                    seekTo = shot.at + .02;
                    applySeek();
                };
                return button;
            }));
            showFrame();
        }

        function showFrame() {
            if (!part || !shots.length) return;
            const index = current();
            const shot = shots[index];
            const width = share();
            const box = byId('frame');
            box.hidden = !cuts() || width === 1;
            box.style.width = `${width * 100}%`;
            const x = place();
            box.style.left = `${(limit(x, width / 2, 1 - width / 2) - width / 2) * 100}%`;
            box.setAttribute('aria-valuenow', Math.round(x * 100));
            const how = one => ({ face: one.path ? words.byPath : words.byFace, hand: words.byHand, middle: words.byMiddle }[one.by]);
            [...byId('shots').children].forEach((button, number) => {
                button.setAttribute('aria-current', String(number === index));
                button.dataset.by = cuts() ? shots[number].by : '';
                button.textContent = `${number + 1}${button.dataset.by === 'middle' ? ' ?' : shots[number].path ? ' ↔' : ''}`;
                button.title = `${fill(words.shot, { number: number + 1, count: shots.length })}${cuts() ? `: ${how(shots[number])}` : ''}`;
            });
            byId('shotInfo').textContent = !cuts() ? '' : `${fill(words.shot, { number: index + 1, count: shots.length })}: ${how(shot)}`;
            byId('shotAuto').hidden = !cuts() || shot.by !== 'hand';
            byId('shotStill').hidden = !cuts() || !shot.path;
            byId('noCuts').hidden = cuts();
            draw();
        }

        function draw() {
            if (!part || player.readyState < 2) return;
            const [w, h] = [player.videoWidth, player.videoHeight];
            if (!w || !h) return;
            const [cutWidth, cutHeight] = [Math.min(w, h * 9 / 16), Math.min(h, w * 16 / 9)];
            const x = limit(place() * w - cutWidth / 2, 0, w - cutWidth);
            picture.drawImage(player, x, (h - cutHeight) / 2, cutWidth, cutHeight, 0, 0, canvas.width, canvas.height);
            byId('reelHook').hidden = player.currentTime >= HOOK_SECONDS;
            byId('partProgress').style.width = `${player.currentTime / part.seconds * 100}%`;
        }

        function follow() {
            showFrame();
            drawing = player.paused || player.ended ? 0 : requestAnimationFrame(follow);
        }

        player.onloadedmetadata = applySeek;
        player.onloadeddata = player.onseeked = () => showFrame();
        player.onplay = player.onpause = player.onended = () => {
            if (warming) return;
            byId('partPlay').textContent = player.paused || player.ended ? words.play : words.pause;
            if (!drawing) follow();
        };
        byId('partPlay').onclick = () => {
            stopWarmup();
            if (player.paused || player.ended) player.play().catch(error => { if (error.name !== 'AbortError') tell(error.message, true); });
            else player.pause();
        };

        const frame = byId('frame');
        track(frame, (event, drag) => {
            if (drag.touch) return;
            event.preventDefault();
            frame.focus();
            player.pause();       // else the next shot would be moved
            drag.x = place();
        }, (event, drag, dx) => {
            if (!drag.moved) {
                if (Math.abs(dx) < 3) return;
                if (drag.touch) {
                    player.pause();
                    drag.x = place();
                }
                drag.moved = true;
                drag.original = shots;
                shots = shots.map(shot => ({ ...shot }));
            }
            move(drag.x + dx / byId('wide').clientWidth);
        }, (event, drag) => {
            if (drag.moved) keep();
        }, drag => {
            if (!drag.moved) return;
            shots = drag.original;
            showFrame();
        });
        frame.onkeydown = event => {
            const step = { ArrowLeft: -.01, ArrowRight: .01 }[event.key];
            if (!step) return;
            event.preventDefault();
            player.pause();
            move(place() + step);
            keep();
        };
        byId('shotAuto').onclick = () => {
            const index = current();
            const { x, by, path } = part.shots[index];
            Object.assign(shots[index], { x, by, path });
            keep();
            showFrame();
        };
        byId('shotStill').onclick = () => {
            player.pause();
            move(shots[current()].x);
            keep();
        };

        // ----- for the page -----------------------------------------------

        return {
            /* The settings or the video have changed. */
            show(chosen) {
                const other = !video || !chosen || video.id !== chosen.id;
                if (other) {
                    grip = null;
                    dragged = null;
                }
                video = chosen;
                byId('choose').hidden = !video;
                byId('startOnly').hidden = Boolean(video);
                if (!video) {
                    const { mode, second: at } = page.settings().start;
                    byId('startOnlyTime').value = mode === 'manual' && at !== null ? clock(at) : '';
                    load();
                    return;
                }
                showPlace();
                if (other) loadStrip();
                const before = loaded;
                load();
                // The same part, but perhaps other positions, for example after discarding.
                if (part && before && before === wanted) takeShots(video.id, second());
            },
            /* Resolves when positions set by hand have gone along with a part moved just now. */
            ready() {
                const { frame } = page.settings();
                const moved = video && frame && wanted && wanted !== loaded && frame.shots.some(shot => shot.by === 'hand');
                return moved ? new Promise(done => { waiting.push(done); }) : Promise.resolve();
            },
            /* Folded up and opened again; a part on its way still arrives. */
            rest(on) {
                resting = on;
                if (on) {
                    stopWarmup();
                    player.pause();
                } else {
                    if (stripLeft) loadStrip(true);
                    warmUp();
                }
            },
            showHook() {
                const { hook, hook_type: type } = page.settings();
                byId('reelHook').classList.toggle('is-centred', CENTRED.includes(type));
                byId('reelHook1').textContent = hook ? hook.zeile1 : '';
                byId('reelHook2').textContent = hook ? hook.zeile2 : '';
            },
        };
    };
}());
