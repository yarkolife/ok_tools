/* The shared slideshow library: one instance for pictures and videos, one for music.
 *
 * new SlideshowLibrary(element, {
 *     kind: 'media' | 'audio', api: '/tools/api/library/', csrf, accept, text: {...},
 *     onAdd(ids): called with the chosen ids in the order shown, may return a promise;
 *         the result is shown, null means that nothing was added
 * })
 */
(function () {
    'use strict';

    function el(tag, props, ...children) {
        const node = Object.assign(document.createElement(tag), props || {});
        node.append(...children.filter(child => child !== null));
        return node;
    }

    function fill(text, values) {
        return text.replace(/\{(\w+)\}/g, (all, key) => (key in values ? values[key] : all));
    }

    function length(seconds) {
        const whole = Math.round(seconds);
        return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0');
    }

    class SlideshowLibrary {
        constructor(root, options) {
            Object.assign(this, options);
            this.root = root;
            this.files = [];
            this.folders = [];
            this.view = 'all';      // 'all', 'none' or the id of a folder
            this.chosen = new Set();
            this.anchor = null;     // last clicked file, start of a Shift range
            this.build();
            this.load();
        }

        async request(path, method, body) {
            const headers = { 'X-CSRFToken': this.csrf };
            if (body && !(body instanceof FormData)) {
                headers['Content-Type'] = 'application/json';
                body = JSON.stringify(body);
            }
            const response = await fetch(this.api + this.kind + '/' + path, { method, headers, body });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(response.status === 413
                    ? this.text.tooLarge
                    : data.error || data.detail || 'HTTP ' + response.status);
            }
            return data;
        }

        /* Run an action, show what went wrong, and show the current state after it. */
        async run(action, done) {
            try {
                await action();
                this.say(done || '');
            } catch (error) {
                this.say(error.message, true);
            }
            await this.load();
        }

        say(message, isError) {
            this.note.textContent = message;
            this.note.hidden = !message;
            this.note.classList.toggle('is-error', Boolean(isError));
        }

        async load() {
            try {
                const data = await this.request('', 'GET');
                // By name, "2" before "10": a series of photos is added in its own order.
                this.files = data.results.sort((one, other) =>
                    one.name.localeCompare(other.name, undefined, { numeric: true, sensitivity: 'base' }));
                this.folders = data.folders;
            } catch (error) {
                this.say(error.message, true);
                return;
            }
            if (typeof this.view === 'number' && !this.folders.some(folder => folder.id === this.view)) {
                this.view = 'all';
            }
            this.render();
        }

        build() {
            const text = this.text;
            const button = (label, onclick, style) => el('button', {
                type: 'button', className: 'lib-btn ' + (style || ''), textContent: label, onclick });

            this.root.classList.add('lib', 'lib-' + this.kind);
            this.side = el('div', { className: 'lib-side' });
            this.title = el('h4');
            this.search = el('input', { type: 'search', placeholder: text.search, oninput: () => this.render() });
            this.search.setAttribute('aria-label', text.search);
            // The library sits inside the form of the slideshow.
            this.search.onkeydown = event => { if (event.key === 'Enter') event.preventDefault(); };
            this.type = el('select', { onchange: () => this.render() },
                new Option(text.allTypes, ''), new Option(text.images, 'image'), new Option(text.videos, 'video'));
            this.type.setAttribute('aria-label', text.type);
            this.type.hidden = this.kind !== 'media';
            this.rename = button(text.rename, () => this.renameFolder());
            this.remove = button(text.deleteFolder, () => this.deleteFolder(), 'lib-danger');
            this.input = el('input', { type: 'file', multiple: true, accept: this.accept, hidden: true,
                hasChangeListener: true });  // keeps the admin theme from looking for a text field next to it
            this.input.onchange = () => this.upload(this.input.files);
            this.uploadButton = button(text.upload, () => this.input.click());
            this.note = el('p', { className: 'lib-note', hidden: true });
            this.note.setAttribute('role', 'status');

            this.all = el('input', { type: 'checkbox', onchange: () => this.chooseAll() });
            this.count = el('span');
            this.add = button('', () => this.addChosen(), 'lib-primary');
            this.add.hidden = this.kind !== 'media';
            this.target = el('select', { onchange: () => this.move() });
            this.target.setAttribute('aria-label', text.move);
            this.drop = button(text.delete, () => this.deleteChosen(), 'lib-danger');

            this.grid = el('div', { className: 'lib-files' });
            const main = el('div', {},
                el('div', { className: 'lib-head' }, this.title, this.rename, this.remove, this.search, this.type,
                    this.uploadButton, this.input),
                this.note,
                el('div', { className: 'lib-actions' },
                    el('label', { className: 'lib-all' }, this.all, this.count),
                    this.add, this.target, this.drop),
                this.grid);
            const withFiles = event => Array.from(event.dataTransfer.types).includes('Files');
            main.addEventListener('dragover', event => {
                if (!withFiles(event)) return;
                event.preventDefault();
                this.grid.classList.add('is-over');
            });
            main.addEventListener('dragleave', () => this.grid.classList.remove('is-over'));
            main.addEventListener('drop', event => {
                if (!withFiles(event)) return;
                event.preventDefault();
                this.grid.classList.remove('is-over');
                this.upload(event.dataTransfer.files);
            });
            this.root.append(this.side, main);
            // Licenses are confirmed on other pages: look again when this one is back in view.
            document.addEventListener('visibilitychange', () => {
                if (!document.hidden && !this.uploadButton.disabled) this.load();
            });
        }

        inView(file, view) {
            return view === 'all' || (view === 'none' ? file.folder === null : file.folder === view);
        }

        /* What the search looks through: users' pictures also by license. */
        wordsOf(file) {
            const license = file.license;
            return [file.name, ...(license ? [license.number, license.title, license.author] : [])].join(' ').toLowerCase();
        }

        shown() {
            const words = this.search.value.trim().toLowerCase();
            return this.files.filter(file => this.inView(file, this.view)
                && (!words || this.wordsOf(file).includes(words))
                && (!this.type.value || file.media_type === this.type.value));
        }

        render() {
            const shown = this.shown();
            // Only what is visible can be chosen: nothing happens to a file unseen.
            const ids = new Set(shown.map(file => file.id));
            this.chosen = new Set([...this.chosen].filter(id => ids.has(id)));
            this.renderFolders();
            this.grid.replaceChildren(...(shown.length
                ? shown.map(file => this.tile(file))
                : [el('div', { className: 'lib-empty', textContent:
                    this.search.value || this.type.value ? this.text.nothingFound
                        : this.uploadButton.hidden ? this.text.emptyUsers : this.text.empty })]));
            this.renderChoice();
        }

        renderFolders() {
            const entry = (view, name) => {
                const node = el('button', { type: 'button', className: 'lib-view', title: name, onclick: () => {
                    this.view = view;
                    this.chosen.clear();
                    this.anchor = null;
                    this.say('');
                    this.render();
                } }, el('span', { textContent: name }),
                    el('span', { textContent: this.files.filter(file => this.inView(file, view)).length }));
                if (view === this.view) {
                    node.setAttribute('aria-current', 'true');
                    this.title.textContent = name;
                }
                return node;
            };
            this.side.replaceChildren(
                entry('all', this.text.all), entry('none', this.text.none),
                ...this.folders.map(folder => entry(folder.id, folder.name)),
                el('button', { type: 'button', className: 'lib-btn', textContent: this.text.newFolder,
                    onclick: () => this.createFolder() }));
            const fixed = this.folders.some(folder => folder.id === this.view && folder.fixed);
            this.rename.hidden = this.remove.hidden = typeof this.view !== 'number' || fixed;
            this.uploadButton.hidden = fixed;
            this.target.replaceChildren(
                new Option(this.text.move, 'choose'), new Option(this.text.none, ''),
                ...this.folders.filter(folder => !folder.fixed).map(folder => new Option(folder.name, folder.id)));
        }

        tile(file) {
            const box = el('input', { type: 'checkbox', checked: this.chosen.has(file.id) });
            box.setAttribute('aria-label', file.name);
            const node = el('div', { className: 'lib-file', title: file.name }, box);
            node.dataset.id = file.id;
            if (this.kind === 'media') {
                node.append(file.media_type === 'image'
                    ? el('img', { src: file.url, alt: '', loading: 'lazy', draggable: false })
                    : el('div', { className: 'lib-video', textContent: '▶ ' + this.text.video }));
            }
            if (file.license) {
                const { number, title, author, state } = file.license;
                node.title = number + ' ' + title;
                node.append(
                    el('div', { className: 'lib-name', textContent: number + ' ' + title }),
                    el('div', { className: 'lib-author', textContent: author }));
                if (state !== 'confirmed') {
                    node.append(el('div', { className: 'lib-badge', textContent:
                        state === 'deleted' ? this.text.licenseDeleted : this.text.unconfirmed }));
                }
            } else {
                node.append(el('div', { className: 'lib-name', textContent:
                    file.name + (file.duration ? ' (' + length(file.duration) + ')' : '') }));
            }
            if (this.kind === 'audio') {
                node.append(el('button', { type: 'button', className: 'lib-btn', textContent: this.text.use,
                    onclick: event => { event.stopPropagation(); this.addIds([file.id]); } }));
            }
            node.onclick = event => this.choose(
                file.id, event.target === box ? box.checked : !this.chosen.has(file.id), event.shiftKey);
            return node;
        }

        choose(id, on, range) {
            const ids = this.shown().map(file => file.id);
            const from = range ? ids.indexOf(this.anchor) : -1;
            const to = ids.indexOf(id);
            const touched = from < 0 ? [id] : ids.slice(Math.min(from, to), Math.max(from, to) + 1);
            touched.forEach(one => (on ? this.chosen.add(one) : this.chosen.delete(one)));
            this.anchor = id;
            this.renderChoice();
        }

        chooseAll() {
            this.chosen = new Set(this.all.checked ? this.shown().map(file => file.id) : []);
            this.renderChoice();
        }

        renderChoice() {
            const total = this.shown().length;
            const count = this.chosen.size;
            this.grid.querySelectorAll('.lib-file').forEach(node => {
                const on = this.chosen.has(Number(node.dataset.id));
                node.classList.toggle('is-chosen', on);
                node.querySelector('input').checked = on;
            });
            this.all.checked = total > 0 && count === total;
            this.all.indeterminate = count > 0 && count < total;
            this.all.disabled = !total;
            this.count.textContent = count
                ? fill(this.text.chosen, { n: count, total })
                : fill(this.text.chooseAll, { total });
            this.add.textContent = fill(this.text.add, { n: count });
            this.add.disabled = this.target.disabled = this.drop.disabled = !count;
        }

        chosenIds() {
            return this.shown().map(file => file.id).filter(id => this.chosen.has(id));
        }

        async addIds(ids) {
            try {
                const message = await this.onAdd(ids);
                if (message === null) return;   // changed their mind: keep the selection
                this.chosen.clear();
                this.renderChoice();
                this.say(message || '');
            } catch (error) {
                this.say(error.message, true);
            }
        }

        async addChosen() {
            this.add.disabled = true;   // a double click must not add them twice
            await this.addIds(this.chosenIds());
            this.renderChoice();
        }

        move() {
            const ids = this.chosenIds();
            const folder = this.target.value;
            if (folder === 'choose' || !ids.length) return;
            const name = this.target.selectedOptions[0].textContent;
            this.run(() => this.request('move/', 'POST', { ids, folder: folder ? Number(folder) : null }),
                fill(this.text.moved, { n: ids.length, folder: name }));
        }

        deleteChosen() {
            const ids = this.chosenIds();
            if (!ids.length || !confirm(fill(this.text.confirmDelete, { n: ids.length }))) return;
            this.run(() => this.request('bulk-delete/', 'POST', { ids }),
                fill(this.text.deleted, { n: ids.length }));
        }

        createFolder() {
            const name = prompt(this.text.folderName);
            if (!name) return;
            this.run(async () => {
                this.view = (await this.request('folders/', 'POST', { name })).folder.id;
                this.chosen.clear();
            });
        }

        folder() {
            return this.folders.find(folder => folder.id === this.view);
        }

        renameFolder() {
            const folder = this.folder();
            const name = prompt(this.text.folderName, folder.name);
            if (!name || name === folder.name) return;
            this.run(() => this.request('folders/' + folder.id + '/', 'PUT', { name }));
        }

        deleteFolder() {
            const folder = this.folder();
            if (this.files.some(file => file.folder === folder.id)) {
                this.say(this.text.folderNotEmpty, true);
                return;
            }
            if (!confirm(fill(this.text.confirmFolder, { folder: folder.name }))) return;
            this.run(() => this.request('folders/' + folder.id + '/', 'DELETE'));
        }

        /* One request per file: all together can exceed the request limit of the server. */
        async upload(fileList) {
            const files = Array.from(fileList);
            this.input.value = '';
            if (!files.length || this.uploadButton.disabled || this.uploadButton.hidden) return;
            const folder = typeof this.view === 'number' ? this.view : '';
            this.uploadButton.disabled = true;
            const errors = [];
            for (const [index, file] of files.entries()) {
                this.say(fill(this.text.uploading, { n: index + 1, total: files.length }));
                const body = new FormData();
                body.append('files', file);
                body.append('folder', folder);
                try {
                    await this.request('upload/', 'POST', body);
                } catch (error) {
                    errors.push(error.message.startsWith(file.name) ? error.message : file.name + ': ' + error.message);
                }
            }
            this.uploadButton.disabled = false;
            this.say(errors.length ? errors.join('\n') : fill(this.text.uploaded, { n: files.length }), errors.length);
            await this.load();
        }
    }

    window.SlideshowLibrary = SlideshowLibrary;
}());
