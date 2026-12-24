/* The buttons next to the mark of a video file: convert, repair the sound,
   the sound is wanted
   (media_files/broadcast_check.py). Works without leaving the page, so
   nothing typed there is lost. */
(function () {
  'use strict';

  function token() {
    var field = document.querySelector('[name=csrfmiddlewaretoken]');
    if (field) return field.value;
    if (typeof PLANNING_CSRF_TOKEN === 'string') return PLANNING_CSRF_TOKEN;
    var match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest && event.target.closest('.ok-broadcast-convert');
    if (!button || button.disabled) return;
    event.preventDefault();
    button.disabled = true;
    var hint = document.createElement('span');
    hint.className = 'ok-broadcast-hint';
    fetch(button.dataset.url, {
      method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': token() }
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) throw new Error(data.error || 'HTTP ' + response.status);
        hint.textContent = data.message;
        // The answer replaces the button or the part of the mark it is for.
        var part = button.dataset.part && button.closest(button.dataset.part);
        (part || button).replaceWith(hint);
      });
    }).catch(function (error) {
      var old = button.nextElementSibling;
      if (old && old.classList.contains('is-error')) old.remove();
      hint.classList.add('is-error');
      hint.textContent = error.message;
      button.after(hint);
      button.disabled = false;
    });
  });
})();
