/* Page "publish by hand": loads the file, opens the share sheet, copies the text.
   The share sheet needs a fresh tap, so the file is loaded before the button works. */
(function () {
  'use strict';
  var config = JSON.parse(document.getElementById('hand-config').textContent);
  var texts = JSON.parse(document.getElementById('hand-texts').textContent);
  var form = document.getElementById('hand-form');
  var text = document.getElementById('hand-text');
  var status = document.getElementById('hand-status');
  var share = document.getElementById('hand-share');
  var progress = document.getElementById('hand-progress');
  var ios = /iPhone|iPad|iPod/.test(navigator.userAgent)
    || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  var files = [];
  var saved = text.value;
  var leaving = false;

  // ---- text ----
  function copy(value) {
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(value);
    return Promise.reject(new Error('no clipboard'));
  }
  function copyWithSign(button, value) {
    var label = button.textContent;
    copy(value).catch(function () { text.focus(); text.select(); document.execCommand('copy'); })
      .then(function () {
        button.textContent = '✓ ' + texts.copied;
        setTimeout(function () { button.textContent = label; }, 1600);
      });
  }
  document.getElementById('hand-copy').addEventListener('click', function () { copyWithSign(this, text.value); });
  document.querySelectorAll('[data-copy]').forEach(function (button) {
    button.addEventListener('click', function () { copyWithSign(button, button.dataset.copy); });
  });
  text.addEventListener('change', function () {
    if (text.value === saved) return;
    var data = new FormData(form);
    data.delete('link');
    data.set('aktion', 'text');
    var value = text.value;
    fetch(location.pathname, {method: 'POST', body: data}).then(function (answer) {
      if (answer.ok) saved = value;
    }).catch(function () { /* sent again with the mark */ });
  });

  // ---- file ----
  function load(entry, done) {
    return fetch(entry.url).then(function (answer) {
      var type = answer.headers.get('Content-Type') || '';
      if (!answer.ok || type.split('/')[0] !== entry.type.split('/')[0]) throw new Error('HTTP ' + answer.status);
      var total = Number(answer.headers.get('Content-Length')) || 0;
      if (!answer.body || !answer.body.getReader || !total) return answer.blob();
      var reader = answer.body.getReader();
      var parts = [];
      var got = 0;
      return (function next() {
        return reader.read().then(function (piece) {
          if (piece.done) return new Blob(parts, {type: entry.type});
          parts.push(piece.value);
          got += piece.value.length;
          done(Math.min(got / total, 1));
          return next();
        });
      })();
    }).then(function (blob) { return new File([blob], entry.name, {type: entry.type}); });
  }
  function prepare() {
    share.disabled = true;
    share.textContent = texts.share;
    progress.hidden = false;
    var chain = Promise.resolve([]);
    config.files.forEach(function (entry, index) {
      chain = chain.then(function (list) {
        return load(entry, function (part) { progress.value = (index + part) / config.files.length; })
          .then(function (file) { return list.concat([file]); });
      });
    });
    chain.then(function (list) {
      files = list;
      progress.hidden = true;
      if (!navigator.canShare || !navigator.canShare({files: files})) {
        status.textContent = texts.unsupported;
        document.querySelector('#hand-form details').open = true;
        return;
      }
      status.textContent = texts.ready;
      share.disabled = false;
    }).catch(function () {
      files = [];
      progress.hidden = true;
      status.textContent = texts.failed;
      share.textContent = texts.again;
      share.disabled = false;
    });
  }
  if (share) {
    share.addEventListener('click', function () {
      if (!files.length) { prepare(); return; }
      // Text as part of the share makes some apps drop the file, so it travels in the clipboard.
      var copied = copy(text.value).catch(function () {});
      var open = function () {
        return navigator.share({files: files}).then(function () {
          status.textContent = texts.shared;
          document.getElementById('hand-mark').scrollIntoView({block: 'center'});
        })
          .catch(function () { /* closed without sharing */ });
      };
      // Safari allows the share sheet only right in the tap, others wait for the clipboard.
      if (ios) open(); else copied.then(open);
    });
    prepare();
  }
  if (ios) {
    var app = document.getElementById('hand-open');
    app.href = config.platform === 'instagram' ? 'instagram://app' : 'fb://';
    app.removeAttribute('target');
  }

  // ---- somebody else was faster ----
  form.addEventListener('submit', function () { leaving = true; });
  function look() {
    if (document.hidden || leaving) return;
    fetch(config.state).then(function (answer) { return answer.json(); }).then(function (state) {
      if (!state.open && !leaving) location.replace(location.pathname);
    }).catch(function () { /* offline, or logged out */ });
  }
  document.addEventListener('visibilitychange', look);
  setInterval(look, 20000);
})();
