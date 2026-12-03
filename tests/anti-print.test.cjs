const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '..', 'anti-print.js'), 'utf8');

test('desfoque da galeria acompanha captura, foco e configuração', () => {
  const classes = new Set();
  const window = new EventTarget();
  const document = Object.assign(new EventTarget(), {
    hasFocus: () => true,
    hidden: false,
    body: { classList: { toggle: (name, active) => active ? classes.add(name) : classes.delete(name) } }
  });
  let timer;
  vm.runInNewContext(script, {
    window, document,
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { timer = undefined; }
  });

  let enabled = true;
  const refresh = window.AntiPrintProtection.init(() => enabled);
  const blurred = () => classes.has('capture-photo-obscured');
  const print = () => window.dispatchEvent(Object.assign(new Event('keyup'), { key: 'PrintScreen' }));

  assert.ok(!blurred());
  print();
  assert.ok(blurred());
  timer();
  assert.ok(!blurred());
  window.dispatchEvent(new Event('blur'));
  assert.ok(blurred());
  window.dispatchEvent(new Event('focus'));
  assert.ok(!blurred());
  document.hidden = true;
  document.dispatchEvent(new Event('visibilitychange'));
  assert.ok(blurred());
  enabled = false;
  refresh();
  print();
  assert.ok(!blurred() && !classes.has('capture-protected-gallery'));
});
