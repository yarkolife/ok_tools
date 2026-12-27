/* The part of the video on the phone, around tools/reel_part.js.
 *
 * It is folded up while a suggestion is good enough: strip and preview are
 * loaded only when somebody opens it.
 */
(function () {
    'use strict';

    const make = window.reelPart;

    window.reelPart = function (page) {
        const byId = id => document.getElementById(id);
        const words = window.reelPlaces;
        const box = byId('ownPart');
        let video = null;         // what the page has chosen
        let waiting = false;      // not shown yet, because the box is closed
        let begun = false;

        const suggested = () => {
            const { suggestions } = page.state();
            return (suggestions && suggestions.parts) || [];
        };

        function name() {
            const { start } = page.settings();
            const second = start.mode === 'manual' ? start.second : start.mode === 'zero' ? 0 : null;
            const time = second === null ? '' : `${Math.floor(second / 60)}:${String(Math.floor(second % 60)).padStart(2, '0')}`;
            byId('partPlace').textContent = [
                time ? page.fill(words.from, { time }) : words.middle, video ? '' : words.file].filter(Boolean).join('. ');
        }

        const part = make({ ...page, changed() { page.changed(); name(); } });

        /* Open where nothing is suggested, and for a part of one's own. */
        function wantsOpen() {
            const { start } = page.settings();
            const parts = suggested();
            return !parts.length
                || (start.mode === 'manual' && !parts.some(one => Math.abs(one.second - start.second) < .02));
        }

        function show() {
            waiting = !box.open;
            if (box.open) part.show(video);
        }

        box.ontoggle = () => {
            part.rest(!box.open);
            if (box.open && waiting) show();
        };

        return {
            show(chosen) {
                video = chosen;
                name();
                box.hidden = !chosen && !page.settings().path;
                byId('videoPick').hidden = page.state().videos.length < 2;
                if (!begun) box.open = Boolean(chosen) && wantsOpen();
                begun = true;
                show();
            },
            showHook() { part.showHook(); },
            ready: () => part.ready(),
        };
    };
}());
