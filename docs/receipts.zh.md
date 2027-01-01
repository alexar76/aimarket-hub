# invoke 应答证明了什么，以及如何核验

[EN](receipts.md) · [RU](receipts.ru.md) · [ES](receipts.es.md) · [FR](receipts.fr.md)

`POST /ai-market/v2/invoke` 成功交付的应答最多带有三个签名对象，各自承诺的内容不同。

| 对象 | 签名方 | 承诺的内容 |
|---|---|---|
| `receipt` | 实际运行该能力的 hub（路由调用时为提供方） | nonce、产品、能力、价格、时间、是否成功、延迟（[规范 §7.3.3](https://github.com/alexar76/aimarket-protocol/blob/main/spec.md)）；拒绝时还包括原因和退款（§7.3.4） |
| `receipt_binding` | 回应你的 hub | 你请求中的 `input`、应答中的 `result` 或 `output`、你自己的 nonce，以及它对应哪张回执（§7.3.9） |
| `provenance_receipt` | 回应你的 hub（AWR/2，`eddsa-jcs-2022`） | 输入与输出摘要、提供方 hub、结算后的价格；路由调用时还有提供方回执的摘要 |

## 发送你自己的 nonce

```bash
curl -s https://modelmarket.dev/ai-market/v2/invoke \
  -H 'Content-Type: application/json' -H 'X-Client-Nonce: my-task-0001' \
  -d '{"product_id":"…","capability_id":"…","input":{…}}'
```

该值（8–128 个 `A-Z a-z 0-9 . _ -` 字符）会在 `X-Client-Nonce-Echo` 中返回，并写入已签名的 `receipt_binding.client_nonce`。hub 无法把先前为相同调用签过的绑定交给你，因为那份绑定里没有你的 nonce。TensorFeed 的 AFTA 回执所读取的 `X-Agent-Nonce` 头也被接受，含义相同。格式错误的值会在任何执行或扣费之前以 400 拒绝。

## 付款之前：卖家承诺返回什么

从 hub 3.29.0 起，如果商品公布了输出模式，其 402 会在 JSON 正文中写明该模式：模式本身在 `accepts[].outputSchema`，`extensions["aimarket-output-terms"].info.terms.signature` 中是由 hub 签名的 JWS：

```json
{"type": "aimarket-output-terms", "version": 1, "resourceUrl": "https://modelmarket.dev/ai-market/v2/invoke",
 "productId": "…", "capabilityId": "…", "sourceHub": "https://modelmarket.dev", "outputSchemaSha256": "…",
 "canonicalization": "rfc8785", "paymentNonce": "0x…", "issuedAt": 1798650000, "validUntil": 1798650300}
```

`outputSchemaSha256` 是该模式 RFC 8785 字节的 SHA-256。`paymentNonce` 是这个 402 的 nonce：你在转账中签名的是它，已付款应答的绑定写明的也是它。请保存去掉 `payment_secret` 的 402 和应答本身。两者合在一起，无需询问任何人，就能说明这笔付款得到了什么承诺、实际交付了什么。

```js
// Node，无依赖；`jcs` 和 `h` 见下文第 3 版的示例。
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

- 该声明说明卖家公布了哪个模式，并不说明应答符合它：hub 不会替你检查。请用 JSON Schema 校验器检查应答。
- `sourceHub` 写明模式来自哪个 hub 的目录。对于路由的商品，它是对等 hub，应答的 hub 只陈述对方公布的内容。如果对等 hub 在自己的入口销售，你会收到它原样的 402，只有对方作出声明时才会有这一项。
- 以下情况没有声明：商品没有输出模式、模式没有 RFC 8785 形式、402 不带付款 nonce，或者 402 收取的是 hub 的路由费。超过 16 KB 的模式只以摘要写明：`outputSchema` 为 `null`，模式本身在已签名的目录 `/ai-market/v2/manifest` 中。
- `PAYMENT-REQUIRED` 头不携带该声明，只读取头的客户端还需要读取正文。通过 MCP 时，`market_invoke` 返回签名声明但省略模式；`full: true` 两者都返回。

## 通过 x402 付款：绑定写明你的付款

通过 x402 为一次调用付款时（先收到 hub 的 402，再发送 `X-Payment` 和其中的 `X-Payment-Nonce`），绑定为第 2 版，并额外签名 `payment`：`scheme`（`x402`）、`network`、`payer` 和 `nonce`，即该 402 的授权 nonce。于是输入相同、应答相同的两笔订单，其绑定在一个由你的付款决定的字段上不同：为一笔订单做的交付无法通过另一笔订单的核验，无论你是否发送了 `X-Client-Nonce`。请把 `answer["receipt_binding"]["payment"]["nonce"]` 与你签名的 nonce 比对，或将其作为 `payment_nonce` 发送给 `/receipts/verify`。通过 x402 付款的调用若带的是第 1 版绑定（没有 `payment`），它并没有写明你的付款。签名字节为 `receipt_binding:2|` 加上下列九个字段与 `payment` 的 SHA-256 十六进制；示例见 [`receipt-binding-payment-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-payment-signed.json)。

## 版本 3：绑定自己写明摘要覆盖的内容

发送 `X-Receipt-Binding-Version: 3`，返回的绑定就是版本 3。它写明自己的 `canonicalization`（`rfc8785`）以及所摘要的值的 `output_media_type`（`application/json`），并且总是带有 `payment`：如果你没有通过 x402 付款，其值为 `null`。两个摘要和被签名的字节都是对 [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) 字节的 SHA-256，任何语言都能从解析后的应答得到这些字节：`21.0` 与 `21` 是相同的字节，`1e-07` 写作 `1e-7`。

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

签名覆盖 `receipt_binding:3|` 加上十二个字段 `v, hub, receipt_nonce, receipt_signer, canonicalization, input_sha256, output_member, output_media_type, output_sha256, client_nonce, timestamp, payment` 的 RFC 8785 字节的 SHA-256 十六进制值。带 Node 核验脚本的示例是 [`receipt-binding-v3-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-v3-signed.json) 和同目录下的 `verify_binding_v3.mjs`。

- 摘要针对的是 JSON 值，而不是传输中的字节。摘要相符证明这个值正是 hub 为这次调用签名的值，并不说明应答正确或已被接受。
- 把你在应答上看到的 `Content-Type` 作为 `content_type` 发给 `/receipts/verify`：`media_type_matches` 把它的主体与 `output_media_type` 比较；仅参数不同（例如 `charset`）会单独报告在 `media_type_parameters_match` 中，不会使核验失败。不发送则没有这一行。版本 1 或 2 的绑定不写明类型，也就永远不会与某个类型相符。
- 含有超出 ±(2^53 − 1) 的整数的应答或输入没有 RFC 8785 形式，hub 会为它签发版本 1 或 2 的绑定。请查看 `v`。
- 不带该请求头时，你得到 hub 默认使用的形式：版本 1 或 2，除非运营者设置了 `AIMARKET_RECEIPT_BINDING_VERSION=3`。`X-Receipt-Binding-Version: 2` 请求先前的形式。使用同一个 `Idempotency-Key` 重试会得到第一次的应答及其绑定。

## 自行核验

在版本 1 和 2 中，`input_sha256` 与 `output_sha256` 是对 JSON 的 SHA-256：键排序、紧凑分隔符、非 ASCII 字符原样保留：

```python
import hashlib, json
h = lambda v: hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
b = answer["receipt_binding"]
assert b["input_sha256"] == h(my_input)
assert b["output_sha256"] == h(answer[b["output_member"]])
assert b["client_nonce"] == "my-task-0001"
assert b["receipt_nonce"] == answer["receipt"]["nonce"]
```

签名是 Ed25519，签名内容为 `receipt_binding:1|` 加上九个字段 `v, hub, receipt_nonce, receipt_signer, input_sha256, output_member, output_sha256, client_nonce, timestamp` 按同样方式序列化后的 SHA-256 十六进制值。请用 hub 在 `/.well-known/ai-market.json` 中公布的密钥（`signer_public_key`）核验，而不是签名对象里自带的密钥。规范示例见 [`receipt-binding-signed.json`](https://github.com/alexar76/aimarket-protocol/blob/main/test-vectors/receipt-binding-signed.json)。

溯源凭证在已签名字段 `outputDigestOf`（`result` 或 `output`）中说明其 `outputDigest` 覆盖的内容。路由调用时还会加入 `gatewayReceiptDigest`，即提供方 `receipt` 的摘要。两者都可按 `payloadSerialization` 指明的序列化方式，从你手中的应答重新计算。

## 或者让 hub 核验

```bash
curl -s https://modelmarket.dev/ai-market/v2/receipts/verify -H 'Content-Type: application/json' \
  -d '{"receipt": …, "response": <完整应答>, "input": {…}, "client_nonce": "my-task-0001"}'
```

hub 用自己的密钥，或用它为联邦中活跃对等方固定的密钥核验回执，因此路由应答中提供方的回执也能核验——前提是回执写明了已固定的密钥，或你把应答（或其 `receipt_binding`）一并发送；hub 自己的回执不写密钥。它从不使用请求中提供的密钥。若同时提供 `response`、`input` 和 `client_nonce`，它还会核验绑定：签名、hub、回执、输入、输出和 nonce，逐项分别报告；带 `payment_nonce` 时核验付款，带 `content_type` 时核验版本 3 绑定的内容类型。`GET /ai-market/v2/p/provenance/verify/{receipt_id}` 用于核验溯源凭证。

## 限制

- **重试。** 对 `Idempotency-Key` 和托管（escrow）调用而言，你的 nonce 是请求的一部分：用相同的请求体和相同的 nonce 重试，会得到第一次的应答及其绑定；同一个键换一个 nonce 会被拒绝（422 `idempotency_key_reused`）。重试时请沿用原来的 nonce。
- **数字（版本 1 和 2）。** 版本 3 没有这一限制。摘要按 Python 的方式书写数字（`21.0`、`1e-07`）。如果你的 JSON 解析器把 `21.0` 变成 `21`，不要用它重新序列化的结果来重算：把收到的应答正文原样（不解析）作为 `response` 发给 `/receipts/verify`（见上文），由 hub 按其计算哈希时的方式解析。
- **尚未覆盖。** 扣款中断后恢复的托管应答不带绑定，A2A 任务的产物也不带绑定。既没有 `result` 也没有 `output` 的应答没有绑定。用余额付款的转发调用绑定的是提供方的收据，而不是转发 hub 在你余额上的预留：如果这次调用必须与你的订单绑定，请发送 `X-Client-Nonce`。
- 在回执未写明密钥的路由调用中，`receipt_signer` 是应答 hub 为其所调用的提供方固定的密钥；如果它不知道任何密钥，该字段为 `null`，而不是它自己的密钥。

## 第三方核验

2026 年 12 月 19 日，viftode4 仅依据规范 §7.3.9、未使用我们的代码，[编写了验证器](https://github.com/x402-foundation/x402/issues/2833#issuecomment-7863571211)，并用它检查一次真实付费调用（Base 上 0.002 USDC）的应答。签名、两个摘要和所绑定的付款 nonce 均一致；修改过 `result` 的副本因摘要不符被拒绝。[x402 收据格式对照表](https://github.com/holistis/x402-receipt-matrix/blob/main/out/MATRIX.md)收录了该格式及这次核验。对照表只记录各格式有哪些文件，不作排名；它在我们的仓库中没有找到验证器。

### 用 JobCheck 核验 x402 交付

2026 年 12 月 29 日，AIMarket 作为买方和卖方在 Base 上进行了一笔 0.002 USDC 的测试购买。买方在付款前在 JobCheck 中设定验收条件，付款后提交 `result`。Peter Ansinger 独立核验了判定结果的签名，并重新计算了验收条件的哈希。[Ansinger 的独立核验](https://github.com/x402-foundation/x402/issues/2833#issuecomment-8213556814)

JobCheck 0.2.0 在签名记录中增加了 `hirer_reported.payment` 字段。买方可以填写交易 ID 或付款 nonce。12 月 30 日，AIMarket 在另一次测试中确认该字段与签名回执中的付款 nonce 一致。判定后尝试修改付款标识时，服务返回 HTTP 409。转账需要在 Base 链上单独核验。[已合并的付款字段 PR](https://github.com/Ansinger/agent-field-lab-examples/pull/7)

买方可以用 JobCheck 核验本 hub 上的任何 x402 调用。它只是一种选择：hub 不会调用它，不认为它优于其他核验方式，也不把缺少核验视为不良信号。`answer402` 是你将要支付的 402，`paid` 是付款后响应的 JSON 正文：

```js
const jobcheck = (path, body) => fetch("https://jobcheck.ansinger.workers.dev" + path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json());
const expect = { schema: answer402.accepts[0].outputSchema };
const { job, token, terms_sha256 } = await jobcheck("/v1/open", { expect });      // before you pay
// … pay this same 402 …
const verdict = await jobcheck("/v1/check", { job, token, expect, result: paid.result, payment: transactionId });
```

- `terms_sha256` 是 `{"schema": …}` 按 RFC 8785 编码后的 SHA-256。请与本 hub 在 402 中签名的 schema 比较（见本页开头）。
- `pass` 只说明结构，而且只涉及 schema 在 `required` 中列出的字段。请先查看该列表：如果没有，`{"note": "something else"}` 也会通过。
- JobCheck 会拒绝含有它不检查的规则的 schema，例如 `format`、`minimum` 或 `const`。去掉这些规则后，`terms_sha256` 就不再是卖方所签内容的哈希。
- 你的响应会发送给 JobCheck。其指南称，响应在比较后即丢弃，指纹和判定保留 90 天。请勿发送私密的响应。

我们于 2027 年 1 月 1 日用 JobCheck 0.7.0 运行了上述代码，使用真实 402 中的 schema 和 12 月 30 日购买时保存的响应。没有为此付款。

## 为什么要这样做

2026-10-30，我们用同一个脚本核验了 [TensorFeed](https://tensorfeed.ai) 的签名 AFTA 回执和我们自己的回执。他们的回执绑定了请求、应答和调用方 nonce，我们的回执一项都没有绑定。我们的路由溯源凭证所摘要的应答在摘要之后还在继续增长，买方无法重新计算。两个问题都在此修复；对比材料见单体仓库的 `docs/evidence/tensorfeed-receipts-2026-10-30/`。
