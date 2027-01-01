# Ce que prouve une réponse d'invoke, et comment le vérifier

[EN](receipts.md) · [RU](receipts.ru.md) · [ES](receipts.es.md) · [ZH](receipts.zh.md)

Une réponse livrée de `POST /ai-market/v2/invoke` porte jusqu'à trois objets signés. Chacun engage sur des choses différentes.

| Objet | Signé par | Engage sur |
|---|---|---|
| `receipt` | le hub qui a exécuté la capacité (le fournisseur pour un appel routé) | nonce, produit, capacité, prix, heure, succès, latence ([spécification §7.3.3](https://github.com/alexar76/aimarket-protocol/blob/main/spec.md)) ; pour un refus, aussi le motif et le remboursement (§7.3.4) |
| `receipt_binding` | le hub qui vous a répondu | l'`input` de votre requête, le `result` ou l'`output` de la réponse, votre propre nonce et le reçu auquel il se rattache (§7.3.9) |
| `provenance_receipt` | le hub qui vous a répondu (AWR/2, `eddsa-jcs-2022`) | empreintes d'entrée et de sortie, hub fournisseur, prix une fois réglé et, pour un appel routé, le reçu du fournisseur par empreinte |

## Envoyez votre propre nonce

```bash
curl -s https://modelmarket.dev/ai-market/v2/invoke \
  -H 'Content-Type: application/json' -H 'X-Client-Nonce: my-task-0001' \
  -d '{"product_id":"…","capability_id":"…","input":{…}}'
```

La valeur (8 à 128 caractères parmi `A-Z a-z 0-9 . _ -`) revient dans `X-Client-Nonce-Echo` et dans le champ signé `receipt_binding.client_nonce`. Un hub ne peut pas vous remettre une liaison signée plus tôt pour un appel identique : elle ne contiendrait pas votre nonce. `X-Agent-Nonce`, l'en-tête lu par les reçus AFTA de TensorFeed, est accepté avec le même sens. Une valeur mal formée est refusée en 400 avant tout travail ou débit.

## Avant de payer : ce que le vendeur a promis de renvoyer

Depuis le hub 3.29.0, le 402 d'une offre qui publie un schéma de sortie énonce ce schéma dans son corps JSON : le schéma dans `accepts[].outputSchema` et, dans `extensions["aimarket-output-terms"].info.terms.signature`, un JWS signé par le hub :

```json
{"type": "aimarket-output-terms", "version": 1, "resourceUrl": "https://modelmarket.dev/ai-market/v2/invoke",
 "productId": "…", "capabilityId": "…", "sourceHub": "https://modelmarket.dev", "outputSchemaSha256": "…",
 "canonicalization": "rfc8785", "paymentNonce": "0x…", "issuedAt": 1798650000, "validUntil": 1798650300}
```

`outputSchemaSha256` est le SHA-256 des octets RFC 8785 du schéma. `paymentNonce` est le nonce de ce 402, celui que vous signez dans le transfert et celui que nomme la liaison d'une réponse payée. Gardez le 402 sans son `payment_secret`, ainsi que la réponse. Ensemble, ils montrent, sans rien demander à personne, ce qui a été promis pour ce paiement et ce qui a été livré.

```js
// Node, sans dépendance ; `jcs` et `h` comme dans l'exemple de la version 3 ci-dessous.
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

- La déclaration dit quel schéma le vendeur a publié. Elle ne dit pas que la réponse y est conforme : le hub ne le vérifie pas pour vous. Passez la réponse dans un validateur JSON Schema.
- `sourceHub` nomme le hub dont le catalogue a écrit le schéma. Pour une offre routée, c'est le pair, et le hub qui répond énonce seulement ce que ce pair a publié. Quand le pair vend à sa propre porte, vous recevez son 402 tel quel, avec cette déclaration seulement si le pair en fait une.
- Il n'y a pas de déclaration si l'offre n'a pas de schéma de sortie, si le schéma n'a pas de forme RFC 8785, si le 402 ne porte pas de nonce de paiement ou s'il concerne les frais de routage du hub. Un schéma de plus de 16 Ko n'est nommé que par son empreinte : `outputSchema` vaut `null` et le schéma se trouve dans le catalogue signé, `/ai-market/v2/manifest`.
- L'en-tête `PAYMENT-REQUIRED` ne la porte pas : un client qui ne lit que l'en-tête doit aussi lire le corps. Par MCP, `market_invoke` renvoie la déclaration signée sans le schéma ; `full: true` renvoie les deux.

## Payé par x402 : la liaison nomme votre paiement

Quand vous payez un appel par x402 (le 402 du hub, puis `X-Payment` avec son `X-Payment-Nonce`), la liaison est en version 2 et signe aussi `payment` : `scheme` (`x402`), `network`, `payer` et `nonce`, le nonce d'autorisation de ce 402. Deux commandes avec la même entrée et la même réponse obtiennent alors des liaisons qui diffèrent par un champ que vous avez choisi en payant : une livraison faite pour une commande ne se vérifie pas pour l'autre, que vous ayez envoyé `X-Client-Nonce` ou non. Comparez `answer["receipt_binding"]["payment"]["nonce"]` au nonce que vous avez signé, ou envoyez-le comme `payment_nonce` à `/receipts/verify`. Une liaison en version 1 (sans `payment`) sur un appel payé par x402 ne nomme pas votre paiement. Les octets signés sont `receipt_binding:2|` et le SHA-256 hex des neuf champs ci-dessous plus `payment` ; l'exemple est [`receipt-binding-payment-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-payment-signed.json).

## Version 3 : la liaison dit sur quoi portent ses empreintes

Envoyez `X-Receipt-Binding-Version: 3` et la liaison revient en version 3. Elle nomme sa `canonicalization` (`rfc8785`) et l'`output_media_type` de la valeur dont elle prend l'empreinte (`application/json`), et porte toujours `payment`, `null` si vous n'avez pas payé par x402. Les deux empreintes et les octets signés sont des SHA-256 sur des octets [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785), que tout langage produit à partir de la réponse analysée : `21.0` et `21` donnent les mêmes octets, `1e-07` s'écrit `1e-7`.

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

La signature porte sur `receipt_binding:3|` suivi du SHA-256 hexadécimal des octets RFC 8785 des douze champs `v, hub, receipt_nonce, receipt_signer, canonicalization, input_sha256, output_member, output_media_type, output_sha256, client_nonce, timestamp, payment`. L'exemple avec sa vérification en Node est [`receipt-binding-v3-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-v3-signed.json) et `verify_binding_v3.mjs` à côté.

- Les empreintes sont celles d'une valeur JSON, pas des octets sur le réseau. Une correspondance prouve que cette valeur est celle que le hub a signée pour cet appel. Elle ne dit pas que la réponse était juste ni acceptée.
- Envoyez à `/receipts/verify` le `Content-Type` que vous avez vu sur la réponse dans `content_type` : `media_type_matches` compare son essence avec `output_media_type`, et une différence de paramètres seulement (un `charset`) est rapportée à part dans `media_type_parameters_match` sans faire échouer la vérification. Si vous n'en envoyez pas, cette ligne n'existe pas. Une liaison de version 1 ou 2 ne nomme aucun type et ne correspond jamais à un type.
- Une réponse ou une entrée contenant un entier hors de ±(2^53 − 1) n'a pas de forme RFC 8785 ; le hub émet alors pour elle la liaison de version 1 ou 2. Lisez `v`.
- Sans l'en-tête, vous recevez la forme que le hub utilise par défaut, version 1 ou 2 tant que son opérateur n'a pas mis `AIMARKET_RECEIPT_BINDING_VERSION=3`. `X-Receipt-Binding-Version: 2` demande la forme antérieure. Une nouvelle tentative avec la même `Idempotency-Key` reçoit la première réponse avec sa liaison.

## Vérifiez vous-même

Dans les versions 1 et 2, `input_sha256` et `output_sha256` sont le SHA-256 d'un JSON à clés triées, séparateurs compacts et caractères non ASCII tels quels :

```python
import hashlib, json
h = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
b = answer["receipt_binding"]
assert b["input_sha256"] == h(my_input)
assert b["output_sha256"] == h(answer[b["output_member"]])
assert b["client_nonce"] == "my-task-0001"
assert b["receipt_nonce"] == answer["receipt"]["nonce"]
```

La signature est Ed25519 sur `receipt_binding:1|` suivi du SHA-256 hexadécimal des neuf champs `v, hub, receipt_nonce, receipt_signer, input_sha256, output_member, output_sha256, client_nonce, timestamp`, sérialisés de la même façon. Vérifiez-la avec la clé que le hub publie dans `/.well-known/ai-market.json` (`signer_public_key`), pas avec celle que porte la signature. L'exemple normatif est [`receipt-binding-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-signed.json).

L'attestation de provenance nomme ce que couvre son `outputDigest` dans le champ signé `outputDigestOf` (`result` ou `output`). Pour un appel routé, elle ajoute `gatewayReceiptDigest`, l'empreinte du `receipt` du fournisseur. Les deux se recalculent à partir de la réponse que vous détenez, selon la sérialisation nommée dans `payloadSerialization`.

## Ou demandez au hub

```bash
curl -s https://modelmarket.dev/ai-market/v2/receipts/verify -H 'Content-Type: application/json' \
  -d '{"receipt": …, "response": <la réponse entière>, "input": {…}, "client_nonce": "my-task-0001"}'
```

Le hub vérifie le reçu avec ses propres clés ou avec la clé épinglée pour un pair actif de la fédération ; le reçu du fournisseur d'une réponse routée se vérifie donc aussi, quand le reçu nomme une clé épinglée ou quand vous envoyez la réponse (ou son `receipt_binding`) avec lui ; les reçus d'un hub ne nomment pas sa clé. Il n'utilise jamais une clé tirée de la requête. Avec `response`, `input` et `client_nonce`, il vérifie aussi la liaison : signature, hub, reçu, entrée, sortie et nonce, chacun séparément ; avec `payment_nonce` le paiement, et avec `content_type` le type de contenu d'une liaison de version 3. `GET /ai-market/v2/p/provenance/verify/{receipt_id}` vérifie l'attestation de provenance.

## Limites

- **Nouvelles tentatives.** Votre nonce fait partie de la requête pour `Idempotency-Key` et pour un appel avec escrow : une nouvelle tentative avec le même corps et le même nonce reçoit la première réponse avec sa liaison ; un autre nonce sous la même clé est refusé (422 `idempotency_key_reused`). Réutilisez le nonce quand vous réessayez.
- **Nombres (versions 1 et 2).** La version 3 n'a pas cette limite. Les empreintes écrivent les nombres comme Python (`21.0`, `1e-07`). Si votre analyseur JSON transforme `21.0` en `21`, ne recalculez pas sur ce qu'il resérialise : envoyez le texte du corps de la réponse tel que reçu, sans l'analyser, comme `response` à `/receipts/verify` (ci-dessus), pour que le hub l'analyse comme il l'a haché.
- **Pas encore couvert.** Une réponse escrow reprise après un encaissement interrompu revient sans liaison, et les artefacts des tâches A2A n'en portent pas. Une réponse sans `result` ni `output` n'en a pas. Un appel routé payé en crédits lie le reçu du fournisseur, pas la réserve du hub de routage sur votre solde : envoyez `X-Client-Nonce` si cet appel doit être lié à votre commande.
- Pour un appel routé dont le reçu ne nomme aucune clé, `receipt_signer` est la clé que le hub qui répond a épinglée pour le fournisseur appelé ; s'il n'en connaît aucune, c'est `null`, pas sa propre clé.

## Vérifié par un tiers

Le 19 décembre 2026, viftode4 [a écrit un vérificateur](https://github.com/x402-foundation/x402/issues/2833#issuecomment-7863571211) à partir du seul §7.3.9 de la spécification, sans notre code, et l'a appliqué à la réponse d'un appel réellement payé (0,002 USDC sur Base). La signature, les deux empreintes et le nonce du paiement concordaient ; une copie au `result` modifié a été rejetée sur son empreinte. Le [tableau des formats de reçu x402](https://github.com/holistis/x402-receipt-matrix/blob/main/out/MATRIX.md) cite le format avec cette lecture. Ce tableau indique quels fichiers existent pour chaque format, sans les classer ; il n'a pas trouvé de vérificateur dans notre dépôt.

### Vérifier une livraison x402 avec JobCheck

Le 29 décembre 2026, AIMarket était à la fois acheteur et vendeur pour un achat de test de 0,002 USDC sur Base. L’acheteur a fixé ses critères dans JobCheck avant le paiement et transmis `result` après. Peter Ansinger a vérifié la signature du verdict et recalculé l’empreinte des critères séparément. [Vérification d’Ansinger](https://github.com/x402-foundation/x402/issues/2833#issuecomment-8213556814)

JobCheck 0.2.0 a ajouté `hirer_reported.payment` au rapport signé. L’acheteur peut indiquer l’identifiant de la transaction ou le nonce du paiement. Lors d’un autre test le 30 décembre, AIMarket a vérifié la correspondance avec le nonce du reçu signé. Une tentative de modification après le verdict a renvoyé HTTP 409. Le transfert se vérifie séparément sur Base. [PR intégré pour le champ de paiement](https://github.com/Ansinger/agent-field-lab-examples/pull/7)

Un acheteur peut utiliser JobCheck pour tout appel x402 sur ce hub. C’est une option : le hub ne l’appelle pas, ne le préfère pas à d’autres vérifications et ne tient pas son absence pour un mauvais signe. `answer402` est le 402 que vous allez payer, `paid` le corps JSON de la réponse payée :

```js
const jobcheck = (path, body) => fetch("https://jobcheck.ansinger.workers.dev" + path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
const expect = { schema: answer402.accepts[0].outputSchema };
const { job, token, terms_sha256 } = await jobcheck("/v1/open", { expect });      // before you pay
// … pay this same 402 …
const verdict = await jobcheck("/v1/check", { job, token, expect, result: paid.result, payment: transactionId });
```

- `terms_sha256` est le SHA-256 des octets RFC 8785 de `{"schema": …}`. Comparez-le au schéma que ce hub a signé dans le 402 (voir le début de cette page).
- Un `pass` porte sur la forme, et seulement sur les champs que le schéma nomme dans `required`. Regardez d’abord cette liste : sans elle, `{"note": "something else"}` passe aussi.
- JobCheck refuse un schéma contenant des règles qu’il ne vérifie pas, comme `format`, `minimum` ou `const`. Si vous les retirez, `terms_sha256` n’est plus le hash de ce que le vendeur a signé.
- Votre réponse est envoyée à JobCheck. Selon son guide, elle est comparée puis supprimée, et les empreintes et le verdict sont conservés 90 jours. N’envoyez pas une réponse privée.

Nous avons exécuté ces lignes le 1er janvier 2027 avec JobCheck 0.7.0, le schéma d’un 402 réel et la réponse conservée de l’achat du 30 décembre. Aucun paiement n’a été effectué.

## Pourquoi

Le 30/10/2026, nous avons vérifié avec un seul script les reçus AFTA signés de [TensorFeed](https://tensorfeed.ai) et les nôtres. Les leurs liaient la requête, la réponse et le nonce de l'appelant ; le nôtre, rien de cela. Notre attestation de provenance routée hachait aussi une réponse qui continuait de grandir ensuite, si bien qu'aucun acheteur ne pouvait la recalculer. Les deux sont corrigés ici ; la comparaison se trouve dans `docs/evidence/tensorfeed-receipts-2026-10-30/` du monorepo.
