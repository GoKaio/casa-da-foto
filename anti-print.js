'use strict';

window.AntiPrintProtection = {
  init(isEnabled) {
    let unfocused = !document.hasFocus();
    let captureTimer;

    const refresh = () => {
      const enabled = Boolean(isEnabled());
      document.body.classList.toggle('capture-protected-gallery', enabled);
      document.body.classList.toggle('capture-photo-obscured',
        enabled && (unfocused || document.hidden || captureTimer !== undefined));
    };

    // shortcut: browsers may not receive operating-system capture events, so refresh on focus and visibility changes too.
    const onCaptureKey = event => {
      const systemShortcut = event.metaKey && event.shiftKey &&
        ['KeyS', 'Digit3', 'Digit4', 'Digit5'].includes(event.code);
      if (!isEnabled() || !(event.key === 'PrintScreen' || event.code === 'PrintScreen' || systemShortcut)) return;
      clearTimeout(captureTimer);
      captureTimer = setTimeout(() => {
        captureTimer = undefined;
        refresh();
      }, 2000);
      refresh();
    };

    window.addEventListener('keydown', onCaptureKey);
    window.addEventListener('keyup', onCaptureKey);
    window.addEventListener('blur', () => {
      unfocused = true;
      refresh();
    });
    window.addEventListener('focus', () => {
      unfocused = false;
      refresh();
    });
    document.addEventListener('visibilitychange', refresh);

    for (const type of ['contextmenu', 'dragstart']) {
      document.addEventListener(type, event => {
        if (isEnabled() && event.target.closest?.('[data-protected-photo]') &&
            !event.target.closest('button, input, textarea')) event.preventDefault();
      });
    }

    refresh();
    return refresh;
  }
};
