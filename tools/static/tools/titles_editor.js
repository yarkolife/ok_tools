/* Editor of the titles on a video.
 *
 * The page holds the design (see tools/services/titles.py) and changes it.
 * Every group is a picture drawn by the server, the same one the video gets;
 * moving it needs no request, other changes ask for new pictures.
 */
(function () {
    'use strict';

    const DRAW_AFTER = 120;       // ms without a change until new pictures are fetched
    const SAVE_AFTER = 1000;
    const RETRY_AFTER = 5000;
    const FRAME_AFTER = 120;
    const READ_AFTER = 700;
    const POLL = 4000;
    const SNAP = 1;               // percent of the width
    const UNDO_STEPS = 100;

    const byId = id => document.getElementById(id);
    const info = JSON.parse(byId('titlesStart').textContent);
    const words = window.titlesWords;
    const token = document.querySelector('#titles [name=csrfmiddlewaretoken]').value;
    const LINES = Object.keys(info.lines);
    const PARTS = ['intro', 'start', 'end', 'outro'];
    const CLIP_OF = { start: 'intro', end: 'outro' };
    const SIDE = { intro: 'start', start: 'start', end: 'end', outro: 'end' };
    const OPPOSITE = { intro: 'outro', start: 'end', end: 'start', outro: 'intro' };

    let design = info.design;
    let revision = info.revision;
    let which = 'start';
    let chosen = 'title';
    let clips = info.clips;
    let sets = info.sets;
    const now = { intro: 0, start: 0, end: 0, outro: 0 };
    const drawn = {};
    // Seconds that can be used by a part, and that its time line shows.
    let half;
    let lane;
    const history = [];
    let last = JSON.stringify(design);

    const copy = value => JSON.parse(JSON.stringify(value));
    const fill = (text, values) => text.replace(/\{(\w+)\}/g, (all, key) => (key in values ? values[key] : all));
    const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));
    const decimal = value => value.toLocaleString(document.documentElement.lang || 'de', {
        minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const part = () => design[which];
    const groupOf = key => part().groups.find(group => group.lines.includes(key));
    const textOf = key => (key in design.texts ? design.texts[key] : info.texts[key]);
    const isOn = key => part().lines[key].on && textOf(key).trim() !== '';

    const isClip = () => which === 'intro' || which === 'outro';
    const clipOf = name => clips.find(clip => clip.id === design.clips[name] && clip.seconds > 0);
    /* Whether the texts of a part come into the video; as shown_parts. */
    function isUsed(name) {
        const side = SIDE[name];
        const where = design.clips[CLIP_OF[side]] === null ? 'video' : design.where[side];
        return where === 'both' || (where === 'video') === (name === side);
    }

    /* A part keeps to its half of a short video, and to the length of a clip. */
    function measure() {
        const clip = isClip() ? clipOf(which) : null;
        const seconds = isClip() ? (clip ? clip.seconds : 0) : info.seconds;
        half = isClip() ? seconds : seconds / 2;
        lane = Math.max(info.shortest, Math.min(info.window, seconds));
        byId('seek').max = lane;
        now[which] = Math.min(now[which], lane);
    }

    /* The file of a part, for the requests of frames. */
    const fileOf = () => (isClip() ? (clipOf(which) ? '&clip=' + design.clips[which] : null)
        : info.seconds ? '&v=' + info.version : null);

    async function request(url, body, method = 'POST') {
        const options = body === undefined && method === 'POST' ? {} : {
            method, body: body instanceof FormData ? body : JSON.stringify(body),
            headers: { 'X-CSRFToken': token } };
        if (options.body && !(body instanceof FormData)) options.headers['Content-Type'] = 'application/json';
        const response = await fetch(url, options);
        if (!response.ok) {
            const answer = await response.json().catch(() => ({}));
            const error = new Error(typeof answer.error === 'string' ? answer.error : words.failure);
            error.status = response.status;
            error.code = answer.code;
            throw error;
        }
        return response;
    }

    function problem(text) {
        byId('problem').hidden = !text;
        byId('problem').textContent = text || '';
    }

    /* --- time --- */

    /* Second of the lane at which a group appears, and for how long. */
    function span(group) {
        const seconds = Math.min(group.seconds, half);
        if (which !== 'end') return [Math.min(group.at, half - seconds), seconds];
        return [lane - Math.max(seconds, Math.min(group.at, half)), seconds];
    }

    /* Move or resize the time of a group, in seconds of the lane. */
    function setSpan(group, begin, seconds) {
        const from = which === 'end' ? Math.max(0, lane - half) : 0;
        const to = which === 'end' ? lane : Math.min(lane, half);
        seconds = clamp(seconds, info.shortest, Math.min(info.longest, to - from));
        begin = clamp(begin, from, to - seconds);
        group.seconds = Math.round(seconds * 10) / 10;
        group.at = Math.round((which === 'end' ? lane - begin : begin) * 10) / 10;
    }

    function isShown(group) {
        const [begin, seconds] = span(group);
        return now[which] >= begin - 0.001 && now[which] < begin + seconds;
    }

    /* Show a moment at which the group is fully visible. */
    function goTo(group) {
        const [begin, seconds] = span(group);
        if (isShown(group)) return;
        now[which] = Math.min(begin + seconds / 2, lane);
        showFrame();
    }

    let frameTimer;
    function showFrame() {
        clearTimeout(frameTimer);
        frameTimer = setTimeout(() => {
            const frame = byId('frame');
            const file = fileOf();
            frame.hidden = !file;
            if (!file) return;
            const second = Math.round(((which === 'end' ? info.seconds - lane : 0) + now[which]) * 5) / 5;
            const url = info.urls.frame + '?t=' + second.toFixed(1) + '&part=' + which + file;
            if (frame.wanted === url) return;
            frame.wanted = url;
            const next = new Image();
            next.onload = () => {
                if (frame.wanted !== url) return;
                frame.src = url;
                for (const picture of document.querySelectorAll('.titles-looks i')) picture.style.backgroundImage = 'url("' + url + '")';
            };
            next.onerror = () => { if (frame.wanted === url) { frame.wanted = ''; byId('hint').textContent = words.noFrame; } };
            next.src = url;
        }, FRAME_AFTER);
    }

    /* --- the picture --- */

    /* Upper left corner in percent, always inside the frame; as Drawing.place. */
    function placeOf(group, picture) {
        return [clamp(group.x - picture.width * group.ax, 0, 100 - picture.width),
            clamp(group.y - picture.height * group.ay, 0, 100 - picture.height)];
    }

    const nodes = new Map();   // group -> node on the stage

    function show() {
        const pictures = drawn[which];
        const visible = [];
        part().groups.forEach((group, number) => {
            const picture = pictures.groups[number];
            if (picture && isUsed(which) && isShown(group) && group.lines.some(isOn)) visible.push([group, picture]);
        });
        for (const [group, node] of nodes) {
            if (!visible.some(([other]) => other === group)) {
                node.remove();
                nodes.delete(group);
            }
        }
        const boxes = [];
        let outside = false;
        for (const [group, picture] of visible) {
            const node = nodeOf(group);
            const [left, top] = placeOf(group, picture);
            const zoom = group.scale / picture.scale;
            node.style.cssText = 'left:' + left + '%;top:' + top + '%;width:' + picture.width * zoom + '%;height:'
                + picture.height * zoom + '%';
            if (node.shown !== picture) {
                node.shown = picture;
                node.image.src = picture.picture;
                node.image.style.cssText = 'left:' + -picture.bleedX / picture.width * 100 + '%;top:'
                    + -picture.bleedY / picture.height * 100 + '%;width:' + (100 + 200 * picture.bleedX / picture.width)
                    + '%;height:' + (100 + 200 * picture.bleedY / picture.height) + '%';
                node.querySelectorAll('.titles-row').forEach(row => row.remove());
                for (const [key, from, height] of picture.rows) {
                    const row = document.createElement('div');
                    row.className = 'titles-row';
                    row.dataset.key = key;
                    row.style.cssText = 'top:' + from + '%;height:' + height + '%';
                    node.insertBefore(row, node.corner);
                }
                node.setAttribute('aria-label', picture.rows.map(([key]) => info.lines[key]).join(', '));
            }
            const near = 0.2;
            const out = top < info.margin - near || top + picture.height > 100 - info.margin + near
                || (group.style !== 'full' && (left < info.margin - near || left + picture.width > 100 - info.margin + near));
            outside = outside || out;
            node.classList.toggle('is-chosen', group.lines.includes(chosen));
            node.classList.toggle('is-outside', out);
            node.querySelectorAll('.titles-row').forEach(
                row => row.classList.toggle('is-chosen', row.dataset.key === chosen && picture.rows.length > 1));
            boxes.push([left, top, left + picture.width, top + picture.height]);
        }
        const overlap = boxes.some((a, i) => boxes.slice(i + 1).some(
            b => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]));
        byId('hint').textContent = outside ? words.outside : overlap ? words.overlap
            : isUsed(which) && textOf(chosen).trim() === '' && part().lines[chosen].on ? words.empty : '';

        const blurred = part().blur && visible.length > 0;
        byId('frame').style.filter = blurred ? 'blur(' + info.blur * 100 + 'cqw)' : '';
        byId('dark').hidden = !blurred;
        const logo = byId('logo');
        logo.hidden = !pictures.logo || !visible.length;
        if (pictures.logo) {
            if (logo.shown !== pictures.logo) logo.src = pictures.logo.picture;
            logo.shown = pictures.logo;
            logo.style.cssText = 'left:' + pictures.logo.left + '%;top:' + pictures.logo.top + '%;width:' + pictures.logo.width + '%';
        }
        const absolute = which === 'end' ? lane - now.end : now[which];
        byId('time').textContent = fill(which === 'end' ? words.beforeEnd : words.second, { seconds: decimal(absolute) });
        byId('seek').value = now[which];
        document.querySelectorAll('.titles-head').forEach(head => { head.style.left = now[which] / lane * 100 + '%'; });
    }

    function nodeOf(group) {
        if (!nodes.has(group)) {
            const node = document.createElement('div');
            node.className = 'titles-group';
            node.tabIndex = 0;
            node.setAttribute('role', 'group');
            node.image = new Image();
            node.image.alt = '';
            node.corner = document.createElement('div');
            node.corner.className = 'titles-corner';
            node.append(node.image, node.corner);
            node.onpointerdown = event => grab(event, group, node);
            node.onkeydown = event => nudge(event, group);
            nodes.set(group, node);
            byId('stage').insertBefore(node, byId('area'));
        }
        return nodes.get(group);
    }

    let drawTimer;
    let drawing = 0;
    function draw(after = DRAW_AFTER) {
        clearTimeout(drawTimer);
        drawTimer = setTimeout(async () => {
            const number = ++drawing;
            const of = which;
            const scales = part().groups.map(group => group.scale);
            try {
                const answer = await (await request(info.urls.draw, { design, part: of })).json();
                if (number !== drawing) return;
                answer.groups.forEach((picture, index) => { if (picture) picture.scale = scales[index]; });
                drawn[of] = answer;
                show();
            } catch (error) {
                if (number === drawing) problem(error.message);
            }
        }, after);
    }

    /* Follow the pointer until it is released. */
    function follow(event, move, done) {
        const target = event.currentTarget;
        const from = [event.clientX, event.clientY];
        let moved = false;
        const moving = next => {
            moved = moved || Math.abs(next.clientX - from[0]) + Math.abs(next.clientY - from[1]) > 3;
            if (moved) move(next.clientX - from[0], next.clientY - from[1]);
        };
        const stop = () => {
            removeEventListener('pointermove', moving);
            removeEventListener('pointerup', stop);
            removeEventListener('pointercancel', stop);
            byId('guideX').hidden = byId('guideY').hidden = true;
            if (moved) {
                done();
                commit();
            }
        };
        addEventListener('pointermove', moving);
        addEventListener('pointerup', stop);
        addEventListener('pointercancel', stop);
        if (target && target.focus) target.focus({ preventScroll: true });
    }

    function grab(event, group, node) {
        if (event.button) return;
        event.preventDefault();
        const row = event.target.closest('.titles-row');
        choose(row ? row.dataset.key : group.lines.includes(chosen) ? chosen : group.lines.find(isOn));
        const stage = byId('stage').getBoundingClientRect();
        const picture = node.shown;
        const [left, top] = placeOf(group, picture);
        if (event.target === node.corner) {
            const scale = group.scale;
            // Away from the anchor of the group is larger.
            follow(event, x => {
                group.scale = clamp(scale * (1 + x / stage.width * 100 / picture.width * (group.ax === 0.5 ? 2 : 1)), 0.5, 2.5);
                show();
                showSide();
            }, () => draw(0));
            return;
        }
        follow(event, (x, y) => {
            put(group, picture, left + x / stage.width * 100, top + y / stage.height * 100, !event.altKey);
            show();
        }, () => {});
    }

    /* Put the upper left corner of a group somewhere, close to edges exactly on them. */
    function put(group, picture, left, top, snapping) {
        const { width, height } = picture;
        if (snapping) {
            const others = part().groups.map((other, number) => [other, drawn[which].groups[number]])
                .filter(([other, drawing]) => other !== group && drawing && isShown(other))
                .map(([other, drawing]) => [...placeOf(other, drawing), drawing.width, drawing.height]);
            const nearest = (value, size, lines, reach) => {
                let best = null;
                for (const [line, share] of lines) {
                    const away = line - share * size - value;
                    if (Math.abs(away) < reach && (!best || Math.abs(away) < Math.abs(best[0]))) best = [away, line];
                }
                return best;
            };
            const edges = [[info.margin, 0], [100 - info.margin, 1], [50, 0.5]];
            const x = nearest(left, width, [...edges, ...others.flatMap(o => [[o[0], 0], [o[0] + o[2], 1]])], SNAP);
            const y = nearest(top, height, [...edges, ...others.flatMap(o => [[o[1], 0], [o[1] + o[3], 1]])],
                SNAP * info.width / info.height);
            if (x) left += x[0];
            if (y) top += y[0];
            byId('guideX').hidden = !x;
            byId('guideY').hidden = !y;
            if (x) byId('guideX').style.left = x[1] + '%';
            if (y) byId('guideY').style.top = y[1] + '%';
        }
        group.x = clamp(left, 0, 100 - width) + width * group.ax;
        group.y = clamp(top, 0, 100 - height) + height * group.ay;
    }

    function nudge(event, group) {
        const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
        if (!step) return;
        event.preventDefault();
        if (!group.lines.includes(chosen)) choose(group.lines.find(isOn));
        const picture = nodes.get(group).shown;
        const [left, top] = placeOf(group, picture);
        const far = event.shiftKey ? 2 : 0.25;
        put(group, picture, left + step[0] * far, top + step[1] * far, false);
        show();
        commit();
    }

    /* --- time line --- */

    function showTracks() {
        const box = byId('tracks');
        box.replaceChildren();
        const film = document.createElement('div');
        film.className = 'titles-track';
        film.innerHTML = '<span></span><div class="titles-lane is-film"></div>';
        if (fileOf()) film.lastChild.style.backgroundImage = 'url("' + info.urls.strip + '?part=' + which + fileOf() + '")';
        box.append(film);
        for (const key of LINES) {
            const group = groupOf(key);
            const [begin, seconds] = span(group);
            const track = document.createElement('div');
            track.className = 'titles-track';
            const label = document.createElement('label');
            label.className = 'editor-label';
            const tick = document.createElement('input');
            tick.type = 'checkbox';
            tick.checked = part().lines[key].on;
            tick.onchange = () => {
                part().lines[key].on = tick.checked;
                chosen = key;
                changed();
                if (tick.checked) goTo(group);
            };
            label.append(tick, ' ' + info.lines[key]);
            const space = document.createElement('div');
            space.className = 'titles-lane';
            const bar = document.createElement('div');
            bar.className = 'titles-bar' + (isOn(key) && isUsed(which) ? '' : ' is-off');
            bar.style.cssText = 'left:' + begin / lane * 100 + '%;width:' + seconds / lane * 100 + '%';
            bar.textContent = fill(words.second, { seconds: decimal(seconds) });
            bar.dataset.key = key;
            bar.onpointerdown = event => {
                event.preventDefault();
                const width = space.clientWidth;
                const resizing = event.offsetX > bar.offsetWidth - 10;
                choose(key);
                goTo(group);
                show();
                follow(event, x => {
                    const by = x / width * lane;
                    setSpan(group, resizing ? begin : begin + by, resizing ? seconds + by : seconds);
                    const [at, long] = span(group);
                    for (const other of box.querySelectorAll('.titles-bar')) {
                        if (!group.lines.includes(other.dataset.key)) continue;
                        other.style.left = at / lane * 100 + '%';
                        other.style.width = long / lane * 100 + '%';
                        other.textContent = fill(words.second, { seconds: decimal(long) });
                    }
                    show();
                }, () => { goTo(group); showTracks(); });
            };
            const head = document.createElement('div');
            head.className = 'titles-head';
            space.append(bar, head);
            track.append(label, space);
            box.append(track);
        }
        show();
    }

    /* --- the side --- */

    function choose(key) {
        if (!key) return;
        chosen = key;
        showSide();
        show();
    }

    function showSide() {
        const group = groupOf(chosen);
        const line = part().lines[chosen];
        byId('lineName').textContent = info.lines[chosen];
        if (byId('text').value !== textOf(chosen)) byId('text').value = textOf(chosen);
        byId('textBack').hidden = !(chosen in design.texts);
        for (const input of document.querySelectorAll('[data-line]')) input.value = line[input.dataset.line];
        for (const input of document.querySelectorAll('[data-group]')) input.value = group[input.dataset.group];
        byId('split').textContent = group.lines.length > 1 ? words.detach : words.attach;
        byId('split').disabled = part().groups.length === 1 && group.lines.length === 1;
        const plate = ['plate', 'line', 'full'].includes(group.style);
        byId('plateRow').hidden = byId('opacityLabel').hidden = !plate;
        byId('accentLabel').hidden = group.style !== 'line';
        byId('widthLabel').hidden = group.style === 'full';
        byId('blurBox').checked = part().blur;
        byId('logoCorner').value = part().logo;
        byId('logoLabel').hidden = !info.logo;
    }

    /* Something about the look has changed. */
    function changed(typing) {
        showSide();
        showTracks();
        draw();
        if (!typing) commit();
    }

    /* A line of its own in the opposite corner, or back to the first other group. */
    function split() {
        const groups = part().groups;
        const group = groupOf(chosen);
        if (group.lines.length > 1) {
            group.lines = group.lines.filter(key => key !== chosen);
            const right = group.ax !== 1;
            groups.push(Object.assign(copy(group), {
                lines: [chosen], ax: right ? 1 : 0, x: right ? 100 - info.margin : info.margin,
                ay: group.ay === 0 ? 1 : 0, y: group.ay === 0 ? 100 - info.margin : info.margin,
                width: 60, style: group.style === 'full' ? 'plate' : group.style }));
        } else {
            const other = groups.find(item => item !== group);
            other.lines = LINES.filter(key => other.lines.includes(key) || key === chosen);
            groups.splice(groups.indexOf(group), 1);
        }
        drawn[which] = { groups: [], logo: drawn[which].logo };
        changed();
    }

    function applyLook(look) {
        const before = part();
        const next = copy(look.part);
        for (const key of LINES) next.lines[key].on = before.lines[key].on;
        next.logo = before.logo;
        const { at, seconds } = before.groups[0];
        for (const group of next.groups) Object.assign(group, { at, seconds });
        design[which] = next;
        drawn[which] = { groups: [], logo: drawn[which].logo };
        changed();
        goTo(next.groups[0]);
    }

    /* The clip of this side of the video, and what shows the texts. */
    function showClip() {
        const side = SIDE[which];
        const name = CLIP_OF[side];
        const clip = design.clips[name];
        const choice = byId('clip');
        byId('clipLabel').hidden = !isClip();
        byId('manageClips').hidden = !isClip();
        choice.replaceChildren(new Option(words.noClip, ''), ...clips.map(item => new Option(item.name, item.id)));
        if (clip !== null && !clips.some(item => item.id === clip)) choice.add(new Option(words.clipGone, clip));
        choice.value = clip === null ? '' : clip;
        byId('whereLabel').hidden = clip === null;
        byId('where').value = design.where[side];
        byId('where').options[1].textContent = side === 'start' ? words.inIntro : words.inOutro;
        byId('unused').hidden = isUsed(which);
        byId('unused').textContent = isClip() && clip === null ? words.chooseClip : words.unused;
        for (const button of document.querySelectorAll('[data-part]')) {
            button.classList.toggle('is-used', isUsed(button.dataset.part));
        }
    }

    function showPart(name) {
        which = name;
        measure();
        showClip();
        closeOffer();
        showHard();
        for (const button of document.querySelectorAll('[data-part]')) {
            button.setAttribute('aria-pressed', String(button.dataset.part === name));
        }
        byId('copyPart').textContent = words.copy[OPPOSITE[name]];
        showSide();
        showTracks();
        goTo(groupOf(chosen));
        showFrame();
        draw(0);
    }

    /* The other part, with the times counted from its own edge of the video. */
    function copyPart() {
        const next = copy(design[OPPOSITE[which]]);
        if (!isClip()) next.groups.forEach(group => {
            // Start: seconds until it appears. End: seconds from appearing to the end.
            group.at = which === 'end' ? group.at + group.seconds : Math.max(0, group.at - group.seconds);
        });
        design[which] = next;
        drawn[which] = { groups: [] };
        changed();
        goTo(groupOf(chosen));
        showFrame();
    }

    /* --- saving and undo --- */

    let saveTimer;
    let saving = false;
    let unsaved = false;
    let refused = false;

    function commit() {
        const state = JSON.stringify(design);
        if (state === last) return;
        history.push(last);
        if (history.length > UNDO_STEPS) history.shift();
        last = state;
        byId('undo').disabled = false;
        plan(SAVE_AFTER);
        advise();
    }

    function plan(after) {
        unsaved = true;
        clearTimeout(saveTimer);
        saveTimer = setTimeout(save, after);
    }

    async function save() {
        if (saving || refused) return;
        saving = true;
        unsaved = false;
        const label = byId('saved');
        label.classList.remove('is-error');
        label.textContent = words.saving;
        try {
            const answer = await (await request(info.urls.save, { design, revision })).json();
            revision = answer.revision;
            label.textContent = fill(words.saved, {
                time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) });
        } catch (error) {
            unsaved = true;
            label.classList.add('is-error');
            label.textContent = words.notSaved;
            if (error.code === 'changed') {
                refused = true;
                label.textContent = '';
                problem(error.message + ' ');
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'editor-button';
                button.textContent = words.reload;
                button.onclick = () => { unsaved = false; location.reload(); };
                byId('problem').append(button);
            }
        }
        saving = false;
        if (unsaved && !refused) plan(label.classList.contains('is-error') ? RETRY_AFTER : SAVE_AFTER);
    }

    function undo() {
        commit();
        if (!history.length) return;
        last = history.pop();
        design = JSON.parse(last);
        byId('undo').disabled = !history.length;
        plan(SAVE_AFTER);
        showAll();
        advise();
    }

    /* The whole design is another one. */
    function showAll() {
        for (const name of PARTS) drawn[name] = { groups: [] };
        showPart(which);
    }

    /* --- advice: nothing here moves or changes a text by itself --- */

    let offered = null;   // places for the group of a line, and which one is shown
    let asking = 0;

    function closeOffer() {
        asking++;
        offered = null;
        byId('findPlace').disabled = false;
        byId('offer').hidden = byId('ghost').hidden = true;
    }

    function showOffer(text) {
        const place = offered && offered.places[offered.shown];
        byId('offer').hidden = false;
        byId('ghost').hidden = !place;
        byId('offerTake').hidden = !place;
        byId('offerNext').hidden = !place || offered.places.length < 2;
        byId('offerText').textContent = text || fill(words.offer, {
            number: offered.shown + 1, count: offered.places.length }) + (offered.busy ? ' ' + words.offerBusy : '');
        if (place) {
            byId('ghost').style.cssText = 'left:' + place.left + '%;top:' + place.top + '%;width:' + offered.width
                + '%;height:' + offered.height + '%';
        }
    }

    async function findPlace() {
        closeOffer();
        const number = asking;
        const line = chosen;
        goTo(groupOf(line));
        show();
        byId('findPlace').disabled = true;
        showOffer(words.looking);
        try {
            const answer = await (await request(info.urls.place, { design, part: which, line })).json();
            if (number !== asking) return;
            offered = answer.already ? null : Object.assign(answer, { line, shown: 0 });
            showOffer(offered ? '' : words.already);
        } catch (error) {
            if (number === asking) showOffer(error.message);
        }
        if (number === asking) byId('findPlace').disabled = false;
    }

    function takeOffer() {
        const { places, shown, line, width, height } = offered;
        put(groupOf(line), { width, height }, places[shown].left, places[shown].top, false);
        show();
        commit();
        closeOffer();
    }

    let hard = {};        // part -> groups that are hard to read
    let readTimer;
    let reading = 0;

    function advise() {
        closeOffer();
        clearTimeout(readTimer);
        const number = ++reading;
        readTimer = setTimeout(async () => {
            try {
                const answer = await (await request(info.urls.readable, { design })).json();
                if (number !== reading) return;
                hard = answer.parts;
                showHard();
            } catch (error) { /* only advice; the next change asks again */ }
        }, READ_AFTER);
    }

    function showHard() {
        const found = (isUsed(which) && hard[which]) || [];
        const first = found.find(item => item.remedy);
        byId('hard').hidden = !found.length;
        byId('hardText').textContent = fill(words.hard, {
            lines: found.flatMap(item => item.lines).map(key => info.lines[key]).join(', ') }) + (first ? '' : ' ' + words.hardOther);
        byId('hardFix').hidden = !first;
        if (first) byId('hardFix').textContent = 'style' in first.remedy ? words.addPlate : words.strongerPlate;
        for (const button of document.querySelectorAll('[data-part]')) {
            const marked = isUsed(button.dataset.part) && (hard[button.dataset.part] || []).length > 0;
            button.classList.toggle('is-hard', marked);
            button.title = marked ? words.hardPart : '';
        }
    }

    byId('findPlace').onclick = findPlace;
    byId('offerTake').onclick = takeOffer;
    byId('offerNext').onclick = () => { offered.shown = (offered.shown + 1) % offered.places.length; showOffer(); };
    byId('offerClose').onclick = closeOffer;
    byId('hardFix').onclick = () => {
        for (const item of hard[which].filter(entry => entry.remedy)) Object.assign(groupOf(item.lines[0]), item.remedy);
        hard[which] = [];
        showHard();
        changed();
    };

    /* --- sample and video --- */

    async function sample() {
        const box = byId('sampleVideos');
        const button = byId('sample');
        button.disabled = true;
        problem('');
        box.replaceChildren();
        byId('sampleName').textContent = words.making;
        byId('sampleDialog').showModal();
        const errors = [];
        for (const name of PARTS.filter(item => isUsed(item) && design[item].lines && LINES.some(
            key => design[item].lines[key].on && textOf(key).trim() !== ''))) {
            if (!byId('sampleDialog').open) break;
            try {
                const video = await (await request(info.urls.sample, { design, part: name })).blob();
                const figure = document.createElement('div');
                const title = document.createElement('div');
                title.textContent = words[name];
                const player = document.createElement('video');
                player.controls = true;
                player.muted = true;
                player.currentTime = 2.5;   // the titles are visible there
                player.src = URL.createObjectURL(video);
                figure.append(title, player);
                box.append(figure);
            } catch (error) {
                errors.push(words[name] + ': ' + error.message);
            }
        }
        byId('sampleName').textContent = errors.join(' ');
        button.disabled = false;
    }

    function closeSample() {
        for (const video of byId('sampleVideos').querySelectorAll('video')) {
            video.pause();
            URL.revokeObjectURL(video.src);
        }
        byId('sampleVideos').replaceChildren();
    }

    let mine = false;   // started on this page
    function showJob(state) {
        const box = byId('job');
        byId('render').disabled = state.running || !info.seconds;
        box.classList.remove('is-error');
        if (state.running) {
            box.textContent = words.running;
            box.hidden = false;
            setTimeout(poll, POLL);
            return;
        }
        box.hidden = !state.last || (state.last.status === 'FAILED' && !mine);
        if (!state.last) return;
        const failed = state.last.status === 'FAILED';
        box.classList.toggle('is-error', failed);
        box.textContent = (failed ? words.failed : words.done) + ' ';
        if (state.last.url) {
            const link = document.createElement('a');
            link.href = state.last.url;
            link.target = '_blank';
            link.textContent = state.last.name;
            box.append(link);
        } else {
            box.append(failed ? state.last.error : state.last.name);
        }
    }

    async function poll() {
        try {
            showJob(await (await request(info.urls.state)).json());
        } catch (error) {
            setTimeout(poll, 3 * POLL);
        }
    }

    async function render() {
        byId('render').disabled = true;
        problem('');
        try {
            const state = await (await request(info.urls.render, { design })).json();
            mine = true;
            showJob(state);
        } catch (error) {
            problem(error.message);
            byId('render').disabled = false;
        }
    }

    /* --- clips --- */

    function chooseClip(name, clip) {
        const side = SIDE[name];
        if (design.clips[name] === null && clip !== null) {
            // A new clip shows the texts instead of the video, in the same place.
            design.where[side] = 'clip';
            if (JSON.stringify(design[name]) === JSON.stringify(info.empty[name])) {
                design[name] = copy(design[side]);
                design[name].groups.forEach(group => { group.at = 0.5; });
            }
        }
        design.clips[name] = clip;
        drawn[name] = { groups: [] };
        commit();
        showPart(which);
    }

    byId('clip').onchange = event => chooseClip(which, event.target.value === '' ? null : Number(event.target.value));
    byId('where').onchange = event => {
        design.where[SIDE[which]] = event.target.value;
        commit();
        showPart(which);
    };

    /* A row with a name that can be changed. */
    function nameField(item, save) {
        const input = document.createElement('input');
        input.defaultValue = item.name;
        input.maxLength = 100;
        input.setAttribute('aria-label', words.name);
        input.onchange = () => save(input.value);
        return input;
    }

    function smallButton(text, action) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'editor-button';
        button.textContent = text;
        button.onclick = action;
        return button;
    }

    /* A change in a window; what went wrong is written there. */
    async function manage(hint, action, show) {
        byId(hint).textContent = '';
        try {
            await action();
        } catch (error) {
            byId(hint).textContent = error.message;
        }
        show();
    }

    function showClips() {
        byId('clipList').replaceChildren(...clips.map(clip => {
            const row = document.createElement('div');
            row.className = 'titles-clip';
            const video = document.createElement('video');
            video.src = clip.url;
            video.controls = true;
            video.preload = 'metadata';
            const url = info.clipsUrl + clip.id + '/';
            const change = action => manage('clipHint', action, () => { showClips(); showPart(which); });
            row.append(video, nameField(clip, name => change(async () => {
                clips = (await (await request(url, { name })).json()).clips;
            })), clip.seconds ? fill(words.second, { seconds: decimal(clip.seconds) }) : words.fileGone,
            smallButton(words.use, () => { byId('clipDialog').close(); chooseClip(which, clip.id); }),
            smallButton(words.remove, () => {
                if (!confirm(fill(words.removeSure, { name: clip.name }))) return;
                change(async () => {
                    let answer;
                    try {
                        answer = await request(url, undefined, 'DELETE');
                    } catch (error) {
                        if (error.code !== 'used' || !confirm(error.message)) throw error;
                        answer = await request(url + '?sure=1', undefined, 'DELETE');
                    }
                    clips = (await answer.json()).clips;
                });
            }));
            return row;
        }));
    }

    byId('manageClips').onclick = () => { showClips(); byId('clipDialog').showModal(); };
    byId('clipClose').onclick = () => byId('clipDialog').close();
    byId('clipDialog').onclose = () => byId('clipList').replaceChildren();
    // Unfold writes the file name into its own text field, which is not here.
    byId('clipFile').hasChangeListener = true;
    byId('clipFile').onchange = async event => {
        const file = event.target.files[0];
        if (!file) return;
        event.target.disabled = true;
        const body = new FormData();
        body.append('file', file);
        await manage('clipHint', async () => {
            byId('clipHint').textContent = words.uploading;
            const answer = await (await request(info.clipsUrl, body)).json();
            byId('clipHint').textContent = '';
            clips = answer.clips;
        }, () => { showClips(); showPart(which); });
        event.target.value = '';
        event.target.disabled = false;
    };

    /* --- shared sets --- */

    /* Everything but the texts comes from the set. */
    function applySet(item) {
        design = Object.assign(copy(item.design), { texts: design.texts });
        commit();
        which = PARTS.find(isUsed);
        showAll();
    }

    function card(name, picture, action) {
        const button = document.createElement('button');
        button.type = 'button';
        button.innerHTML = '<i><img alt=""></i><span></span>';
        button.querySelector('img').src = picture;
        button.querySelector('span').textContent = name;
        button.onclick = action;
        return button;
    }

    function showSets() {
        byId('sets').replaceChildren(...sets.map(
            item => card((item.default ? '★ ' : '') + item.name, item.picture, () => applySet(item))));
        byId('setsHint').hidden = sets.length > 0;
        byId('manageSets').hidden = !sets.length;
        byId('setList').replaceChildren(...sets.map(item => {
            const row = document.createElement('div');
            row.className = 'titles-clip';
            const change = body => manage('setHint', async () => {
                sets = (await (await request(info.setsUrl + item.id + '/', body)).json()).sets;
            }, showSets);
            const label = document.createElement('label');
            label.className = 'editor-label';
            const tick = document.createElement('input');
            tick.type = 'checkbox';
            tick.checked = item.default;
            tick.onchange = () => change({ default: tick.checked });
            label.append(tick, ' ' + words.standard);
            const picture = new Image();
            picture.src = item.picture;
            picture.alt = '';
            row.append(picture, nameField(item, name => change({ name })), label,
                smallButton(words.overwrite, () => {
                    if (confirm(fill(words.overwriteSure, { name: item.name }))) change({ design });
                }),
                smallButton(words.remove, () => {
                    if (!confirm(fill(words.removeSure, { name: item.name }))) return;
                    manage('setHint', async () => {
                        sets = (await (await request(info.setsUrl + item.id + '/', undefined, 'DELETE')).json()).sets;
                    }, showSets);
                }));
            return row;
        }));
    }

    byId('manageSets').onclick = () => { byId('setHint').textContent = ''; byId('setDialog').showModal(); };
    byId('setClose').onclick = () => byId('setDialog').close();
    byId('saveSet').onclick = async () => {
        const name = prompt(words.setName, '');
        if (!name || !name.trim()) return;
        problem('');
        try {
            sets = (await (await request(info.setsUrl, { name, design })).json()).sets;
            showSets();
        } catch (error) {
            problem(error.message);
        }
    };

    /* --- several videos --- */

    let videos = info.many;
    const numbers = () => videos.map(video => video.number);

    function showMany() {
        byId('many').hidden = !videos.length;
        byId('manyName').textContent = fill(words.many, { count: videos.length });
        byId('manyList').replaceChildren(...videos.map(video => {
            const button = document.createElement('button');
            button.type = 'button';
            const name = document.createElement('span');
            name.textContent = video.number + ' ' + video.title;
            button.title = name.textContent;
            button.append(name);
            if (words.states[video.state]) {
                const state = document.createElement('em');
                state.className = 'is-' + video.state;
                state.textContent = words.states[video.state];
                button.append(state);
            }
            button.setAttribute('aria-current', String(video.number === info.number));
            button.onclick = () => open(video);
            return button;
        }));
        if (videos.some(video => video.state === 'running')) {
            clearTimeout(showMany.timer);
            showMany.timer = setTimeout(async () => {
                try {
                    videos = (await (await request(info.manyUrl + '?numbers=' + numbers().join(','))).json()).videos;
                } catch (error) { /* asked again below */ }
                showMany();
            }, 2 * POLL);
        }
    }

    /* Everything typed so far is saved before the page is left or used for others. */
    async function saved() {
        commit();
        clearTimeout(saveTimer);
        while (saving) await new Promise(resolve => { setTimeout(resolve, 100); });
        if (unsaved) await save();
        if (unsaved || refused) throw new Error(byId('problem').textContent || words.notSaved);
    }

    async function open(video) {
        if (video.number === info.number) return;
        try {
            await saved();
            location.href = info.editorUrl.replace('/0/', '/' + video.number + '/') + '?numbers=' + numbers().join(',');
        } catch (error) {
            problem(error.message);
        }
    }

    async function forAll(action, hint) {
        const buttons = [byId('manyAdopt'), byId('manyRender')];
        buttons.forEach(button => { button.disabled = true; });
        problem('');
        try {
            await saved();
            const body = { action, numbers: numbers() };
            if (action === 'adopt') Object.assign(body, { design, except: info.number });
            const answer = await (await request(info.manyUrl, body)).json();
            videos = answer.videos;
            showMany();
            byId('manyHint').textContent = [hint(answer),
                ...answer.refused.map(item => item.number + ': ' + item.error)].join('\n');
            if (action === 'render') {
                mine = true;
                poll();
            }
        } catch (error) {
            problem(error.message);
        }
        buttons.forEach(button => { button.disabled = false; });
    }

    byId('manyAdopt').onclick = () => forAll('adopt', () => words.adopted);
    byId('manyRender').onclick = () => {
        if (confirm(fill(words.confirmAll, { count: videos.length }))) {
            forAll('render', answer => fill(words.started, { count: videos.length - answer.refused.length }));
        }
    };
    showMany();

    /* --- start --- */

    function options(select, list) {
        for (const [value, name] of list) select.add(new Option(name, value));
    }
    options(document.querySelector('[data-group=style]'), info.styles);
    options(document.querySelector('[data-group=font]'), info.fonts);
    options(document.querySelector('[data-group=effect]'), info.effects);

    for (const input of document.querySelectorAll('[data-line], [data-group]')) {
        const typing = input.type === 'range' || input.type === 'color';
        const read = () => {
            const target = 'line' in input.dataset ? part().lines[chosen] : groupOf(chosen);
            target[input.dataset.line || input.dataset.group] = input.type === 'range' ? Number(input.value) : input.value;
            goTo(groupOf(chosen));
            changed(typing);
        };
        input.addEventListener('input', read);
        input.addEventListener('change', commit);
    }
    byId('text').oninput = event => {
        design.texts[chosen] = event.target.value;
        goTo(groupOf(chosen));
        changed(true);
    };
    byId('text').onchange = commit;
    byId('textBack').onclick = () => { delete design.texts[chosen]; changed(); };
    byId('split').onclick = split;
    byId('blurBox').onchange = event => { part().blur = event.target.checked; changed(); };
    byId('logoCorner').onchange = event => { part().logo = event.target.value; changed(); };
    ['↖', '↑', '↗', '←', '•', '→', '↙', '↓', '↘'].forEach((sign, number) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = sign;
        button.setAttribute('aria-label', fill(words.position, { number: number + 1 }));
        button.onclick = () => {
            const group = groupOf(chosen);
            const places = [info.margin, 50, 100 - info.margin];
            const across = number % 3;
            const down = Math.floor(number / 3);
            Object.assign(group, { ax: across / 2, ay: down / 2, x: places[across], y: places[down] });
            goTo(group);
            changed();
        };
        byId('nine').append(button);
    });
    for (const look of info.looks) {
        byId('looks').append(card(look.name, look.picture, () => applyLook(look)));
    }
    for (const button of document.querySelectorAll('[data-part]')) button.onclick = () => showPart(button.dataset.part);
    byId('copyPart').onclick = copyPart;
    byId('undo').onclick = undo;
    byId('safeBox').onchange = event => { byId('area').hidden = !event.target.checked; };
    byId('seek').oninput = event => { now[which] = Number(event.target.value); show(); showFrame(); };
    byId('sample').onclick = sample;
    byId('sampleClose').onclick = () => byId('sampleDialog').close();
    byId('sampleDialog').onclose = closeSample;
    byId('render').onclick = render;
    addEventListener('keydown', event => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z' && !event.shiftKey
            && !event.target.closest('textarea')) {
            event.preventDefault();
            undo();
        }
    });
    addEventListener('beforeunload', event => {
        commit();
        if (unsaved || saving) {
            event.preventDefault();
            event.returnValue = words.leave;
        }
    });

    byId('stage').style.aspectRatio = info.width + ' / ' + info.height;
    byId('area').style.inset = info.margin + '%';
    byId('dark').style.opacity = info.darker;
    for (const name of PARTS) drawn[name] = { groups: [] };
    byId('sample').disabled = !info.seconds;
    showSets();
    showPart(PARTS.find(isUsed) || 'start');
    showJob(info.state);
    if (info.seconds) advise();
}());
