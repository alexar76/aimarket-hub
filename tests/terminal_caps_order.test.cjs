// The catalogue's order (owner, 2026-12-19): outside sellers first, the operator's own after, and within each group
// the sellers take turns, one offer each per round. Before, the list was alphabetical by seller name: on 19 December
// agent-exec (33 offers) filled rows 1-33 for its name alone and Machina (8 offers) sat at rows 296-303 of 350.
// These tests run the page's own sortCaps (from terminal-home.html) on a catalogue shaped like that one.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const page = fs.readFileSync(path.join(__dirname, '..', 'terminal-home.html'), 'utf8');
function section(start, end) {
  const from = page.indexOf(start), to = page.indexOf(end, from);
  assert.ok(from >= 0 && to > from, `section ${start}`);
  return page.slice(from, to);
}

function load(ownSellers) {
  const ctx = { URL };
  if (ownSellers) ctx.window = { __HUB_OWN_SELLERS: ownSellers };
  vm.createContext(ctx);
  vm.runInContext(section('  function ownSellerHosts(', '  async function fetchCapsPage('), ctx);
  return ctx;
}

function offers(hub, n, extra = {}) {
  return Array.from({ length: n }, (_, i) => ({
    capability_id: `${hub.split('//')[1].split('.')[0]}_${String(i).padStart(2, '0')}`, source_hub: hub, ...extra,
  }));
}

const OWN = ['modelmarket.dev', 'independentai.network', 'attestedmemory.net'];
const AGENT_EXEC = 'https://agent-exec.448c.org';
const MACHINA = 'https://mach402.dev';
function catalogue() {
  return [
    ...offers('https://iot.modelmarket.dev', 81),
    ...offers('https://independentai.network/hub', 35),
    ...offers(AGENT_EXEC, 33),
    ...offers('https://hub.attestedmemory.net', 23),
    ...offers(MACHINA, 8),
    { capability_id: 'math.factor@v1', source_hub: 'local' },
  ];
}
const DAY = 86400000;

test('outside sellers come first, and the operator\'s own after them', () => {
  const ctx = load(OWN);
  const list = ctx.sortCaps(catalogue(), 20441 * DAY);
  assert.equal(list.length, 181);
  const outside = new Set([AGENT_EXEC, MACHINA]);
  assert.ok(list.slice(0, 41).every(c => outside.has(c.source_hub)), 'the first 41 rows are the two outside sellers');
  assert.ok(list.slice(41).every(c => !outside.has(c.source_hub)), 'no outside offer after the first own one');
});

test('sellers take turns: eight offers are not buried under thirty-three', () => {
  const ctx = load(OWN);
  const head = ctx.sortCaps(catalogue(), 20441 * DAY).slice(0, 16).map(c => c.source_hub);
  const machina = head.filter(h => h === MACHINA).length;
  assert.equal(machina, 8, 'all eight Machina offers are within the first sixteen rows');
  for (let i = 1; i < 16; i++) assert.notEqual(head[i], head[i - 1], `rows ${i} and ${i + 1} are from different sellers`);
});

test('the seller that opens the round changes every UTC day', () => {
  const ctx = load(OWN);
  const first = d => ctx.sortCaps(catalogue(), d * DAY + 5000)[0].source_hub;
  assert.notEqual(first(20441), first(20442));
  assert.equal(first(20441), first(20443));
  assert.equal(ctx.sortCaps(catalogue(), 20441 * DAY + 1)[0].source_hub, first(20441), 'the same all day');
});

test('a seller with deliveries in the last 30 days opens the round', () => {
  const ctx = load(OWN);
  const caps = catalogue();
  caps.find(c => c.source_hub === MACHINA && c.capability_id === 'mach402_05').deliveries_30d = 3;
  for (const day of [20441, 20442]) {
    const list = ctx.sortCaps(caps.slice(), day * DAY);
    assert.equal(list[0].source_hub, MACHINA);
    assert.equal(list[0].capability_id, 'mach402_05', 'its offer with deliveries first');
  }
});

test('a host covers its subdomains but not a look-alike name', () => {
  const ctx = load(['modelmarket.dev']);
  const list = ctx.sortCaps([
    { capability_id: 'a', source_hub: 'https://iot.modelmarket.dev' },
    { capability_id: 'b', source_hub: 'https://evilmodelmarket.dev' },
    { capability_id: 'c', source_hub: 'https://modelmarket.dev/providers/symmartys' },
  ], 0);
  assert.equal(list[0].capability_id, 'b');
});

test('with no setting, every peer is alike and only the hub\'s local offers go last', () => {
  const ctx = load(null);
  const list = ctx.sortCaps(catalogue(), 20441 * DAY);
  assert.equal(list[list.length - 1].source_hub, 'local');
  const head = list.slice(0, 5).map(c => c.source_hub);
  assert.equal(new Set(head).size, 5, 'one offer from each of the five peers in the first round');
});

test('the order is complete and keeps every offer once', () => {
  const ctx = load(OWN);
  const caps = catalogue();
  const list = ctx.sortCaps(caps.slice(), 20441 * DAY);
  const key = c => `${c.source_hub}\t${c.capability_id}`;
  assert.deepEqual(list.map(key).sort(), caps.map(key).sort());
});
