const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const page = fs.readFileSync(path.join(__dirname, '..', 'terminal-home.html'), 'utf8');
const ui = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'hub-ui-i18n.json'))).ui;
function section(start, end) {
  const from = page.indexOf(start), to = page.indexOf(end, from);
  assert.ok(from >= 0 && to > from);
  return page.slice(from, to);
}
function fixture() {
  const listeners = {};
  const directory = {hidden: true};
  const cards = {innerHTML: ''};
  const quoteRegions = [{innerHTML: ''}, {innerHTML: ''}];
  const requests = [];
  const ctx = {
    URL, Date, lang: 'en', HUB: 'https://hub.example',
    catMode: null, capsCache: [], capsHasMore: false, capsLoadingMore: false, capsTotal: 0,
    catFind: {value: ''}, catMeta: {textContent: ''}, catBody: {innerHTML: ''}, capI18n: null, hubLang: 'en',
    input: {value: 'weather'},
    drop: {innerHTML: '', classList: {add() {}}},
    form: {addEventListener(name, callback) { listeners[name] = callback; }},
    t(key, vars, fallback) {
      let value = ui[ctx.lang][key] || fallback || key;
      for (const [name, term] of Object.entries(vars || {})) value = value.replace(`{${name}}`, String(term));
      return value;
    },
    hostOf: u => u === 'local' ? '' : new URL(u).host,
    descForSearch: c => c.description || '',
    capabilityPrice: c => String(c.price_per_call_usd),
    accessMode: c => c.access_mode || 'public',
    usd: n => '$' + n,
    fetch: async () => ({json: async () => ctx.response}),
    fetchJson: async url => { requests.push(url); return ctx.response; },
    document: {
      getElementById(id) { return ctx.hasDirectory && (id === 'external-directory' ? directory : cards); },
      querySelectorAll(selector) { return selector === '[data-tutu-quote]' ? quoteRegions : []; },
      // loadAtliQuote() (the Atli eSIM price, 2026-11-29) asks for its price slot after a
      // search; these pages have none, so it returns without fetching.
      querySelector() { return null; },
    },
  };
  vm.createContext(ctx);
  vm.runInContext(section('  function esc(', '\n  function visitorId('), ctx);
  vm.runInContext(section('  let searchMatches = []', '\n  function showInvoke('), ctx);
  vm.runInContext(section('  function capHaystack(', '\n  async function openCatalogue('), ctx);
  vm.runInContext(section("  form.addEventListener('submit',", "\n  document.querySelectorAll('.intent-example')"), ctx);
  return {
    ctx,
    render(matches, observed) { ctx.renderSearchResults(matches, {}, observed); return ctx.drop.innerHTML; },
    async search(response) { ctx.response = response; await listeners.submit({preventDefault() {}}); return ctx.drop.innerHTML; },
    async directory(external, hasDirectory = true) {
      ctx.hasDirectory = hasDirectory;
      ctx.response = {external};
      await ctx.loadExternalDirectory();
      return {hidden: directory.hidden, html: cards.innerHTML, requests};
    },
    quote(response) {
      ctx.response = response;
      return ctx.loadTutuQuote();
    },
    quoteRegions,
    requests,
    matches() { return vm.runInContext('searchMatches', ctx); },
    filterCatalogue(query) {
      ctx.catFind.value = query;
      ctx.paintCaps();
      return ctx.catBody.innerHTML;
    },
    relanguage(lang) {
      ctx.lang = lang;
      vm.runInContext('renderSearchResults(searchMatches, searchMetaState, searchObserved, searchExternal)', ctx);
      return ctx.drop.innerHTML;
    },
  };
}
const quote = {
  seller: 'https://seller.example', seller_name: 'Weather seller',
  url: 'https://seller.example/weather', method: 'POST', description: 'Weather',
  price_usd: 0.003, pay_to: '0x123', network: 'eip155:8453',
  observed_by: 'https://hub.example', observed_at: '2026-10-31T10:00:00Z',
};
const catalog = {name: 'Weather catalog', source_hub: 'https://catalog.example', description: 'weather'};
const externalDefaults = {payment_protocol: 'x402', payment_networks: ['base'], asset: 'USDC',
  published_price_usd: 0.01, price_basis: 'per_request', payment_recipient: 'provider', hub_invoke: false};
// CoinMarketCap left the directory on 2026-11-22; a row for it from any server must not render.
const removed = {...externalDefaults, id: 'coinmarketcap', name: 'CoinMarketCap', description: 'Market quotes',
  documentation_url: 'https://coinmarketcap.com/api/documentation/ai-agent-hub/x402',
  endpoint: 'https://pro-api.coinmarketcap.com/x402/v3/cryptocurrency/quotes/latest'};
const tavily = {...externalDefaults, id: 'tavily', name: 'Tavily', description: 'Web search',
  documentation_url: 'https://docs.tavily.com/documentation/machine-payments/x402', endpoint: 'https://x402.tavily.com/search'};
const laso = {...externalDefaults, id: 'laso', name: 'Laso', description: 'Prepaid cards',
  documentation_url: 'https://docs.laso.finance/guides/usa-prepaid-card', endpoint: 'https://laso.finance/get-card',
  payment_networks: ['base', 'solana'], price_basis: 'minimum_load', published_price_usd: 5};
const tutu = {
  id: 'tutu-esim', name: 'Tutu eSIM', description: 'Japan travel eSIM',
  documentation_url: 'https://tutuesim.com/en/mcp/', payment_protocol: 'checkout',
  price_basis: 'per_plan', payment_recipient: 'provider', hub_invoke: false,
  quote_url: '/ai-market/v2/external-services/tutu-esim/quote',
};
const tutuQuote = {
  seller: 'Tutu eSIM', plan_id: 'JP-1-7', country: 'JP', data_gb: 1, validity_days: 7,
  price: '3.49', currency: 'USD', fetched_at: '2026-11-24T14:15:00Z',
  checkout_url: 'https://tutuesim.com/en/esim/japan/?plan=JP-1-7&src=aimarket',
};

test('direct checkout offers appear before callable catalogue matches', async () => {
  const f = fixture();
  const html = await f.search({matches: [catalog], external: [tutu]});
  assert.ok(html.indexOf('Tutu eSIM') >= 0);
  assert.ok(html.indexOf('Tutu eSIM') < html.indexOf(ui.en.search_catalogue));
});

test('the capabilities filter also finds direct checkout offers', async () => {
  const f = fixture();
  await f.directory([tutu, laso]);
  const html = f.filterCatalogue('Japan eSIM');
  assert.match(html, /Tutu eSIM/);
  assert.ok(html.includes(ui.en.external_tutu_quote));
  assert.ok(!html.includes(ui.en.no_caps_filter));
  assert.equal(f.ctx.catMeta.textContent, '');
  assert.doesNotMatch(f.filterCatalogue('weather'), /Tutu eSIM/);
  assert.doesNotMatch(f.filterCatalogue(''), /Tutu eSIM/);
});

test('observed-only search is a result, never a sandbox invocation', async () => {
  const f = fixture();
  const html = await f.search({matches: [], observed: [quote]});
  assert.match(html, /Observed offers/);
  assert.doesNotMatch(html, /data-idx|click to try free/);
  assert.ok(!html.includes(ui.en.no_matches));
  assert.ok(!html.includes(ui.en.search_exact_fallback));
  assert.equal(f.matches().length, 0);
  assert.match(html, /href="https:\/\/seller.example\/weather"/);
  assert.match(html, /noopener noreferrer/);
  assert.match(html, /Seller did not sign this listing/);
  assert.match(html, /2026-10-31 10:00:00 UTC/);
});

test('catalog indexes remain correct with filtered and observed results', () => {
  const f = fixture();
  const html = f.render([{...catalog, access_mode: 'operator_gated'}, catalog], [quote]);
  assert.equal(f.matches().length, 1);
  assert.match(html, /data-idx="0"/);
  assert.doesNotMatch(html, /data-idx="1"/);
  assert.ok(html.indexOf('Catalogue offers') < html.indexOf('Observed offers'));
});

test('only recorded catalogue verification produces a signed badge', () => {
  const f = fixture();
  let html = f.render([{...catalog, provider_pubkey: 'key', trust_score: 1}], []);
  assert.match(html, /verification not recorded/);
  assert.ok(!html.includes(ui.en.evidence_signed));
  html = f.render([{...catalog, evidence: {
    kind: 'signed_catalogue', scope: 'catalogue', signer: 'https://catalog.example',
    signer_public_key: 'a-public-key-from-the-verification', checked_at: '2026-10-30T09:00:00Z',
    checked_by: 'https://hub.example',
  }}], []);
  assert.ok(html.includes(ui.en.evidence_signed));
  assert.match(html, /https:\/\/catalog.example/);
  assert.match(html, /2026-10-30 09:00:00 UTC/);
  assert.match(html, /title="a-public-key-from-the-verification"/);
});

test('observed offers cannot promote their own metadata into a signed badge', () => {
  const f = fixture();
  const html = f.render([], [{...quote, evidence: {kind: 'signed_catalogue', scope: 'catalogue', signer_public_key: 'key', signer: 'x', checked_at: quote.observed_at}}]);
  assert.ok(!html.includes(ui.en.evidence_signed));
});

test('seller text is escaped and unsafe endpoint links are omitted', () => {
  const f = fixture();
  for (const url of ['javascript:alert(1)', 'https://other.example/pay', 'https://name:password@seller.example/pay']) {
    const html = f.render([], [{...quote, url, seller_name: '<img src=x onerror=alert(1)>', observed_by: '<script>alert(1)</script>'}]);
    assert.doesNotMatch(html, /<script>|<img|class="search-seller-link"/);
    assert.match(html, /&lt;img/);
  }
});

test('language changes preserve observed-only results in all five languages', () => {
  const f = fixture(); f.render([], [quote]);
  for (const lang of Object.keys(ui)) {
    const html = f.relanguage(lang);
    assert.ok(html.includes(ui[lang].search_observed));
    assert.ok(html.includes(ui[lang].evidence_unsigned));
    assert.ok(html.includes('https://seller.example/weather'));
  }
});

test('empty search resets prior results and missing timestamps stay unknown', async () => {
  const f = fixture();
  const html = f.render([{...catalog, source_hub: 'local'}], [{...quote, observed_at: '<script>'}]);
  assert.ok(html.includes(ui.en.evidence_local));
  assert.ok(html.includes(ui.en.evidence_unknown));
  assert.doesNotMatch(html, /datetime="undefined|<script>/);
  const empty = await f.search({matches: [], observed: []});
  assert.ok(empty.includes(ui.en.no_matches));
  assert.equal(f.matches().length, 0);
});

test('external-only search links to first-party documentation without sandbox invocation', async () => {
  const f = fixture();
  const html = await f.search({matches: [], observed: [], external: [laso]});
  assert.ok(html.includes(ui.en.external_title));
  assert.match(html, /5 USDC minimum load · x402 · Base · Solana/);
  assert.match(html, /href="https:\/\/docs.laso.finance\/guides\/usa-prepaid-card"/);
  assert.doesNotMatch(html, /get-card|data-idx|search-readout|Observed offers/);
  assert.ok(!html.includes(ui.en.no_matches));
  assert.equal(f.matches().length, 0);
  for (const lang of Object.keys(ui)) assert.ok(f.relanguage(lang).includes(ui[lang].external_title));
  assert.ok((await f.search({matches: [], observed: [], external: []})).includes(ui.zh.no_matches));
});

test('home directory renders the listed providers only and stays absent where unsupported', async () => {
  const f = fixture();
  const hidden = await f.directory([tavily, laso], false);
  assert.equal(hidden.hidden, true);
  assert.deepEqual(hidden.requests, []);
  const result = await f.directory([removed, tavily, laso]);
  assert.equal(result.hidden, false);
  assert.deepEqual(result.requests, ['https://hub.example/ai-market/v2/external-services']);
  assert.equal((result.html.match(/class="external-service"/g) || []).length, 2);
  for (const provider of [tavily, laso]) assert.ok(result.html.includes(provider.documentation_url));
  assert.match(result.html, /href="https:\/\/docs.tavily.com\/documentation\/machine-payments\/x402"\s+target="_blank" rel="noopener noreferrer" title="Provider documentation">Tavily<\/a>/);
  assert.doesNotMatch(result.html, /coinmarketcap|CoinMarketCap/i);
  assert.doesNotMatch(result.html, /x402.tavily.com|laso.finance\/get-card/);
  const empty = await f.directory([]);
  assert.equal(empty.hidden, true);
});

test('Agent402 PDF Info appears in the directory and search with the provider link and test quote', async () => {
  const pdfInfo = {
    id: 'agent402-pdf-info', name: 'PDF Info by Agent402',
    description: 'The test quote was 0.001 USDC on Base. Check the live quote before paying.',
    documentation_url: 'https://agent402.tools/tools/pdf-info', endpoint: 'https://agent402.tools/api/pdf-info',
    method: 'POST', payment_protocol: 'x402', asset: 'USDC', price_basis: 'test_quote',
    payment_recipient: 'provider', hub_invoke: false,
  };
  const f = fixture();
  for (const html of [(await f.directory([pdfInfo])).html, await f.search({external: [pdfInfo]})]) {
    assert.ok(html.includes(pdfInfo.name) && html.includes(pdfInfo.description));
    assert.ok(html.includes(`href="${pdfInfo.documentation_url}"`));
    assert.doesNotMatch(html, /per request|data-idx|undefined/);
  }
  assert.equal((await f.directory([{...pdfInfo, documentation_url: 'https://example.com/'}])).hidden, true);
});

test('Speech is Cheap transcription appears in the directory and search with its documentation link', async () => {
  const sic = {
    id: 'speech-is-cheap-transcription', name: 'Transcription by Speech is Cheap',
    description: 'Transcribe a recorded audio or video file at a public URL, in 100 languages.',
    documentation_url: 'https://docs.speechischeap.com/x402-v2.md', endpoint: 'https://api.speechischeap.com/v2/x402/jobs/',
    method: 'POST', payment_protocol: 'x402', asset: 'USDC', price_basis: 'test_quote',
    payment_recipient: 'provider', hub_invoke: false,
  };
  const f = fixture();
  for (const html of [(await f.directory([sic])).html, await f.search({external: [sic]})]) {
    assert.ok(html.includes(sic.name) && html.includes(sic.description));
    assert.ok(html.includes(`href="${sic.documentation_url}"`));
    assert.doesNotMatch(html, /per request|data-idx|undefined/);
  }
  assert.equal((await f.directory([{...sic, endpoint: 'https://example.com/'}])).hidden, true);
});

test('Ni Biashara carrier check appears in the directory and search with its catalog link and price', async () => {
  const nb = {
    id: 'nibiashara-carrier-check', name: 'US carrier check by Ni Biashara',
    description: 'Live federal FMCSA record of a US motor carrier by USDOT or MC number.',
    documentation_url: 'https://agents.nibiashara.biz/catalog',
    endpoint: 'https://agents.nibiashara.biz/shelf/carrier-authority-check-03', method: 'GET',
    payment_networks: ['base'], payment_protocol: 'x402', asset: 'USDC', published_price_usd: 0.03,
    price_basis: 'per_request', payment_recipient: 'provider', hub_invoke: false,
  };
  const f = fixture();
  for (const html of [(await f.directory([nb])).html, await f.search({external: [nb]})]) {
    assert.ok(html.includes(nb.name) && html.includes(nb.description));
    assert.ok(html.includes(`href="${nb.documentation_url}"`));
    assert.doesNotMatch(html, /data-idx|undefined/);
  }
  assert.equal((await f.directory([{...nb, endpoint: 'https://example.com/'}])).hidden, true);
  assert.equal((await f.directory([{...nb, method: 'POST'}])).hidden, true);
});

test('Tutu quote is fetched on demand for both cards and links to attributed merchant checkout', async () => {
  const f = fixture();
  const directory = await f.directory([tutu]);
  assert.equal(directory.hidden, false);
  for (const html of [directory.html, await f.search({external: [tutu]})]) {
    assert.ok(html.includes('Tutu eSIM'));
    assert.ok(html.includes(ui.en.external_tutu_quote));
    assert.doesNotMatch(html, /src=aimarket|data-idx|3\.49|x402/);
  }
  assert.deepEqual(f.requests, ['https://hub.example/ai-market/v2/external-services']);
  const loading = f.quote(tutuQuote);
  assert.ok(f.quoteRegions.every(r => r.innerHTML.includes(ui.en.external_tutu_loading)));
  await loading;
  assert.equal(f.requests.at(-1), 'https://hub.example' + tutu.quote_url);
  assert.ok(f.quoteRegions.every(r => r.innerHTML.includes('3.49 USD per plan')));
  for (const lang of Object.keys(ui)) {
    const html = f.relanguage(lang);
    assert.ok(html.includes(ui[lang].external_tutu_checkout));
    assert.ok(html.includes(ui[lang].external_tutu_refresh));
    assert.match(html, /href="https:\/\/tutuesim.com\/en\/esim\/japan\/\?plan=JP-1-7&amp;src=aimarket"/);
    assert.doesNotMatch(html, /data-idx|x402/);
  }
});

test('Tutu accepts the hub reference only when the quote and URL agree', async () => {
  const f = fixture();
  await f.search({external: [tutu]});
  const quote_id = 'abcd1234abcd1234';
  const checkout_url = tutuQuote.checkout_url + '&mmq=' + quote_id;
  await f.quote({...tutuQuote, quote_id, checkout_url});
  assert.ok(f.quoteRegions.every(r => r.innerHTML.includes('&amp;mmq=' + quote_id)));
  for (const response of [
    {...tutuQuote, quote_id}, {...tutuQuote, checkout_url},
    {...tutuQuote, checkout_url, quote_id: 'abcd1234abcd1235'},
    {...tutuQuote, checkout_url: checkout_url + '&mmq=' + quote_id, quote_id},
    {...tutuQuote, checkout_url: tutuQuote.checkout_url + '&mmq=bad', quote_id: 'bad'},
  ]) {
    await f.quote(response);
    assert.ok(f.quoteRegions.every(r => !r.innerHTML.includes('href=')));
  }
});

test('Tutu hides failed or mismatched quotes and rejects untrusted quote and checkout URLs', async () => {
  const f = fixture();
  const wrongEndpoint = await f.search({external: [{...tutu, quote_url: 'https://example.com/quote'}]});
  assert.ok(wrongEndpoint.includes(ui.en.no_matches));
  await f.search({external: [tutu]});
  for (const response of [
    null,
    {...tutuQuote, plan_id: 'JP-3-15'},
    {...tutuQuote, currency: 'EUR'},
    {...tutuQuote, checkout_url: 'https://tutuesim.com.evil.test/en/esim/japan/?plan=JP-1-7&src=aimarket'},
    {...tutuQuote, checkout_url: 'https://tutuesim.com/en/esim/japan/?plan=JP-1-7&src=mcp'},
  ]) {
    await f.quote(response);
    assert.ok(f.quoteRegions.every(r => r.innerHTML.includes(ui.en.external_tutu_unavailable)));
    assert.ok(f.quoteRegions.every(r => !r.innerHTML.includes('href=')));
  }
});

test('external entries never change callable catalogue indexes or accept unsafe documentation links', async () => {
  const f = fixture();
  const html = await f.search({matches: [catalog], observed: [quote], external: [
    {...tavily, name: '<img src=x>', documentation_url: 'javascript:alert(1)'},
    {...tavily, documentation_url: tavily.endpoint}, {...laso, hub_invoke: true},
    {...tavily, name: '<script>Tavily</script>'}, removed,
  ]});
  assert.equal(f.matches().length, 1);
  assert.equal((html.match(/data-idx=/g) || []).length, 1);
  assert.equal((html.match(/class="external-service"/g) || []).length, 1);
  assert.match(html, /&lt;script&gt;Tavily&lt;\/script&gt;/);
  assert.doesNotMatch(html, /coinmarketcap/i);
  assert.doesNotMatch(html, /javascript:|<script>|<img|x402.tavily.com/);
});
