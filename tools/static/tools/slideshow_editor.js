/* The slideshow editor.
 *
 * The server answers every change with the complete state of the slideshow
 * (see tools/editor_api.py) and the page shows that answer. Requests are sent
 * one after the other, so the last answer is always the current state.
 */
(function () {
    'use strict';

    const SAVE_AFTER = 1000;      // ms without typing until a change is saved
    const RETRY_AFTER = 5000;
    const HEARTBEAT = 30000;      // the server gives the slideshow free after 120 s
    const POLL_BUSY = 3000;
    const POLL_WATCHING = 15000;

    // Same value as in tools/services/slideshow_design.py.
    const ZOOM = 0.1;

    const byId = id => document.getElementById(id);

    function fill(text, values) {
        return text.replace(/\{(\w+)\}/g, (all, key) => (key in values ? values[key] : all));
    }

    function clock(seconds) {
        const whole = Math.round(seconds);
        const two = value => String(value).padStart(2, '0');
        const minutes = Math.floor(whole / 60);
        return minutes < 60
            ? minutes + ':' + two(whole % 60)
            : Math.floor(minutes / 60) + ':' + two(minutes % 60) + ':' + two(whole % 60);
    }

    /* crypto.randomUUID is missing on pages without https. */
    function newToken() {
        return Array.from(crypto.getRandomValues(new Uint8Array(16)),
            byte => byte.toString(16).padStart(2, '0')).join('');
    }

    /* Plays the timeline of the server with the original pictures and music.
     * Texts and the logo are the pictures the video gets, drawn by the server.
     * Every kind of transition is shown as a simple fade. */
    class Player {
        constructor(onStep) {
            this.stage = byId('playerStage');
            this.audio = new Audio();
            this.audio.loop = true;
            this.audio.preload = 'auto';
            this.onStep = onStep;
            this.now = 0;
            this.playing = false;
            this.nodes = new Map();
            byId('playerToggle').onclick = () => (this.playing ? this.pause() : this.play());
            byId('playerSeek').oninput = event => this.seek(Number(event.target.value));
        }

        load(state) {
            this.state = state;
            const music = state.music;
            if (this.source !== (music ? music.url : '')) {
                this.source = music ? music.url : '';
                this.audio.pause();
                if (music) {
                    this.audio.src = music.url;
                } else {
                    this.audio.removeAttribute('src');
                    this.audio.load();
                }
            }
            this.stage.style.aspectRatio = state.settings.width + ' / ' + state.settings.height;
            const ids = new Set(state.slides.map(slide => slide.id));
            for (const [id, node] of this.nodes) {
                if (!ids.has(id)) {
                    node.remove();
                    this.nodes.delete(id);
                }
            }
            const logo = byId('playerLogo');
            logo.hidden = !state.logo;
            if (state.logo && logo.getAttribute('src') !== state.logo) logo.src = state.logo;
            byId('playerSeek').max = state.seconds;
            byId('playerToggle').disabled = byId('playerSeek').disabled = !state.slides.length;
            this.now = Math.min(this.now, state.seconds);
            if (!state.slides.length) this.pause();
            this.show();
        }

        /* One slide: blurred copy, picture or video, text. */
        node(slide) {
            if (!this.nodes.has(slide.id)) {
                const node = document.createElement('div');
                node.className = 'player-slide';
                node.frame = document.createElement('div');
                node.frame.className = 'player-frame';
                node.text = new Image();
                node.text.alt = '';
                node.append(node.frame, node.text);
                this.nodes.set(slide.id, node);
                this.stage.append(node);
            }
            const node = this.nodes.get(slide.id);
            if (node.shown !== slide) this.design(node, slide);
            return node;
        }

        design(node, slide) {
            node.shown = slide;
            const { look } = slide;
            if (node.url !== slide.url) {
                node.url = slide.url;
                node.media = null;
                if (slide.url) {
                    node.media = document.createElement(slide.type === 'video' ? 'video' : 'img');
                    if (slide.type === 'video') {
                        node.media.muted = node.media.playsInline = true;
                        node.media.preload = 'auto';
                        node.media.onloadeddata = node.media.onseeked = () => this.blur(node);
                    } else {
                        node.media.alt = '';
                        node.media.onload = () => this.blur(node);
                    }
                    node.media.src = slide.url;
                }
            }
            node.canvas = look.background === 'blur' ? node.canvas || document.createElement('canvas') : null;
            const parts = [node.canvas, node.media].filter(Boolean);
            // Putting a video in its place again would stop it.
            if (parts.length !== node.frame.children.length || parts.some((part, n) => node.frame.children[n] !== part)) {
                node.frame.replaceChildren(...parts);
            }
            node.style.background = look.color;
            node.classList.toggle('is-cut', look.background === 'crop');
            node.classList.toggle('is-dim', look.dim);
            node.text.hidden = !slide.text;
            if (slide.text && node.text.getAttribute('src') !== slide.text) node.text.src = slide.text;
            this.blur(node);
        }

        /* A tiny copy that covers the frame; the style sheet blurs it. */
        blur(node) {
            const { canvas, media } = node;
            if (!canvas || !media) return;
            const width = media.videoWidth || media.naturalWidth;
            const height = media.videoHeight || media.naturalHeight;
            if (!width || !height) return;
            const { settings } = this.state;
            const across = 160;
            const down = Math.max(1, Math.round(across * settings.height / settings.width));
            if (canvas.width !== across || canvas.height !== down) Object.assign(canvas, { width: across, height: down });
            const scale = Math.max(across / width, down / height);
            canvas.getContext('2d').drawImage(media,
                (across - width * scale) / 2, (down - height * scale) / 2, width * scale, height * scale);
        }

        zoom(slide, passed) {
            if (!slide.look.zoom) return '';
            const part = Math.min(1, passed / (slide.duration || this.state.settings.slide_duration));
            return 'scale(' + (1 + ZOOM * (slide.look.zoom === 'in' ? part : 1 - part)) + ')';
        }

        /* Number of the appearance shown at the current time. */
        current() {
            const items = this.state.timeline;
            let number = 0;
            while (number + 1 < items.length && items[number + 1][1] <= this.now + 0.0005) number += 1;
            return number;
        }

        show() {
            const items = this.state.timeline;
            const number = items.length ? this.current() : -1;
            const visible = new Map();
            if (number >= 0) {
                const [, start, , transition] = items[number];
                const part = transition ? Math.min(1, (this.now - start) / transition) : 1;
                if (part < 1 && number > 0) visible.set(items[number - 1][0], { opacity: 1, item: items[number - 1] });
                // One slide after itself: nothing to fade.
                if (!visible.has(items[number][0])) {
                    visible.set(items[number][0], { opacity: part, item: items[number] });
                }
                if (number + 1 < items.length) this.node(this.state.slides[items[number + 1][0]]);
            }
            this.state.slides.forEach((slide, index) => {
                const shown = visible.get(index);
                if (!shown && !this.nodes.has(slide.id)) return;
                const node = this.node(slide);
                node.style.opacity = shown ? shown.opacity : 0;
                node.style.zIndex = shown && index === items[number][0] ? 2 : 1;
                if (shown) node.frame.style.transform = this.zoom(slide, Math.max(0, this.now - shown.item[1]));
                if (slide.type !== 'video') return;
                const video = node.media;
                if (!shown) {
                    video.pause();
                    return;
                }
                const at = Math.max(0, this.now - shown.item[1]);
                const end = Number.isFinite(video.duration) ? Math.max(0, video.duration - 0.05) : at;
                if (Math.abs(video.currentTime - Math.min(at, end)) > 0.4) video.currentTime = Math.min(at, end);
                if (this.playing && at < end) {
                    video.play().catch(() => {});
                    this.blur(node);
                } else {
                    video.pause();
                }
            });
            byId('playerSeek').value = this.now;
            byId('playerTime').textContent = clock(this.now) + ' / ' + clock(this.state.seconds);
            this.onStep(number < 0 ? null : this.state.slides[items[number][0]].id);
        }

        musicAt() {
            const length = this.audio.duration;
            return Number.isFinite(length) && length > 0 ? this.now % length : this.now;
        }

        volume() {
            const { music, settings, seconds } = this.state;
            const fades = music && settings.audio_trim_mode === 'fade' && Math.abs((music.duration || 0) - seconds) >= 0.05;
            return fades ? Math.max(0, Math.min(1, (seconds - this.now) / Math.min(2, seconds))) : 1;
        }

        play() {
            if (!this.state.slides.length) return;
            if (this.now >= this.state.seconds - 0.05) this.now = 0;
            this.playing = true;
            byId('playerToggle').textContent = '❚❚';
            if (this.source) {
                this.audio.currentTime = this.musicAt();
                this.audio.play().catch(() => {});
            }
            this.before = performance.now();
            requestAnimationFrame(() => this.step());
        }

        step() {
            if (!this.playing) return;
            const moment = performance.now();
            const passed = (moment - this.before) / 1000;
            this.before = moment;
            const audible = this.source && !this.audio.error && !this.audio.paused;
            // Music that is still loading holds the pictures.
            if (!audible || this.audio.readyState >= 3) this.now += passed;
            if (audible && Number.isFinite(this.audio.duration)) {
                this.audio.volume = this.volume();
                // The ear notices a jump, the eye does not: the pictures follow the music.
                const length = this.audio.duration;
                let drift = this.audio.currentTime - this.musicAt();
                if (drift > length / 2) drift -= length;
                if (drift < -length / 2) drift += length;
                if (Math.abs(drift) > 0.15) this.now = Math.max(0, this.now + drift);
            }
            if (this.now >= this.state.seconds) {
                this.now = this.state.seconds;
                this.pause();
                return;
            }
            this.show();
            requestAnimationFrame(() => this.step());
        }

        pause() {
            this.playing = false;
            byId('playerToggle').textContent = '▶';
            this.audio.pause();
            this.show();
        }

        seek(seconds) {
            this.now = Math.max(0, Math.min(seconds, this.state.seconds));
            if (this.playing && this.source) this.audio.currentTime = this.musicAt();
            this.show();
        }

        /* Go to a slide; false if the video ends before it is shown. */
        goTo(id) {
            const index = this.state.slides.findIndex(slide => slide.id === id);
            const item = this.state.timeline.find(one => one[0] === index);
            if (!item) return false;
            this.seek(item[1] + item[3]);
            return true;
        }

        playFrom(id) {
            const found = this.goTo(id);
            if (found && !this.playing) this.play();
            return found;
        }
    }

    class SlideshowEditor {
        constructor(options) {
            Object.assign(this, options);     // api, editUrl, csrf, text, state
            this.token = newToken();
            this.id = this.state.id;
            this.dirtySettings = {};
            this.dirtyDurations = new Map();
            this.dirtySlides = new Map();      // id of the slide: changed values
            this.chosen = new Set();
            this.queue = Promise.resolve();
            this.waiting = 0;
            this.tiles = new Map();
            this.player = new Player(id => this.markPlaying(id));
            this.bind();
            this.apply(this.state);
            if (this.id) this.open();
            setInterval(() => this.heartbeat(), HEARTBEAT);
            this.poll();
        }

        /* --- talking to the server --- */

        async request(path, method, body, options) {
            const headers = { 'X-CSRFToken': this.csrf, 'X-Slideshow-Editor': this.token };
            if (body && !(body instanceof FormData)) {
                headers['Content-Type'] = 'application/json';
                body = JSON.stringify(body);
            }
            const response = await fetch(this.api + path, { method, headers, body, ...options })
                .catch(() => { throw new Error(this.text.offline); });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) {
                const error = new Error(response.status === 413
                    ? this.text.tooLarge : data.error || data.detail || 'HTTP ' + response.status);
                error.refused = response.status < 500;
                error.code = data.code;
                if (data.code === 'locked') this.lost(String(data.editor || ''), error.message);
                throw error;
            }
            return data;
        }

        /* Run one after the other what talks to the server. */
        enqueue(action) {
            this.waiting += 1;
            this.showSaving();
            const run = this.queue.then(action);
            this.queue = run.catch(() => {}).then(() => {
                this.waiting -= 1;
                this.showSaving();
            });
            return run;
        }

        async create() {
            if (this.id) return;
            const name = (this.dirtySettings.name || '').trim();
            const state = await this.request('create/', 'POST', { name });
            this.id = state.id;
            this.asked = true;
            if (this.dirtySettings.name !== undefined && this.dirtySettings.name.trim() === name) {
                delete this.dirtySettings.name;
            }
            history.replaceState(null, '', this.editUrl.replace('/0/', '/' + this.id + '/'));
            this.apply(state);
        }

        /* Change the slideshow; it is created first if this is a new one. */
        change(path, method, body) {
            return this.enqueue(async () => {
                try {
                    await this.create();
                    await this.saveNow();
                } catch (error) {
                    this.failed(error);
                    throw error;
                }
                const state = await this.request(this.id + '/' + path, method, body);
                this.saved();
                this.apply(state);
                return state;
            });
        }

        /* Like change(), for buttons: shows what went wrong. */
        async attempt(path, method, body) {
            try {
                return await this.change(path, method, body);
            } catch (error) {
                this.say(error.message, true);
                await this.reload();
                return null;
            }
        }

        /* Send again if the user agrees to pictures without a confirmed license; null if not. */
        async askLicense(send) {
            try {
                return await send({});
            } catch (error) {
                if (error.code !== 'license') throw error;
                return confirm(error.message + '\n\n' + this.text.addAnyway) ? send({ accept: true }) : null;
            }
        }

        reload() {
            if (!this.id) return Promise.resolve();
            return this.enqueue(async () => {
                this.apply(await this.request(this.id + '/state/', 'GET'));
            }).catch(() => {});
        }

        /* --- saving --- */

        isDirty() {
            return Object.keys(this.dirtySettings).length > 0 || this.dirtyDurations.size > 0 || this.dirtySlides.size > 0;
        }

        later(delay) {
            clearTimeout(this.timer);
            this.timer = setTimeout(() => this.flush().catch(() => {}), delay === undefined ? SAVE_AFTER : delay);
            this.showSaving();
        }

        flush() {
            clearTimeout(this.timer);
            if (!this.isDirty()) return this.queue;
            return this.enqueue(async () => {
                try {
                    await this.create();
                    await this.saveNow();
                } catch (error) {
                    this.failed(error);
                    throw error;
                }
            });
        }

        /* Save what was typed; only called from inside the queue. */
        async saveNow() {
            const settings = { ...this.dirtySettings };
            if (Object.keys(settings).length) {
                const state = await this.request(this.id + '/settings/', 'PUT', settings);
                // What was typed meanwhile stays to be saved.
                for (const [name, value] of Object.entries(settings)) {
                    if (this.dirtySettings[name] === value) delete this.dirtySettings[name];
                }
                this.saved();
                this.apply(state);
            }
            for (const [id, values] of [...this.dirtySlides]) {
                const state = await this.request(this.id + '/slide/' + id + '/', 'PUT', values);
                const unsaved = Object.entries(this.dirtySlides.get(id) || {})
                    .filter(([name, value]) => values[name] !== value);
                if (unsaved.length) this.dirtySlides.set(id, Object.fromEntries(unsaved));
                else this.dirtySlides.delete(id);
                this.saved();
                this.apply(state);
            }
            const groups = new Map();
            for (const [id, seconds] of this.dirtyDurations) {
                groups.set(seconds, [...(groups.get(seconds) || []), id]);
            }
            for (const [seconds, ids] of groups) {
                const state = await this.request(this.id + '/duration/', 'POST', { ids, seconds });
                ids.forEach(id => {
                    if (this.dirtyDurations.get(id) === seconds) this.dirtyDurations.delete(id);
                });
                this.saved();
                this.apply(state);
            }
        }

        saved() {
            this.error = '';
            this.savedAt = new Date();
        }

        failed(error) {
            this.error = error.message;
            // The server was not reached: try again without being asked.
            if (!error.refused) this.later(RETRY_AFTER);
            this.showSaving();
        }

        showSaving() {
            const node = byId('saveState');
            node.classList.toggle('is-error', Boolean(this.error));
            if (this.error) {
                node.textContent = fill(this.text.notSaved, { error: this.error });
            } else if (this.waiting || this.isDirty()) {
                node.textContent = this.state.editing || !this.id ? this.text.saving : '';
            } else if (this.savedAt) {
                node.textContent = fill(this.text.saved, {
                    time: this.savedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) });
            } else {
                node.textContent = '';
            }
        }

        /* --- who edits --- */

        async open() {
            try {
                let state = await this.enqueue(() => this.request(this.id + '/lock/', 'POST', {}));
                if (!state.editing) {
                    // After a reload the page that was left may still hold it.
                    await new Promise(resolve => setTimeout(resolve, 1500));
                    state = await this.enqueue(() => this.request(this.id + '/lock/', 'POST', {}));
                }
                this.asked = true;
                this.apply(state);
            } catch (error) {
                this.asked = true;
                this.say(error.message, true);
                this.apply(this.state);
            }
        }

        async take() {
            try {
                this.apply(await this.enqueue(() => this.request(this.id + '/lock/', 'POST', { action: 'take' })));
                this.say('');
            } catch (error) {
                this.say(error.message, true);
            }
        }

        /* Another page has the slideshow now. */
        lost(editor, message) {
            if (!this.state.editing) return;
            clearTimeout(this.timer);
            const unsaved = this.isDirty();
            this.dirtySettings = {};
            this.dirtyDurations.clear();
            this.dirtySlides.clear();
            this.error = '';
            this.say(message + (unsaved ? ' ' + this.text.lostChanges : ''), true);
            this.apply({ ...this.state, editing: false, editor });
            this.reload();
        }

        async heartbeat() {
            if (!this.id || !this.state.editing) return;
            try {
                const data = await this.request(this.id + '/lock/', 'POST', { action: 'keep' });
                if (!data.editing) {
                    this.lost(data.editor, data.editor
                        ? fill(this.text.takenBy, { name: data.editor }) : this.text.takenElsewhere);
                }
            } catch (error) {
                // Offline for a moment; the next beat tries again.
            }
        }

        async poll() {
            const busy = this.state.render === 'processing' || this.state.preview.status === 'processing';
            await new Promise(resolve => setTimeout(resolve, busy ? POLL_BUSY : 1000));
            const now = Date.now();
            const due = busy || (this.id && !this.state.editing && now - (this.polled || 0) > POLL_WATCHING);
            if (due && !document.hidden && !this.waiting) {
                this.polled = now;
                await this.reload();
            }
            this.poll();
        }

        /* --- showing the state --- */

        say(message, isError) {
            const note = byId('editorNote');
            note.textContent = message;
            note.hidden = !message;
            note.classList.toggle('is-error', Boolean(isError));
        }

        apply(state) {
            this.state = state;
            const busy = state.render === 'processing';
            const locked = Boolean(this.id) && (!state.editing || busy);
            document.querySelectorAll('.editor-fields').forEach(node => { node.disabled = locked; });
            byId('lockNote').hidden = !this.asked || state.editing;
            byId('lockText').textContent = state.editor
                ? fill(this.text.editedBy, { name: state.editor }) : this.text.watching;
            byId('copyButton').hidden = byId('keepLabel').hidden = !this.id;
            byId('keepBox').checked = state.keep;

            const settings = { name: state.name, ...state.settings, resolution: state.settings.width + 'x' + state.settings.height };
            document.querySelectorAll('[data-setting]').forEach(field => {
                const name = field.dataset.setting;
                const unsaved = name === 'resolution' ? 'width' in this.dirtySettings : name in this.dirtySettings;
                if (unsaved || field === document.activeElement && !locked) return;
                if (field.type === 'checkbox') field.checked = settings[name];
                else this.setValue(field, settings[name]);
            });

            const ids = new Set(state.slides.map(slide => slide.id));
            this.chosen = new Set([...this.chosen].filter(id => ids.has(id)));
            for (const id of this.dirtyDurations.keys()) if (!ids.has(id)) this.dirtyDurations.delete(id);
            for (const id of this.dirtySlides.keys()) if (!ids.has(id)) this.dirtySlides.delete(id);
            this.renderSlides(locked);
            this.renderMusic();
            this.renderLength();
            this.renderVideo(busy);
            this.renderChoice();
            this.renderDesign(locked);
            this.player.load(state);
            this.showSaving();
        }

        /* A value that is not in the list was set in the admin: keep it visible. */
        setValue(field, value) {
            if (field.tagName === 'SELECT' && !Array.from(field.options).some(option => option.value === String(value))) {
                field.add(new Option(value, value));
            }
            field.value = value;
        }

        renderSlides(locked) {
            const grid = byId('slides');
            const first = new Map();
            this.state.timeline.forEach(item => { if (!first.has(item[0])) first.set(item[0], item[1]); });
            const nodes = this.state.slides.map((slide, index) => {
                if (!this.tiles.has(slide.id)) this.tiles.set(slide.id, this.tile(slide));
                const node = this.tiles.get(slide.id);
                node.draggable = !locked;
                node.querySelector('.slide-number').textContent = index + 1;
                node.querySelector('.slide-start').textContent = first.has(index)
                    ? clock(first.get(index)) : this.text.notShown;
                node.classList.toggle('is-unseen', !first.has(index));
                node.querySelector('.slide-name').textContent = node.title = slide.name;
                node.querySelector('.slide-caption').textContent = slide.type === 'title' ? slide.subtitle : slide.caption;
                if (slide.type === 'title') {
                    const picture = node.querySelector('.slide-picture');
                    picture.textContent = slide.title;
                    picture.style.backgroundColor = slide.look.color;
                    picture.style.backgroundImage = slide.url ? 'url("' + slide.url + '")' : '';
                }
                const seconds = node.querySelector('.slide-seconds');
                seconds.placeholder = this.state.settings.slide_duration;
                if (!this.dirtyDurations.has(slide.id) && seconds !== document.activeElement) {
                    seconds.value = slide.duration === null ? '' : slide.duration;
                }
                return node;
            });
            for (const id of this.tiles.keys()) {
                if (!this.state.slides.some(slide => slide.id === id)) this.tiles.delete(id);
            }
            // Moving a node takes the focus from its field, so only if needed.
            if (nodes.length !== grid.children.length || nodes.some((node, index) => grid.children[index] !== node)) {
                grid.replaceChildren(...nodes);
            }
            byId('noSlides').hidden = nodes.length > 0;
        }

        tile(slide) {
            const node = byId('slideTemplate').content.firstElementChild.cloneNode(true);
            node.dataset.id = slide.id;
            node.classList.toggle('is-title', slide.type === 'title');
            const picture = node.querySelector('img');
            if (slide.type === 'image') {
                picture.src = slide.url;
                picture.nextElementSibling.remove();
            } else {
                picture.remove();
            }
            const box = node.querySelector('.slide-box');
            box.setAttribute('aria-label', slide.name);
            box.onclick = event => this.choose(slide.id, box.checked, event.shiftKey);
            node.querySelector('.slide-play').onclick = () => {
                if (!this.player.playFrom(slide.id)) this.say(this.text.neverShown, true);
                else byId('player').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
            };
            node.querySelector('.slide-edit').onclick = () => this.edit(slide.id);
            node.querySelector('.slide-remove').onclick = () => this.remove([slide.id]);
            const seconds = node.querySelector('.slide-seconds');
            seconds.oninput = () => {
                this.dirtyDurations.set(slide.id, seconds.value === '' && !seconds.validity.badInput
                    ? null : Number(seconds.value));
                this.later();
            };
            seconds.onblur = () => { if (this.isDirty()) this.flush().catch(() => {}); };
            node.ondragstart = event => {
                if (event.target !== node) return;
                this.dragged = node;
                node.classList.add('is-dragged');
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('text/plain', slide.name);
            };
            node.ondragend = () => {
                this.dragged = null;
                node.classList.remove('is-dragged');
                byId('slides').querySelectorAll('.is-target').forEach(one => one.classList.remove('is-target'));
            };
            node.ondragover = event => {
                if (!this.dragged || this.dragged === node) return;
                event.preventDefault();
                node.classList.add('is-target');
            };
            node.ondragleave = () => node.classList.remove('is-target');
            node.ondrop = event => {
                if (!this.dragged || this.dragged === node) return;
                event.preventDefault();
                event.stopPropagation();
                const order = Array.from(byId('slides').children);
                if (order.indexOf(this.dragged) < order.indexOf(node)) node.after(this.dragged);
                else node.before(this.dragged);
                this.saveOrder();
            };
            return node;
        }

        saveOrder() {
            const order = Array.from(byId('slides').children, node => Number(node.dataset.id));
            this.attempt('order/', 'POST', { order });
        }

        markPlaying(id) {
            if (this.current === id) return;
            this.current = id;
            for (const [key, node] of this.tiles) node.classList.toggle('is-playing', key === id);
        }

        /* --- design of the slideshow and of one slide --- */

        renderDesign(locked) {
            const { slides, settings } = this.state;
            byId('captionPlace').hidden = settings.caption_style === 'large';
            byId('colourField').hidden = settings.background !== 'color'
                && !slides.some(slide => slide.type === 'title' && !slide.url && !slide.background_color);
            const index = slides.findIndex(slide => slide.id === this.edited);
            const slide = slides[index];
            const panel = byId('slidePanel');
            panel.hidden = !slide;
            for (const [id, node] of this.tiles) node.classList.toggle('is-edited', Boolean(slide) && id === slide.id);
            if (!slide) {
                this.edited = null;
                return;
            }
            const isTitle = slide.type === 'title';
            const dirty = this.dirtySlides.get(slide.id) || {};
            byId('panelHead').textContent = fill(this.text.slide, { n: index + 1 });
            byId('panelBefore').disabled = index === 0;
            byId('panelNext').disabled = index === slides.length - 1;
            panel.querySelectorAll('.for-title').forEach(node => { node.hidden = !isTitle; });
            panel.querySelectorAll('.for-picture').forEach(node => { node.hidden = isTitle; });
            byId('panelColour').hidden = isTitle ? Boolean(slide.url) : slide.look.background !== 'color';
            byId('panelZoom').hidden = slide.type === 'video' || !slide.url;
            byId('titlePlain').hidden = !slide.url;
            panel.querySelectorAll('[data-slide]').forEach(field => {
                const name = field.dataset.slide;
                const isCurrent = field === document.activeElement && this.filled === slide.id && !locked;
                if (name in dirty) {
                    if (!isCurrent) field.value = dirty[name];
                } else if (!isCurrent) {
                    field.value = name === 'background_color' ? slide.background_color || settings.background_color
                        : slide[name] === undefined ? '' : slide[name];
                }
            });
            this.filled = slide.id;
        }

        /* Show the fields of a slide next to the player. */
        edit(id) {
            this.edited = id;
            byId('titlePictures').hidden = true;
            this.player.pause();
            if (id !== null) {
                if (this.player.goTo(id)) this.say('');
                else this.say(this.text.neverShown, true);
            }
            this.renderDesign(byId('slidePanel').disabled);
            if (id === null) return;
            byId('player').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
            const field = Array.from(byId('slidePanel').querySelectorAll('textarea, input[type=text]'))
                .find(one => one.offsetParent);
            if (field) field.focus({ preventScroll: true });
        }

        step(by) {
            const ids = this.state.slides.map(slide => slide.id);
            const id = ids[ids.indexOf(this.edited) + by];
            if (id !== undefined) this.edit(id);
        }

        typedSlide(field) {
            this.dirtySlides.set(this.edited, {
                ...this.dirtySlides.get(this.edited), [field.dataset.slide]: field.value });
            this.later();
        }

        async addTitle(place) {
            const state = await this.attempt('title/', 'POST', { place });
            if (state) this.edit(state.added[0]);
        }

        async titlePicture(method, body) {
            const path = 'slide/' + this.edited + '/picture/';
            try {
                const state = body instanceof FormData || !body ? await this.change(path, method, body)
                    : await this.askLicense(accept => this.change(path, method, { ...body, ...accept }));
                if (!state) return;
                this.say('');
                byId('titlePictures').hidden = true;
            } catch (error) {
                this.say(error.message, true);
                await this.reload();
            }
        }

        /* The pictures of the library to choose one from. */
        titleLibrary() {
            const list = byId('titlePictures');
            list.hidden = !list.hidden;
            const pictures = this.mediaLibrary.files.filter(file => file.media_type === 'image');
            list.replaceChildren(...pictures.map(file => {
                const button = document.createElement('button');
                const picture = new Image();
                Object.assign(button, { type: 'button', title: file.name,
                    onclick: () => this.titlePicture('POST', { media_id: file.id }) });
                Object.assign(picture, { src: file.url, alt: file.name, loading: 'lazy' });
                button.append(picture);
                return button;
            }));
            if (!pictures.length) list.textContent = this.text.noPictures;
        }

        renderMusic() {
            const music = this.state.music;
            byId('musicName').textContent = music
                ? '🎵 ' + music.name + (music.duration ? ' (' + clock(music.duration) + ')' : '')
                : this.text.noMusic;
            byId('musicButtons').hidden = !music;
        }

        renderLength() {
            const { slides, music, seconds, timeline, settings } = this.state;
            const parts = [fill(slides.length === 1 ? this.text.oneSlide : this.text.slides, { n: slides.length }), clock(seconds)];
            let hint = '';
            if (!music) {
                parts.push(this.text.silent);
            } else {
                const length = music.duration || 0;
                let end = '';
                if (settings.duration_mode === 'images' && slides.length && length) {
                    if (length < seconds - 0.05) end = this.text.musicRepeats;
                    else if (length > seconds + 0.05) {
                        end = settings.audio_trim_mode === 'fade' ? this.text.musicFades : this.text.musicCut;
                    }
                }
                parts.push(fill(this.text.music, { time: length ? clock(length) : '?' }) + (end ? ', ' + end : ''));
                const seen = new Set(timeline.map(item => item[0])).size;
                if (seen < slides.length) hint = fill(this.text.tooShort, { n: slides.length - seen });
                else if (timeline.length > slides.length) hint = this.text.slidesRepeat;
            }
            byId('length').textContent = parts.join(' · ');
            byId('lengthHint').textContent = hint;
            byId('lengthHint').hidden = !hint;
        }

        renderVideo(busy) {
            const { output, preview, error, slides } = this.state;
            byId('generateButton').disabled = busy || !slides.length || Boolean(this.id) && !this.state.editing;
            byId('checkButton').disabled = byId('generateButton').disabled || preview.status === 'processing';
            byId('rendering').hidden = !busy;
            byId('renderError').hidden = !error;
            byId('renderErrorText').textContent = error;

            byId('sample').hidden = !preview.status;
            byId('sampleState').textContent = preview.status === 'processing' ? this.text.sampleBusy
                : preview.status === 'failed' ? fill(this.text.sampleFailed, { error: preview.error }) : '';
            this.setVideo(byId('sampleVideo'), preview.status === 'ready' ? preview.url : null);

            byId('output').hidden = !output;
            this.setVideo(byId('outputVideo'), output ? output.url : null);
            if (output) {
                byId('outputDownload').href = output.download;
                byId('outputMade').textContent = output.made ? fill(this.text.made, { time: output.made }) : '';
                byId('outputChanged').hidden = !output.changed;
            }
        }

        setVideo(node, url) {
            node.hidden = !url;
            if ((node.getAttribute('src') || null) === url) return;
            if (url) node.src = url;
            else {
                node.removeAttribute('src');
                node.load();
            }
        }

        /* --- choosing slides --- */

        choose(id, on, range) {
            const ids = this.state.slides.map(slide => slide.id);
            const from = range ? ids.indexOf(this.anchor) : -1;
            const to = ids.indexOf(id);
            const touched = from < 0 ? [id] : ids.slice(Math.min(from, to), Math.max(from, to) + 1);
            touched.forEach(one => (on ? this.chosen.add(one) : this.chosen.delete(one)));
            this.anchor = id;
            this.renderChoice();
        }

        chosenIds() {
            return this.state.slides.map(slide => slide.id).filter(id => this.chosen.has(id));
        }

        renderChoice() {
            const total = this.state.slides.length;
            const count = this.chosen.size;
            for (const [id, node] of this.tiles) {
                node.classList.toggle('is-chosen', this.chosen.has(id));
                node.querySelector('.slide-box').checked = this.chosen.has(id);
            }
            const all = byId('chooseAll');
            all.checked = total > 0 && count === total;
            all.indeterminate = count > 0 && count < total;
            all.disabled = !total;
            byId('chosenCount').textContent = fill(this.text.chosen, { n: count, total });
            document.querySelectorAll('.for-chosen').forEach(node => { node.disabled = !count; });
        }

        /* --- actions --- */

        async remove(ids) {
            const state = await this.attempt('remove/', 'POST', { ids });
            if (!state) return;
            this.undoable = state.removed;
            byId('undoText').textContent = state.removed.length === 1
                ? this.text.removedOne : fill(this.text.removed, { n: state.removed.length });
            byId('undo').hidden = false;
        }

        async undo() {
            byId('undo').hidden = true;
            await this.attempt('restore/', 'POST', { ids: this.undoable });
        }

        /* One request per file: all together can exceed the request limit of the server. */
        async uploadSlides(fileList) {
            const files = Array.from(fileList);
            byId('fileInput').value = '';
            if (!files.length || this.uploading) return;
            this.uploading = true;
            const progress = byId('uploadProgress');
            progress.hidden = false;
            const errors = [];
            for (const [index, file] of files.entries()) {
                progress.textContent = fill(this.text.uploading, { n: index + 1, total: files.length });
                const body = new FormData();
                body.append('files', file);
                try {
                    await this.change('upload-media/', 'POST', body);
                } catch (error) {
                    errors.push(error.message.startsWith(file.name) ? error.message : file.name + ': ' + error.message);
                    if (this.id && !this.state.editing) break;
                }
            }
            this.uploading = false;
            progress.hidden = true;
            this.say(errors.join('\n'), errors.length > 0);
        }

        async uploadMusic(file) {
            byId('audioInput').value = '';
            if (!file) return;
            const body = new FormData();
            body.append('file', file);
            byId('musicProgress').hidden = false;
            if (await this.attempt('music/', 'POST', body)) this.say('');
            byId('musicProgress').hidden = true;
        }

        async toLibrary(body, library) {
            const state = await this.attempt('make-library/', 'POST', body);
            if (!state) return;
            this.say(state.added ? fill(this.text.addedToLibrary, { n: state.added }) : this.text.inLibrary);
            library.load();
        }

        async generate() {
            if (this.state.output && !confirm(this.text.replaceVideo)) return;
            if (await this.attempt('generate/', 'POST')) this.say('');
        }

        async sample() {
            const slide = this.chosenIds()[0] || this.current || this.state.slides[0].id;
            if (await this.attempt('preview/', 'POST', { slide })) this.say('');
        }

        async copy() {
            try {
                if (this.state.editing) await this.flush();
            } catch (error) {
                this.say(error.message, true);
                return;
            }
            copyProject(this.id);
        }

        async keep(box) {
            try {
                this.apply(await this.enqueue(() =>
                    this.request(this.id + '/settings/', 'PUT', { keep: box.checked })));
            } catch (error) {
                box.checked = !box.checked;
                this.say(error.message, true);
            }
        }

        typed(field) {
            const name = field.dataset.setting;
            if (name === 'resolution') {
                const [width, height] = field.value.split('x').map(Number);
                Object.assign(this.dirtySettings, { width, height });
            } else if (field.type === 'checkbox') {
                this.dirtySettings[name] = field.checked;
            } else if (field.type === 'number' || name === 'fps') {
                this.dirtySettings[name] = field.value === '' ? null : Number(field.value);
            } else {
                this.dirtySettings[name] = field.value;
            }
            this.later();
        }

        bind() {
            document.querySelectorAll('[data-setting]').forEach(field => {
                field.addEventListener('input', () => this.typed(field));
                field.addEventListener('blur', () => { if (this.isDirty()) this.flush().catch(() => {}); });
            });
            document.querySelectorAll('[data-slide]').forEach(field => {
                field.addEventListener('input', () => this.typedSlide(field));
                field.addEventListener('blur', () => { if (this.isDirty()) this.flush().catch(() => {}); });
            });
            byId('addTitle').onclick = () => this.addTitle('start');
            byId('addClosing').onclick = () => this.addTitle('end');
            byId('panelBefore').onclick = () => this.step(-1);
            byId('panelNext').onclick = () => this.step(1);
            byId('panelClose').onclick = () => this.edit(null);
            byId('titleUpload').onclick = () => byId('titleInput').click();
            byId('titleInput').onchange = event => {
                const file = event.target.files[0];
                event.target.value = '';
                if (!file) return;
                const body = new FormData();
                body.append('file', file);
                this.titlePicture('POST', body);
            };
            byId('titleLibrary').onclick = () => this.titleLibrary();
            byId('titlePlain').onclick = () => this.titlePicture('DELETE');
            byId('slideshowForm').onsubmit = event => event.preventDefault();
            // Enter in a field must not press the first button of the form.
            byId('slideshowForm').addEventListener('keydown', event => {
                if (event.key === 'Enter' && event.target.tagName === 'INPUT') {
                    event.preventDefault();
                    if (event.target.id === 'chosenSeconds') byId('applySeconds').click();
                    else event.target.blur();
                }
            });
            byId('takeButton').onclick = () => {
                if (!this.state.editor || confirm(fill(this.text.confirmTake, { name: this.state.editor }))) this.take();
            };
            byId('copyButton').onclick = () => this.copy();
            byId('keepBox').onchange = event => this.keep(event.target);
            byId('generateButton').onclick = () => this.generate();
            byId('checkButton').onclick = () => this.sample();
            byId('undoButton').onclick = () => this.undo();
            byId('chooseAll').onchange = event => {
                this.chosen = new Set(event.target.checked ? this.state.slides.map(slide => slide.id) : []);
                this.renderChoice();
            };
            byId('removeChosen').onclick = () => this.remove(this.chosenIds());
            byId('chosenToLibrary').onclick = () => this.toLibrary({ ids: this.chosenIds() }, this.mediaLibrary);
            byId('applySeconds').onclick = () => {
                const field = byId('chosenSeconds');
                const seconds = field.value === '' && !field.validity.badInput ? null : Number(field.value);
                this.attempt('duration/', 'POST', { ids: this.chosenIds(), seconds });
            };
            byId('musicRemove').onclick = () => {
                if (confirm(this.text.removeMusic)) this.attempt('music/', 'DELETE');
            };
            byId('musicToLibrary').onclick = () => this.toLibrary({ kind: 'audio' }, this.audioLibrary);

            for (const input of [byId('fileInput'), byId('audioInput'), byId('titleInput')]) {
                // Keeps the admin theme from looking for a text field next to it.
                input.hasChangeListener = true;
            }
            const zone = byId('uploadZone');
            zone.onclick = () => byId('fileInput').click();
            byId('fileInput').onchange = event => this.uploadSlides(event.target.files);
            byId('audioInput').onchange = event => this.uploadMusic(event.target.files[0]);
            zone.ondragover = event => { event.preventDefault(); zone.classList.add('is-over'); };
            zone.ondragleave = () => zone.classList.remove('is-over');
            zone.ondrop = event => {
                event.preventDefault();
                zone.classList.remove('is-over');
                if (!zone.disabled && !zone.closest('fieldset').disabled) this.uploadSlides(event.dataTransfer.files);
            };
            document.querySelectorAll('[data-tab]').forEach(button => {
                button.onclick = () => {
                    button.parentNode.querySelectorAll('[data-tab]').forEach(one => {
                        one.setAttribute('aria-selected', String(one === button));
                        byId(one.dataset.tab).hidden = one !== button;
                    });
                };
            });

            window.addEventListener('beforeunload', event => {
                if (this.isDirty() || this.waiting || this.uploading) event.preventDefault();
            });
            window.addEventListener('pagehide', () => {
                if (this.id && this.state.editing) {
                    this.request(this.id + '/lock/', 'POST', { action: 'release' }, { keepalive: true }).catch(() => {});
                }
            });
            // The browser may show a page it kept; it gave the slideshow free.
            window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
        }

        openLibraries(options) {
            const open = (id, kind, accept, onAdd) => new SlideshowLibrary(byId(id), {
                kind, accept, onAdd, csrf: this.csrf, text: options.text, api: options.api });
            this.mediaLibrary = open('mediaLibrary', 'media', options.media, async ids => {
                const state = await this.askLicense(accept =>
                    this.change('add-library-media/', 'POST', { media_ids: ids, ...accept }));
                if (!state) return null;
                if (state.errors) throw new Error(state.errors.join('\n'));
                return fill(this.text.added, { n: state.added.length });
            });
            this.audioLibrary = open('audioLibrary', 'audio', options.audio, async ids => {
                await this.change('add-library-audio/', 'POST', { audio_id: ids[0] });
                return this.text.musicAdded;
            });
        }
    }

    window.SlideshowEditor = SlideshowEditor;
}());
