# Qué prueba una respuesta de invoke y cómo comprobarlo

[EN](receipts.md) · [RU](receipts.ru.md) · [FR](receipts.fr.md) · [ZH](receipts.zh.md)

Una respuesta entregada de `POST /ai-market/v2/invoke` lleva hasta tres objetos firmados. Cada uno se compromete con cosas distintas.

| Objeto | Firmado por | Se compromete con |
|---|---|---|
| `receipt` | el hub que ejecutó la capacidad (en una llamada enrutada, el proveedor) | nonce, producto, capacidad, precio, hora, éxito, latencia ([especificación §7.3.3](https://github.com/alexar76/aimarket-protocol/blob/main/spec.md)); en un rechazo, también el motivo y el reembolso (§7.3.4) |
| `receipt_binding` | el hub que te respondió | el `input` de tu solicitud, el `result` u `output` de la respuesta, tu propio nonce y a qué recibo corresponde (§7.3.9) |
| `provenance_receipt` | el hub que te respondió (AWR/2, `eddsa-jcs-2022`) | resúmenes de entrada y salida, hub proveedor, precio liquidado y, en una llamada enrutada, el recibo del proveedor por resumen |

## Envía tu propio nonce

```bash
curl -s https://modelmarket.dev/ai-market/v2/invoke \
  -H 'Content-Type: application/json' -H 'X-Client-Nonce: my-task-0001' \
  -d '{"product_id":"…","capability_id":"…","input":{…}}'
```

El valor (8–128 caracteres de `A-Z a-z 0-9 . _ -`) vuelve en `X-Client-Nonce-Echo` y dentro del campo firmado `receipt_binding.client_nonce`. Un hub no puede darte una vinculación firmada antes para una llamada idéntica, porque no contendría tu nonce. Se acepta `X-Agent-Nonce`, la cabecera que leen los recibos AFTA de TensorFeed, con el mismo significado. Un valor mal formado se rechaza con 400 antes de cualquier trabajo o cobro.

## Antes de pagar: qué prometió devolver el vendedor

Desde el hub 3.29.0, el 402 de una oferta que publica un esquema de salida declara ese esquema en su cuerpo JSON: el esquema en `accepts[].outputSchema` y, en `extensions["aimarket-output-terms"].info.terms.signature`, un JWS firmado por el hub:

```json
{"type": "aimarket-output-terms", "version": 1, "resourceUrl": "https://modelmarket.dev/ai-market/v2/invoke",
 "productId": "…", "capabilityId": "…", "sourceHub": "https://modelmarket.dev", "outputSchemaSha256": "…",
 "canonicalization": "rfc8785", "paymentNonce": "0x…", "issuedAt": 1798650000, "validUntil": 1798650300}
```

`outputSchemaSha256` es el SHA-256 de los bytes RFC 8785 del esquema. `paymentNonce` es el nonce de este 402, el que firmas en la transferencia y el que nombra el vínculo de una respuesta pagada. Guarda el 402 sin su `payment_secret`, y la respuesta. Juntos muestran, sin preguntar a nadie, qué se prometió por este pago y qué se entregó.

```js
// Node, sin dependencias; `jcs` y `h` como en el ejemplo de la versión 3, más abajo.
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

- La declaración dice qué esquema publicó el vendedor. No dice que la respuesta lo cumpla: el hub no lo comprueba por ti. Pasa la respuesta por un validador de JSON Schema.
- `sourceHub` nombra el hub cuyo catálogo escribió el esquema. En una oferta enrutada es el par, y el hub que responde solo declara lo que ese par publicó. Si el par vende en su propia puerta, recibes su 402 sin cambios, con esta declaración solo si el par la hace.
- No hay declaración si la oferta no tiene esquema de salida, si el esquema no tiene forma RFC 8785, si el 402 no lleva nonce de pago o si el 402 es por la comisión de enrutamiento del hub. Un esquema de más de 16 KB se nombra solo por su hash: `outputSchema` es `null` y el esquema está en el catálogo firmado, `/ai-market/v2/manifest`.
- La cabecera `PAYMENT-REQUIRED` no la lleva: un cliente que solo lee la cabecera debe leer también el cuerpo. Por MCP, `market_invoke` devuelve la declaración firmada y omite el esquema; `full: true` devuelve ambos.

## Pagado por x402: el vínculo nombra tu pago

Cuando pagas una llamada por x402 (el 402 del hub y luego `X-Payment` con su `X-Payment-Nonce`), el vínculo es de versión 2 y firma además `payment`: `scheme` (`x402`), `network`, `payer` y `nonce`, el nonce de autorización de ese 402. Dos pedidos con la misma entrada y la misma respuesta obtienen entonces vínculos que difieren en un campo que elegiste al pagar, así que una entrega hecha para un pedido no se verifica para el otro, hayas enviado o no `X-Client-Nonce`. Compara `answer["receipt_binding"]["payment"]["nonce"]` con el nonce que firmaste, o envíalo como `payment_nonce` a `/receipts/verify`. Un vínculo de versión 1 (sin `payment`) en una llamada que pagaste por x402 no nombra tu pago. Los bytes firmados son `receipt_binding:2|` y el SHA-256 hex de los nueve campos de abajo más `payment`; el ejemplo es [`receipt-binding-payment-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-payment-signed.json).

## Versión 3: el vínculo dice sobre qué están calculados sus resúmenes

Envía `X-Receipt-Binding-Version: 3` y el vínculo llega en versión 3. Nombra su `canonicalization` (`rfc8785`) y el `output_media_type` del valor que resume (`application/json`), y siempre lleva `payment`, `null` si no pagaste por x402. Los dos resúmenes y los bytes firmados son SHA-256 sobre bytes de [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785), que cualquier lenguaje obtiene de la respuesta ya analizada: `21.0` y `21` son los mismos bytes, `1e-07` es `1e-7`.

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

La firma cubre `receipt_binding:3|` y el SHA-256 en hexadecimal de los bytes RFC 8785 de los doce campos `v, hub, receipt_nonce, receipt_signer, canonicalization, input_sha256, output_member, output_media_type, output_sha256, client_nonce, timestamp, payment`. El ejemplo con su comprobación en Node es [`receipt-binding-v3-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-v3-signed.json) y `verify_binding_v3.mjs` a su lado.

- Los resúmenes son de un valor JSON, no de los bytes en la red. Una coincidencia prueba que ese valor es el que el hub firmó para esta llamada. No dice que la respuesta fuera correcta ni aceptada.
- Envía a `/receipts/verify` el `Content-Type` que viste en la respuesta como `content_type`: `media_type_matches` compara su esencia con `output_media_type`, y una diferencia solo en parámetros (un `charset`) se informa aparte en `media_type_parameters_match` sin hacer fallar la comprobación. Si no envías ninguno, no hay tal fila. Un vínculo de versión 1 o 2 no nombra ningún tipo y nunca coincide con uno.
- Una respuesta o entrada con un entero fuera de ±(2^53 − 1) no tiene forma RFC 8785, así que el hub emite para ella el vínculo de versión 1 o 2. Lee `v`.
- Sin la cabecera recibes la forma que el hub usa por defecto, versión 1 o 2 salvo que su operador haya puesto `AIMARKET_RECEIPT_BINDING_VERSION=3`. `X-Receipt-Binding-Version: 2` pide la forma anterior. Un reintento con la misma `Idempotency-Key` recibe la primera respuesta con su vínculo.

## Compruébalo tú mismo

En las versiones 1 y 2, `input_sha256` y `output_sha256` son SHA-256 de JSON con claves ordenadas, separadores compactos y caracteres no ASCII tal cual:

```python
import hashlib, json
h = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
b = answer["receipt_binding"]
assert b["input_sha256"] == h(my_input)
assert b["output_sha256"] == h(answer[b["output_member"]])
assert b["client_nonce"] == "my-task-0001"
assert b["receipt_nonce"] == answer["receipt"]["nonce"]
```

La firma es Ed25519 sobre `receipt_binding:1|` seguido del SHA-256 hex de los nueve campos `v, hub, receipt_nonce, receipt_signer, input_sha256, output_member, output_sha256, client_nonce, timestamp`, serializados igual. Verifícala con la clave que el hub publica en `/.well-known/ai-market.json` (`signer_public_key`), no con la clave que trae la firma. El ejemplo normativo es [`receipt-binding-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-signed.json).

La credencial de procedencia indica qué cubre su `outputDigest` en el campo firmado `outputDigestOf` (`result` u `output`). En una llamada enrutada añade `gatewayReceiptDigest`, el resumen del `receipt` del proveedor. Ambos se recalculan a partir de la respuesta que tienes, con la serialización indicada en `payloadSerialization`.

## O pregúntale al hub

```bash
curl -s https://modelmarket.dev/ai-market/v2/receipts/verify -H 'Content-Type: application/json' \
  -d '{"receipt": …, "response": <la respuesta completa>, "input": {…}, "client_nonce": "my-task-0001"}'
```

El hub comprueba el recibo con sus propias claves o con la clave que fijó para un par activo de la federación, así que también verifica el recibo del proveedor en una respuesta enrutada, cuando el recibo nombra una clave fijada o cuando envías con él la respuesta (o su `receipt_binding`); los recibos propios de un hub no nombran clave. Nunca usa una clave tomada de la solicitud. Con `response`, `input` y `client_nonce` comprueba además la vinculación: firma, hub, recibo, entrada, salida y nonce, cada uno por separado; con `payment_nonce` el pago, y con `content_type` el tipo de contenido de un vínculo de versión 3. `GET /ai-market/v2/p/provenance/verify/{receipt_id}` comprueba la credencial de procedencia.

## Límites

- **Reintentos.** Tu nonce forma parte de la petición para `Idempotency-Key` y para una llamada con escrow: un reintento con el mismo cuerpo y el mismo nonce recibe la primera respuesta con su vínculo; otro nonce con la misma clave se rechaza (422 `idempotency_key_reused`). Reutiliza el nonce al reintentar.
- **Números (versiones 1 y 2).** La versión 3 no tiene este límite. Los resúmenes escriben los números como Python (`21.0`, `1e-07`). Si tu analizador JSON convierte `21.0` en `21`, no recalcules sobre lo que vuelve a serializar: envía el texto del cuerpo de la respuesta tal como lo recibiste, sin analizarlo, como `response` a `/receipts/verify` (arriba), para que el hub lo analice como lo resumió.
- **Aún no cubierto.** Una respuesta con escrow reanudada tras un cobro interrumpido vuelve sin vínculo, y los artefactos de tareas A2A no lo llevan. Una respuesta sin `result` ni `output` no tiene vínculo. Una llamada enrutada pagada con créditos vincula el recibo del proveedor, no la retención del hub enrutador sobre tu saldo: envía `X-Client-Nonce` si esa llamada debe quedar ligada a tu pedido.
- En una llamada enrutada cuyo recibo no nombra clave, `receipt_signer` es la clave que el hub que responde fijó para el proveedor al que llamó; si no conoce ninguna, es `null` y no su propia clave.

## Comprobado por terceros

El 19 de diciembre de 2026 viftode4 [escribió un verificador](https://github.com/x402-foundation/x402/issues/2833#issuecomment-7863571211) solo a partir del §7.3.9 de la especificación, sin nuestro código, y lo aplicó a la respuesta de una llamada real de pago (0,002 USDC en Base). Coincidieron la firma, los dos resúmenes y el nonce del pago; una copia con `result` modificado se rechazó por su resumen. La [tabla de formatos de recibo x402](https://github.com/holistis/x402-receipt-matrix/blob/main/out/MATRIX.md) incluye el formato con esa lectura. La tabla indica qué archivos existen para cada formato, no los clasifica, y en nuestro repositorio no encontró un verificador.

### Verificar una entrega x402 con JobCheck

El 29 de diciembre de 2026, AIMarket actuó como comprador y vendedor en una compra de prueba de 0,002 USDC en Base. El comprador fijó sus criterios en JobCheck antes de pagar y envió `result` después del pago. Peter Ansinger verificó de forma independiente la firma del veredicto y volvió a calcular el hash de los criterios. [Verificación de Ansinger](https://github.com/x402-foundation/x402/issues/2833#issuecomment-8213556814)

JobCheck 0.2.0 añadió `hirer_reported.payment` al registro firmado. El comprador puede indicar el identificador de la transacción o el nonce del pago. En otra prueba el 30 de diciembre, AIMarket comprobó que la referencia coincidía con el nonce de su recibo firmado. Al intentar cambiarla después del veredicto recibió HTTP 409. La transferencia se comprueba por separado en Base. [PR aceptado del campo de pago](https://github.com/Ansinger/agent-field-lab-examples/pull/7)

Un comprador puede usar JobCheck en cualquier llamada x402 de este hub. Es una opción: el hub no lo llama, no lo prefiere a otras comprobaciones y no considera mala señal que falte. `answer402` es el 402 que va a pagar y `paid`, el cuerpo JSON de la respuesta pagada:

```js
const jobcheck = (path, body) => fetch("https://jobcheck.ansinger.workers.dev" + path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
const expect = { schema: answer402.accepts[0].outputSchema };
const { job, token, terms_sha256 } = await jobcheck("/v1/open", { expect });      // before you pay
// … pay this same 402 …
const verdict = await jobcheck("/v1/check", { job, token, expect, result: paid.result, payment: transactionId });
```

- `terms_sha256` es el SHA-256 de los bytes RFC 8785 de `{"schema": …}`. Compárelo con el esquema que este hub firmó en el 402 (véase el principio de esta página).
- Un `pass` se refiere a la forma y solo a los campos que el esquema nombra en `required`. Mire primero esa lista: sin ella, `{"note": "something else"}` también pasa.
- JobCheck rechaza un esquema con reglas que no comprueba, como `format`, `minimum` o `const`. Si las quita, `terms_sha256` ya no es el hash de lo que firmó el vendedor.
- Su respuesta se envía a JobCheck. Según su guía, se compara y se descarta, y las huellas y el veredicto se guardan 90 días. No envíe una respuesta privada.

Ejecutamos estas líneas el 1 de enero de 2027 con JobCheck 0.7.0, el esquema de un 402 real y la respuesta guardada de la compra del 30 de diciembre. No se hizo ningún pago.

## Por qué existe

El 30-10-2026 verificamos con un solo script los recibos AFTA firmados de [TensorFeed](https://tensorfeed.ai) y los nuestros. Los suyos vinculaban la solicitud, la respuesta y el nonce del cliente; el nuestro, nada de eso. Nuestra credencial de procedencia enrutada también resumía una respuesta que seguía creciendo después, así que ningún comprador podía recalcularla. Ambos quedan corregidos aquí; la comparación está en `docs/evidence/tensorfeed-receipts-2026-10-30/` del monorrepositorio.
