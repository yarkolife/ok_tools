(function () {
    'use strict';

    let number = 0;

    window.reelAsk = function (text) {
        return new Promise(resolve => {
            const dialog = document.createElement('dialog');
            dialog.className = 'reel-ask';
            const message = document.createElement('p');
            message.id = `reel-question-${++number}`;
            dialog.setAttribute('aria-labelledby', message.id);
            message.textContent = text;
            const actions = document.createElement('div');

            function button(label, value) {
                const item = document.createElement('button');
                item.type = 'button';
                item.textContent = label;
                item.onclick = () => dialog.close(value);
                actions.append(item);
                return item;
            }

            button(window.reelWords.no, 'no').autofocus = true;
            button(window.reelWords.yes, 'yes');
            dialog.append(message, actions);
            dialog.onclick = event => {
                if (event.target !== dialog) return;
                const box = dialog.getBoundingClientRect();
                if (event.clientX < box.left || event.clientX > box.right ||
                    event.clientY < box.top || event.clientY > box.bottom) dialog.close('no');
            };
            dialog.onclose = () => {
                dialog.remove();
                resolve(dialog.returnValue === 'yes');
            };
            document.body.append(dialog);
            dialog.showModal();
        });
    };
}());
