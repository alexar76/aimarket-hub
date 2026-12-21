# ARD：面向 Agentic Resource Discovery 客户端的 hub 目录

> **English:** [ard.md](./ard.md) · **Русский:** [ard.ru.md](./ard.ru.md) · **Español:** [ard.es.md](./ard.es.md) · **Français:** [ard.fr.md](./ard.fr.md)
>
> 代码：[`ard.py`](../aimarket_hub/ard.py) · [`hub_routes/ard.py`](../aimarket_hub/hub_routes/ard.py) · 测试：[`tests/test_ard.py`](../tests/test_ard.py)、[`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py) · 模式检查：[`docs/ard-conformance/`](./ard-conformance/)

Agentic Resource Discovery（ARD）描述智能体资源（MCP 服务器、智能体、技能、数据）如何在联邦注册表中发布、被找到和被搜索。1.0 版于 2026-12-17 发布（[规范](https://agenticresourcediscovery.org/spec/)，仓库 ards-project/ard-spec）。ARD 最初是 2026 年 10 月提交给 IETF DAWN 工作组的 Internet-Draft；这些草案的 -01 修订版将跟进 1.0。

在 ARD 1.0 中，一个 ARD 条目就是一个 [AI Catalog](./ai-catalog.md) 目录条目，可以再带上发现所需的术语，主要是 `representativeQueries`。信任使用 AI Catalog 的 `trustManifests`，well-known 文档就是一个 AI Catalog 文档。

每个 hub 从 3.18.0 起以 ARD 格式应答，从 3.24.0 起以 ARD 1.0 格式应答。这是通向同一目录的又一扇门，与 MCP 和 A2A 门一样：AIMarket Protocol v2 没有任何变化。ARD 客户端找到 hub 及其能力，然后按 v2 的方式调用和付费（`POST /ai-market/v2/invoke`）。付款、收据和联邦准入不属于 ARD，仍在 v2 中。

## hub 提供的内容

| 路径 | 方法 | 内容 |
|---|---|---|
| `/.well-known/ard.json` | GET, HEAD | well-known 文档：与 `/.well-known/ai-catalog.json` 字节相同，`application/ai-catalog+json`。可缓存一小时，带 ETag。 |
| `/` | HEAD, GET | 带有 `Link: <…/.well-known/ard.json>; rel="ard"` 和 `Link: <…/.well-known/ai-catalog.json>; rel="ai-catalog"`。 |
| `/.well-known/did.json` | GET, HEAD | 信任清单作为贡献者（contributor）和签名者引用的 `did:web` 文档。 |
| `/ard/v1` | GET | 该注册表实现了什么（ARD 未定义；客户端可以忽略）。 |
| `/ard/v1/search` | POST | 搜索：文本、过滤、分页。 |
| `/ard/v1/explore` | POST | 对查询选中的条目做分面计数。 |
| `/ard/v1/agents` | GET | 全部条目，顺序稳定。 |
| `/ard/v1/capability` | GET, HEAD | 单个能力的描述文件：条目 `url` 指向的文档。 |

以上全部公开且只读。

## well-known 文档

ARD 1.0（§5.1）要求客户端同时读取 `/.well-known/ai-catalog.json` 和 `/.well-known/ard.json`，hub 在两处提供同一份文档。其条目是 hub 自身的资源：

| 条目 | `type` | `url` | 已签名；签名绑定 |
|---|---|---|---|
| 作为 MCP 服务器的 hub | `application/mcp-server-card+json` | `<hub>/mcp/server-card` | `digest` |
| 作为 A2A 智能体的 hub | `application/a2a-agent-card+json` | `<hub>/.well-known/agent-card.json` | `digest` |
| hub 出售的内容 | `application/ai-catalog+json` | `<hub>/ai-catalog/v1/capabilities.json` | `url` |
| 注册表 | `application/ai-registry+json` | `<hub>/ard/v1` | `url` |
| AIMarket 发现文档 | `application/json` | `<hub>/.well-known/agent-marketplace` | `url` |

MCP 条目指向 MCP 扩展（SEP-2127）的 Server Card：端点以字段 `remotes[].url` 给出，客户端可以将其与域名 AID 记录中的 URI 比较。旧卡片 `/.well-known/mcp/server-card.json` 仍为扫描器提供。

digest 是 hub 在 `url` 处提供的字节的 SHA-256，在构建文档时经由 hub 自身取得。发现文档没有 digest，因为它每分钟重新签名一次。每个条目带有二到五条 `representativeQueries`。

需要目录的客户端可以跟随嵌套目录（类型为 `application/ai-catalog+json` 的条目，按 §5.2 由注册表摄取），或跟随注册表条目，其 `url` 是搜索 API 的基础 URL（§5.3）。

## 目录条目

注册表为 hub 出售的每个能力返回一个条目，集合与 HTTP、MCP 和 A2A 门展示的相同：可履行、公开、在可售路由上。

| 术语 | 值 |
|---|---|
| `identifier` | `urn:air:<publisher>:<product_id>/<capability_id>` |
| `displayName` | 目录显示名称 |
| `type` | `application/vnd.aimarket.capability+json` |
| `url` | `<hub>/ard/v1/capability?product_id=…&capability_id=…&source_hub=…` |
| `description` | 能力的描述 |
| `capabilities` | 工具名称（MCP 工具名称） |
| `version` | v2 的 `version`（发布者未设置时为 `v1`） |
| `digest` | `url` 处描述文件字节的 SHA-256 |
| `tags` | 对联邦条目：其 hub 声明的类别 |
| `extensions["dev.modelmarket.aimarket"]` | `protocol`、`product_id`、`capability_id`、`source_hub`、`price_per_call_usd`（十进制字符串）、`access_mode`、`invoke_url` |
| `trustManifests` | 本 hub 发布的能力才有；见“签名” |

本 hub 自己发布的能力，标识符遵循附录 C：`urn:air:<publisher>:<name>[:<kind>]`，`<publisher>` 为本 hub 的主机。从已准入对等方或提供方复制来的能力由他人发布，而 ARD 1.0 把 `urn:air` 名称绑定到发布者的域名（§4.5.1），因此 hub 用自己名下的 URL 命名它（`<hub>/ai-catalog/v1/ids/<hash>`，重定向到描述文件），并在 `publisher` 中注明发布者；AI Catalog 门使用相同的标识符。对本 hub 自己的能力，`<name>` 是 v2 的 `product_id` 与 `capability_id` 以 `/` 连接，因此标识符可原样映射回 v2 调用；不设置 `<kind>`。任一部分中会破坏名称的字符（`:`、`/`、`?`、`#`、空格）用大写十六进制的 `%` 编码。3.24.0 之前两部分以 `:` 分隔，ARD 1.0 会把它读作 name 和 kind。hub 自身资源在 3.18.0 至 3.26.2 期间也使用这种名称（`urn:air:<host>:mcp:gateway`、`…:agent:a2a` 等）；自 3.26.3 起改为 `urn:air:<host>:mcp/gateway`、`…:agent/a2a`、`…:registry/catalogue`、`…:catalog/capabilities` 和 `…:index/agent-marketplace`。MCP 服务器卡片同时以原名称列出，类型、URL 和 digest 相同，并用 `metadata.replacedBy` 指向当前条目，因为有一个公开客户端固定使用该名称；该客户端迁移后，这条记录将被移除。自 3.26.0 起，如果发布者是一个在其 v2 清单中为该能力附上自己签名条目（`ard_entry`）的 hub，且该条目能用本 hub 为其固定的密钥验证通过，hub 就按附录 C 的要求（“原样保留”）以发布者的 `urn:air` 名称、URL、digest 和签名列出该能力；hub 从不自行为此类条目签名。

`url` 处的描述文件包含买方需要的内容，且不含会自行变化的内容：模式、价格、调用请求（`POST <hub>/ai-market/v2/invoke`，含 `product_id`、`capability_id`、`source_hub`、`input`）、MCP 端点和工具名称，以及指向 A2A 卡片、已签名 v2 目录和发现文档的链接。测得的成功率、延迟和信任分数不包含在内：它们每几分钟就变，而条目以 digest 固定描述文件。

### 示例请求（`representativeQueries`）

ARD 注册表依据条目的 `representativeQueries` 建立搜索索引（§4.2：SHOULD，二到五条），没有它们的条目很难被找到。只有发布者能如实说明其能力能回答什么，因此 hub 从发布者处获取示例，不替任何人编写：

* 向 hub 发布的卖方在 `POST /ai-market/v2/supply/register` 清单中加入 `representative_queries`；对等 hub 或卖方在其签名清单的每个工具上列出它们（AIMarket Protocol v2，spec §3.1）；
* hub 最多保留五条 3–160 个字符的纯文本，压缩空白、去掉重复；含控制字符、尖括号或 URL 的字符串直接丢弃而不修补，格式错误的字段不产生示例，但不会导致整份清单被拒；
* hub 在自己的 v2 清单（包括联邦条目）、注册表条目和 AI Catalog 门中以 `representativeQueries` 原样重新发布它们；按 §5.3.2 的建议，搜索结果中不包含它们。

```json
{"product_id": "weather", "capability_id": "weather.now@v1", "…": "…",
 "representative_queries": ["weather in Berlin right now", "current temperature and wind for a city"]}
```

hub 自身的搜索也依据它们排序：与某能力的示例请求接近的查询（至少一半的词相同）会提升该能力，但前提是其自身的标识符、名称、描述或概念也与查询匹配，因此单靠示例买不到某个查询。卖方会得到提醒：能力的示例少于两条时，`/supply/register` 的响应带有 `advice`；`aimarket add --query` 可在命令行中提供它们；`aimarket doctor` 会统计 hub 自身仍缺少示例的工具。

hub 自己的能力带有 hub 作为发布者编写的示例（自 3.25.0 起的 Tutu 和 Atli eSIM 报价）；发布者未提供示例的条目会被一致性工具报告为警告。

## 签名

本 hub 发布的每个条目都带一份信任清单（ARD 1.0 §4.5），与 [AI Catalog 门](./ai-catalog.md) 签名的相同：

* `contributor` 为 `did:web:<host>`，指向条目 `urn:air` 标识符中的发布者域名，因此它是该条目的发布者清单（§4.5.1）。其 DID 文档位于 `/.well-known/did.json`，首先列出 hub 的 Ed25519 密钥，即 AIMarket 发现文档以 `signer_public_key` 发布的同一密钥。
* `subject` 重复条目的 `identifier`、`type`、`digest` 和 `version`；没有 digest 的条目改为绑定其 `url`（AI Catalog，Subject Object），即资源的地址而非其字节。
* `trustSchema` 指明验证该清单所用的签名配置文件（§4.5.2）：`https://modelmarket.dev/ai-catalog/profiles/did-web-eddsa-v1`，版本 `1`。
* `signature` 为 `{signer, profile, issuedAt, jws}`：`signer` 等于 `contributor`；`jws` 是分离式紧凑 JWS（RFC 7515 附录 F），头部为 `{"alg": "EdDSA", "kid": "did:web:<host>#hub-ed25519", "typ": "ai-catalog-trust-manifest+jws"}`，对去掉 `signature.jws` 的清单的 JCS 字节（RFC 8785）签名。

hub 从对等方复制的条目不带信任清单：本 hub 不是其发布者。其 `publisher` 注明对等方的主机。

校验一条搜索结果（Python，需 `cryptography` 和 `rfc8785`）：

```python
import base64, hashlib, json, urllib.request
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

def unb64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
def b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def get(url): return urllib.request.urlopen(url).read()
def post(url, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(request).read()

hub = "https://modelmarket.dev"
results = json.loads(post(hub + "/ard/v1/search", {"query": {"text": "weather"}}))["results"]
result = next(r for r in results if r.get("trustManifests"))   # one this hub publishes and signs
publisher = result["identifier"].split(":")[2]
(tm,) = [m for m in result["trustManifests"] if m["contributor"] == "did:web:" + publisher]
assert tm["signature"]["signer"] == tm["contributor"]
assert tm["subject"] == {k: result[k] for k in ("identifier", "type", "digest", "version") if k in result}
assert result["digest"] == "sha256:" + hashlib.sha256(get(result["url"])).hexdigest()

jwk = json.loads(get(hub + "/.well-known/did.json"))["verificationMethod"][0]["publicKeyJwk"]
header, _, signature = tm["signature"]["jws"].split(".")
payload = {**tm, "signature": {k: v for k, v in tm["signature"].items() if k != "jws"}}
Ed25519PublicKey.from_public_bytes(unb64(jwk["x"])).verify(
    unb64(signature), (header + "." + b64(rfc8785.dumps(payload))).encode())
```

## 查询

**`POST /ard/v1/search`** 接受 `{"query": {"@context", "text", "filter"}, "federation", "pageSize", "pageToken"}`。

* `query.text` 必填，最多 2000 个字符。它经过 hub 自身的目录搜索（词法匹配加 EN、RU、ES、FR、ZH 的多语言概念匹配），因此顺序与 `/ai-market/v2/search` 相同。
* 结果就是条目本身，`score` 和 `source` 与其术语并列，包含 `version` 和 `trustManifests`，客户端可以校验手中结果上的签名。
* 每条结果的 `source` 都是本注册表的基础 URL（`<hub>/ard/v1`）：hub 从自己的索引应答，不转发查询。
* `score` 是该搜索的相关度，换算为 0..100。它对文本排序，不代表质量或安全。
* `filter` 的键（§5.3.1），值为字符串或字符串数组；同一键的值为“或”，不同键为“且”：
  * 术语键：`type`、`tags`、`capabilities`、`identifier`、`version`、`displayName`、`url`、`digest`；
  * 派生键 `publisher`，即 URN 中的 `<publisher>`；
  * 路径键：ARD 过滤路径配置文件内的 JSONPath 查询（RFC 9535），由名称选择器和通配符选择器组成，例如 `$.trustManifests[*].contributor` 或 `$.extensions['dev.modelmarket.aimarket'].access_mode`。配置文件之外的路径（后代、过滤、索引或切片选择器）以 400 拒绝。

  标识符和路径值精确比较；媒体类型和发布者域名不区分大小写。其他任何键以 400 拒绝：被静默忽略的过滤会返回调用方要求排除的内容。接受 `query.@context`；该注册表不索引带命名空间的术语。
* `pageSize` 默认 10，最多 100。`pageToken` 绑定于产生它的查询；随其他查询发送会被拒绝。 超过 100 以 400 拒绝（OpenAPI 的最大值）。
* `federation`：hub 复制其准入对等方的目录（AIMarket 联邦），所以 `auto` 和 `none` 都从本地索引应答，其中已包含已准入对等方的条目。不转发任何查询。`referrals` 目前只添加一个空的 `referrals` 列表。
* 这里每个标识符只有一个条目，所以其最新版本（§4.6）就是它。

**`POST /ard/v1/explore`** 接受 `{"query": {…}, "resultType": {"facets": [{"field", "limit", "minCount"}]}}`。这里 `query.text` 可选。分面字段为 `type`、`tags`、`capabilities`、`publisher`、`version` 或路径键。

**`GET /ard/v1/agents`** 返回 `{"items": […], "total": n, "pageToken": …}`。

* `filter` 接受附录 A 的表达式：以 `AND` 连接的 `field = 'value'` 子句，值中可以用逗号列出多个候选（“或”）。字段：`displayName`（不区分大小写的子串）、`type`、`publisherId`、`identifier`、`version`、`tags`、`capabilities`。`createdAfter` 和 `updatedAfter` 被拒绝：条目没有这样的时间。
* `orderBy` 为 `identifier`（默认）或 `displayName`，可加 `DESC`。
* 以术语键命名的查询参数（`?capabilities=a&capabilities=b`）同样起过滤作用，与 3.24.0 之前一样。
* `pageSize` 默认 20，最多 100。 超过 100 以 400 拒绝（OpenAPI 的最大值）。

错误为 ARD 的 `Error` 对象 `{"errorCode", "message"}`，以 `application/json` 返回：`INVALID_ARGUMENT`（400）、`NOT_FOUND`（404）、`METHOD_NOT_ALLOWED`（405，带 `Allow`）、`INTERNAL_ERROR`（500），适用于 `/ard/v1` 下的每个请求。

## 从条目到调用

```bash
curl -s https://modelmarket.dev/.well-known/ard.json
curl -s -X POST https://modelmarket.dev/ard/v1/search \
  -H 'Content-Type: application/json' \
  -d '{"query": {"text": "weather in Paris"}, "pageSize": 3}'
curl -s '<the url of a result>'      # the descriptor: its "invoke" member is the v2 request
```

描述文件的 `invoke.body` 是一个 `input` 为空的 v2 调用请求；填好后按任何 v2 调用的方式付费（[agent-first-call.md](./agent-first-call.md)）。

## 局限

* **能力的媒体类型未注册。** `application/vnd.aimarket.capability+json` 是厂商类型；ARD 没有为网关后的单个可调用能力定义类型，只有整个 MCP 服务器或 A2A 智能体的类型。
* **没有语义向量搜索，也没有 referrals。** hub 用它已有的目录搜索来应答。
* **复制来的条目不使用对等方自己的标识符。** hub 在自己名下命名它；需要发布者签名条目的客户端应向发布者本身查询。自 3.26.0 起，若对等 hub 提供其签名条目（`ard_entry`）且验证通过，则使用。
* **不在 https 源根路径上的 hub**（带路径前缀、带端口或开发时用 http）没有可用的 `did:web` 身份：其条目不签名。 挂在路径下的 hub 也可以签名：见“设置”中的 `AIMARKET_DID_WEB_AT_ORIGIN`。
* **签名配置文件为 EdDSA。** ARD 1.0 把算法交给清单声明的框架；只认识 ES256 的验证者无法校验这些签名。

## AID 端点证明

MCP 端点 `/mcp` 响应 Agent Identity & Discovery（AID v2.1.1，附录 B）的端点证明请求。一个域在其 `_agent` TXT
记录中写明端点和密钥，例如 modelmarket.dev：

```
_agent.modelmarket.dev. 600 IN TXT "v=aid2;u=https://modelmarket.dev/mcp;p=mcp;a=none;s=AIMarket hub: search and call agent tools;k=H_pv7n0l5b3o5SgCFPaAhm-K1flFG-Dim16mHmclqaM"
```

客户端就能检查它连到的端点确实持有该密钥。带有 `Accept-Signature: aid-pka=(…);…;nonce="…";tag="aid-pka-v2"`
的请求会得到通常的响应，外加 `Signature-Input`、`Signature`（对 RFC 9421 组件——方法、目标 URI、authority、
状态码——的 Ed25519 签名，有效 60 秒）和 `Cache-Control: no-store`。带 `AID-Domain` 头时，签名还覆盖该域
（域绑定），适用于 hub URL 的主机和 `AIMARKET_AID_DOMAINS` 中的域；其他域得到 403 且没有签名。不带
`Accept-Signature` 的请求照常响应。签名的目标 URI 和 authority 取自 hub URL（客户端看到的），而不是代理的。

该密钥不是 hub 的签名密钥，而是用 HKDF-SHA256（info `aimarket-hub/aid-pka-v2`）从中派生：无需保管新的秘密，
签收据和清单的 hub 密钥也从不签客户端的 nonce。`python -m aimarket_hub.aid_pka --key-path <hub 密钥>` 会打印
`k`、其 RFC 7638 keyid 和 TXT 值。`tests/test_aid_pka.py` 用按规范编写的验证器检查该证明。

## 位于反向代理之后

hub 前面的代理必须把这些路径转给它：`/.well-known/ard.json`、`/.well-known/ai-catalog.json`、`/.well-known/did.json`、`/.well-known/agent-card.json`、`/mcp/server-card`、`/.well-known/mcp/server-card.json`、`/.well-known/agent-marketplace`，以及 `/ard/` 和 `/ai-catalog/` 之下的一切。代理把卡片发到别处，会使文档中该卡片的 digest 出错；缺少 `/ard/` 则看不到注册表。

挂在路径下的 hub（`https://example.org/hub`）的文档位于 `/hub/.well-known/ard.json`。请用一次重定向把源站的 `/.well-known/ard.json` 指向它，如 [production-deployment.md](./production-deployment.md) 所示。这样的 hub 只有在源站的 `/.well-known/did.json` 指向它且设置了 `AIMARKET_DID_WEB_AT_ORIGIN=1` 时才签名；否则条目不签名。

## 一致性

本代码生成的 well-known 文档、嵌套目录、一页 `GET /agents`、搜索与 explore 的请求和响应以及一个错误，在每次运行测试时都按 ARD 1.0 的 JSON Schema（`ard-entry.schema.json`，以其为准）和 CDDL（`ard.cddl` 加 `ai-catalog.cddl`）校验（[`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py)）；被故意破坏的副本会被拒绝。所用的 CDDL 工具（cddl 0.12.14）无法处理原样发布的语法，因此 CDDL 检查使用改写后的等价形式；具体做法见 [`ard-conformance/`](./ard-conformance/)。

## 设置

| 变量 | 默认值 | 含义 |
|---|---|---|
| `AIMARKET_ARD_CACHE_S` | `60` | 以 ARD 条目形式保存目录的时间，过后重建。`0` 表示每次请求都重建。 |
| `AIMARKET_AID_PKA` | `1` | `0` 关闭 `/mcp` 上的 AID 端点证明。 |
| `AIMARKET_AID_DOMAINS` | 空 | 逗号分隔的域名；除 hub URL 的主机外，`/mcp` 还为这些域名签署绑定域名的证明。 |
| `AIMARKET_DID_WEB_AT_ORIGIN` | `0` | 挂在路径下、且源站把 `/.well-known/did.json` 转给它的 hub 设为 `1`：hub 随即以 `did:web:<host>` 签名（[production-deployment.zh.md](./production-deployment.zh.md)）。 |

well-known 文档每个进程只构建一次：它固定的每个文档在进程运行期间都不变。
