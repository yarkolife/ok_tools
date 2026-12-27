/* Stands in for tools/reel_part.js: the phone only names the chosen part.
 * The strip and the frame are on the desktop page.
 */
(function () {
    'use strict';

    window.reelPart = function (page) {
        const place = document.getElementById('partPlace');
        const words = window.reelPlaces;

        function show() {
            const { start } = page.settings();
            const second = start.mode === 'manual' ? start.second : null;
            const time = second === null ? '' : `${Math.floor(second / 60)}:${String(Math.floor(second % 60)).padStart(2, '0')}`;
            place.textContent = `${time ? page.fill(words.from, { time }) : words.middle}. ${words.own}`;
        }

        return { show, showHook: show };
    };
}());
