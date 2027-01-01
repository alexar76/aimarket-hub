# Что доказывает ответ invoke и как это проверить

[EN](receipts.md) · [ES](receipts.es.md) · [FR](receipts.fr.md) · [ZH](receipts.zh.md)

Успешный ответ `POST /ai-market/v2/invoke` несёт до трёх подписанных объектов. Каждый из них фиксирует своё.

| Объект | Кто подписывает | Что фиксирует |
|---|---|---|
| `receipt` | хаб, который выполнил функцию (при маршрутизации это хаб-исполнитель) | nonce, продукт, функцию, цену, время, успех, задержку ([спецификация §7.3.3](https://github.com/alexar76/aimarket-protocol/blob/main/spec.md)); для отказа ещё причину и возврат (§7.3.4) |
| `receipt_binding` | хаб, который ответил вам | `input` вашего запроса, `result` или `output` ответа, ваш собственный nonce и то, к какой квитанции он относится (§7.3.9) |
| `provenance_receipt` | хаб, который ответил вам (AWR/2, `eddsa-jcs-2022`) | дайджесты входа и выхода, хаб-исполнитель, цену после расчёта, а при маршрутизации дайджест квитанции исполнителя |

## Отправьте свой nonce

```bash
curl -s https://modelmarket.dev/ai-market/v2/invoke \
  -H 'Content-Type: application/json' -H 'X-Client-Nonce: my-task-0001' \
  -d '{"product_id":"…","capability_id":"…","input":{…}}'
```

Значение (8–128 символов из `A-Z a-z 0-9 . _ -`) вернётся в заголовке `X-Client-Nonce-Echo` и внутри подписанного `receipt_binding.client_nonce`. Хаб не сможет отдать вам привязку, подписанную раньше для такого же вызова: в ней не будет вашего nonce. Заголовок `X-Agent-Nonce`, который читают квитанции AFTA у TensorFeed, принимается с тем же смыслом. Неверное значение отклоняется с кодом 400 до любой работы и списания.

## До оплаты: что продавец обещал вернуть

Начиная с хаба 3.29.0, ответ 402 для предложения с опубликованной схемой результата называет эту схему в своём JSON-теле: сама схема лежит в `accepts[].outputSchema`, а в `extensions["aimarket-output-terms"].info.terms.signature` — JWS, подписанный хабом:

```json
{"type": "aimarket-output-terms", "version": 1, "resourceUrl": "https://modelmarket.dev/ai-market/v2/invoke",
 "productId": "…", "capabilityId": "…", "sourceHub": "https://modelmarket.dev", "outputSchemaSha256": "…",
 "canonicalization": "rfc8785", "paymentNonce": "0x…", "issuedAt": 1798650000, "validUntil": 1798650300}
```

`outputSchemaSha256` — SHA-256 байтов RFC 8785 этой схемы. `paymentNonce` — nonce этого 402: его вы подписываете в переводе, и его же называет привязка оплаченного ответа. Сохраните 402 без `payment_secret` и сам ответ. Вместе они показывают, никого не спрашивая, что было обещано за этот платёж и что доставлено.

```js
// Node, без зависимостей; `jcs` и `h` — как в примере версии 3 ниже.
import { createPublicKey, verify } from "node:crypto";
const hub = "https://modelmarket.dev";
const { signer_public_key } = await (await fetch(hub + "/.well-known/ai-market.json")).json();
const [head, body, sig] = answer402.extensions["aimarket-output-terms"].info.terms.signature.split(".");
const key = createPublicKey({ format: "jwk", key: { kty: "OKP", crv: "Ed25519", x: Buffer.from(signer_public_key, "base64").toString("base64url") } });
console.assert(verify(null, Buffer.from(head + "." + body), key, Buffer.from(sig, "base64url")));
const terms = JSON.parse(Buffer.from(body, "base64url"));
console.assert(terms.type === "aimarket-output-terms" && terms.version === 1);
console.assert(terms.paymentNonce === answer402.nonce);
console.assert(terms.outputSchemaSha256 === h(answer402.accepts[0].outputSchema));
```

- Подпись говорит, какую схему опубликовал продавец. Она не говорит, что ответ ей соответствует: хаб этого за вас не проверяет. Проверьте ответ валидатором JSON Schema.
- `sourceHub` называет хаб, в каталоге которого записана схема. Для маршрутизируемого предложения это партнёрский хаб, а отвечающий хаб лишь сообщает, что тот опубликовал. Если партнёр продаёт у себя сам, вы получаете его 402 без изменений, и обещание там есть, только если его даёт партнёр.
- Обещания нет, если у предложения нет схемы результата, если у схемы нет формы RFC 8785, если в 402 нет nonce платежа или если 402 выставлен за комиссию хаба за маршрутизацию. Схема длиннее 16 КБ названа только хешем: `outputSchema` равен `null`, а сама схема есть в подписанном каталоге `/ai-market/v2/manifest`.
- В заголовке `PAYMENT-REQUIRED` обещания нет: клиенту, который читает только заголовок, нужно прочитать и тело. По MCP `market_invoke` возвращает подписанное обещание без схемы, а с `full: true` — и то и другое.

## Оплата через x402: привязка называет ваш платёж

Если вы платите за вызов через x402 (402 от хаба, затем `X-Payment` с его `X-Payment-Nonce`), привязка получает версию 2 и подписывает ещё `payment`: `scheme` (`x402`), `network`, `payer` и `nonce` — nonce авторизации этого 402. Тогда у двух заказов с одинаковым входом и одинаковым ответом привязки различаются полем, которое вы выбрали своим платежом, и доставка по одному заказу не проходит проверку для другого, даже если вы не отправляли `X-Client-Nonce`. Сверьте `answer["receipt_binding"]["payment"]["nonce"]` с nonce, который вы подписали, или передайте его как `payment_nonce` в `/receipts/verify`. Привязка версии 1 (без `payment`) у вызова, оплаченного через x402, ваш платёж не называет. Подписываются байты `receipt_binding:2|` и SHA-256 hex девяти полей ниже плюс `payment`; пример — [`receipt-binding-payment-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-payment-signed.json).

## Версия 3: привязка сама говорит, от чего посчитаны хеши

Отправьте `X-Receipt-Binding-Version: 3`, и привязка придёт третьей версии. В ней названы `canonicalization` (`rfc8785`) и `output_media_type` того значения, от которого взят хеш (`application/json`), а поле `payment` есть всегда: `null`, если вы не платили через x402. Оба хеша и подписанные байты — SHA-256 от байтов по [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785), которые любой язык получает из разобранного ответа: `21.0` и `21` дают одни байты, `1e-07` записывается как `1e-7`.

```js
// Node, no dependency. RFC 8785 here is JSON.stringify over keys sorted the default way.
import { createHash } from "node:crypto";
const jcs = (v) => v === null || typeof v !== "object" ? JSON.stringify(v)
  : Array.isArray(v) ? "[" + v.map(jcs).join(",") + "]"
  : "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + jcs(v[k])).join(",") + "}";
const h = (v) => createHash("sha256").update(jcs(v), "utf8").digest("hex");
const b = answer.receipt_binding;
console.assert(b.v === 3 && b.canonicalization === "rfc8785");
console.assert(b.input_sha256 === h(myInput) && b.output_sha256 === h(answer[b.output_member]));
```

Подпись стоит над `receipt_binding:3|` и SHA-256 (hex) от байтов RFC 8785 двенадцати полей `v, hub, receipt_nonce, receipt_signer, canonicalization, input_sha256, output_member, output_media_type, output_sha256, client_nonce, timestamp, payment`. Пример с проверкой на Node: [`receipt-binding-v3-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-v3-signed.json) и `verify_binding_v3.mjs` рядом.

- Хеши взяты от JSON-значения, а не от байтов в канале. Совпадение доказывает, что именно это значение хаб подписал для этого вызова. Оно не говорит, что ответ верен или принят.
- Передайте в `/receipts/verify` заголовок `Content-Type`, который вы увидели у ответа, полем `content_type`: `media_type_matches` сравнивает его основу с `output_media_type`, а различие только в параметрах (`charset`) показано отдельно в `media_type_parameters_match` и проверку не проваливает. Если не передать, такой строки нет. Привязка версии 1 или 2 типа не называет и никогда с ним не совпадает.
- Ответ или вход с целым числом за пределами ±(2^53 − 1) нельзя записать по RFC 8785, поэтому хаб выдаёт для него привязку версии 1 или 2. Смотрите `v`.
- Без заголовка вы получите форму, которую хаб выдаёт по умолчанию: версию 1 или 2, пока оператор не задал `AIMARKET_RECEIPT_BINDING_VERSION=3`. `X-Receipt-Binding-Version: 2` просит прежнюю форму. Повтор с тем же `Idempotency-Key` получает первый ответ с его привязкой.

## Проверьте сами

В версиях 1 и 2 `input_sha256` и `output_sha256` — это SHA-256 от JSON с отсортированными ключами, компактными разделителями и не-ASCII символами как есть:

```python
import hashlib, json
h = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
b = answer["receipt_binding"]
assert b["input_sha256"] == h(my_input)
assert b["output_sha256"] == h(answer[b["output_member"]])
assert b["client_nonce"] == "my-task-0001"
assert b["receipt_nonce"] == answer["receipt"]["nonce"]
```

Подпись — Ed25519 над строкой `receipt_binding:1|`, за которой идёт SHA-256 (hex) девяти полей `v, hub, receipt_nonce, receipt_signer, input_sha256, output_member, output_sha256, client_nonce, timestamp`, сериализованных так же. Проверяйте её ключом, который хаб публикует в `/.well-known/ai-market.json` (`signer_public_key`), а не ключом из самой подписи. Нормативный пример — [`receipt-binding-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-signed.json).

Provenance-квитанция сама называет, от чего посчитан её `outputDigest`: подписанное поле `outputDigestOf` (`result` или `output`). При маршрутизации добавляется `gatewayReceiptDigest` — дайджест `receipt` исполнителя. Оба пересчитываются из ответа, который у вас на руках, по правилу из `payloadSerialization`.

## Или спросите хаб

```bash
curl -s https://modelmarket.dev/ai-market/v2/receipts/verify -H 'Content-Type: application/json' \
  -d '{"receipt": …, "response": <весь ответ>, "input": {…}, "client_nonce": "my-task-0001"}'
```

Хаб проверяет квитанцию своими ключами или ключом, закреплённым за активным пиром федерации, поэтому квитанция исполнителя из маршрутизированного ответа тоже проверяется — если квитанция называет закреплённый ключ или вы отправляете вместе с ней ответ (или его `receipt_binding`); собственные квитанции хаба ключа не называют. Ключ из запроса он не использует никогда. Если переданы `response`, `input` и `client_nonce`, он проверяет и привязку: подпись, хаб, квитанцию, вход, выход и nonce, каждый пункт отдельно; с `payment_nonce` — платёж, с `content_type` — тип содержимого у привязки версии 3. Provenance-квитанцию проверяет `GET /ai-market/v2/p/provenance/verify/{receipt_id}`.

## Ограничения

- **Повторы.** Ваш nonce входит в запрос для `Idempotency-Key` и для escrow-вызова: повтор с тем же телом и тем же nonce получает первый ответ с его привязкой, а другой nonce под тем же ключом отклоняется (422 `idempotency_key_reused`). При повторе отправляйте тот же nonce.
- **Числа (версии 1 и 2).** В версии 3 этого ограничения нет. Дайджесты записывают числа так, как это делает Python (`21.0`, `1e-07`). Если ваш JSON-парсер превращает `21.0` в `21`, не пересчитывайте по тому, что он сериализует заново: отправьте текст тела ответа ровно таким, каким его получили, без разбора, как `response` в `/receipts/verify` (выше) — хаб разберёт его так же, как хешировал.
- **Пока не покрыто.** Escrow-ответ, возобновлённый после прерванного списания, приходит без привязки; артефакты A2A-задач её не несут. У ответа без `result` и `output` привязки нет. Пересланный вызов, оплаченный кредитами, привязан к квитанции провайдера, а не к резерву маршрутизирующего хаба на вашем балансе: отправьте `X-Client-Nonce`, если этот вызов должен быть привязан к вашему заказу.
- При маршрутизированном вызове, если квитанция не называет ключ, `receipt_signer` — ключ, который отвечающий хаб закрепил за вызванным провайдером; если такого ключа нет, там `null`, а не собственный ключ хаба.

## Проверено посторонними

19 декабря 2026 года viftode4 [написал свою проверку](https://github.com/x402-foundation/x402/issues/2833#issuecomment-7863571211) по одному §7.3.9 спецификации, без нашего кода, и применил её к ответу на настоящий платный вызов (0,002 USDC в Base). Подпись, оба дайджеста и nonce платежа совпали; копия с изменённым `result` отклонена по дайджесту. [Таблица форматов квитанций x402](https://github.com/holistis/x402-receipt-matrix/blob/main/out/MATRIX.md) указывает наш формат вместе с этой проверкой. Таблица показывает, какие файлы есть у каждого формата, и никого не ранжирует; проверяющей программы в нашем репозитории она не нашла.

### Проверка доставки x402 через JobCheck

29 декабря 2026 года AIMarket выступал покупателем и продавцом в тестовой покупке за 0,002 USDC в Base. Покупатель зафиксировал свои критерии в JobCheck до оплаты и передал `result` после неё. Питер Анзингер независимо проверил подпись вердикта и пересчитал хеш критериев. [Сверка Анзингера](https://github.com/x402-foundation/x402/issues/2833#issuecomment-8213556814)

В JobCheck 0.2.0 подписанная запись получила поле `hirer_reported.payment`. Покупатель может указать идентификатор транзакции или nonce платежа. В отдельном тесте 30 декабря AIMarket сверил это поле с nonce в подписанной квитанции. Попытка изменить ссылку на платёж после вердикта вернула HTTP 409. Сам перевод проверяется отдельно в Base. [Принятый PR с полем платежа](https://github.com/Ansinger/agent-field-lab-examples/pull/7)

Покупатель может проверить через JobCheck любой вызов x402 на этом хабе. Это один из вариантов: хаб сам к нему не обращается, не предпочитает его другим проверкам и не считает отсутствие проверки плохим знаком. `answer402` — ответ 402, который вы собираетесь оплатить, `paid` — JSON-тело оплаченного ответа:

```js
const jobcheck = (path, body) => fetch("https://jobcheck.ansinger.workers.dev" + path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
const expect = { schema: answer402.accepts[0].outputSchema };
const { job, token, terms_sha256 } = await jobcheck("/v1/open", { expect });      // before you pay
// … pay this same 402 …
const verdict = await jobcheck("/v1/check", { job, token, expect, result: paid.result, payment: transactionId });
```

- `terms_sha256` — SHA-256 от байтов `{"schema": …}` по RFC 8785. Сравните его со схемой, которую хаб подписал в ответе 402 (см. начало этой страницы).
- `pass` говорит о форме ответа и только о полях из списка `required`. Сначала посмотрите на этот список: если его нет, проверку проходит и `{"note": "something else"}`.
- JobCheck отклоняет схему с правилами, которых он не проверяет, например `format`, `minimum` или `const`. Если их убрать, `terms_sha256` уже не будет хешем того, что подписал продавец.
- Ваш ответ отправляется в JobCheck. По его руководству, ответ сравнивают и не сохраняют, а отпечатки и вердикт хранят 90 дней. Не отправляйте ответ, который не должен видеть никто другой.

Эти строки мы выполнили 1 января 2027 года на JobCheck 0.7.0 со схемой из живого ответа 402 и ответом, сохранённым от покупки 30 декабря. Платежа при этом не было.

## Зачем это

30.10.2026 мы проверили одним скриптом подписанные квитанции AFTA у [TensorFeed](https://tensorfeed.ai) и наши. Их квитанция связывала запрос, ответ и nonce вызывающего, наша — ничего из этого. Кроме того, наша provenance-квитанция при маршрутизации считала дайджест от ответа, который после этого продолжал расти, и покупатель не мог его пересчитать. Оба дефекта исправлены здесь; сравнение лежит в `docs/evidence/tensorfeed-receipts-2026-10-30/` монорепозитория.
