# ARD — каталог хаба для клиентов Agentic Resource Discovery

> **English:** [ard.md](./ard.md) · **Español:** [ard.es.md](./ard.es.md) · **Français:** [ard.fr.md](./ard.fr.md) · **中文:** [ard.zh.md](./ard.zh.md)
>
> Код: [`ard.py`](../aimarket_hub/ard.py) · [`hub_routes/ard.py`](../aimarket_hub/hub_routes/ard.py) · Тесты: [`tests/test_ard.py`](../tests/test_ard.py), [`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py) · Проверка по схеме: [`docs/ard-conformance/`](./ard-conformance/)

Agentic Resource Discovery (ARD) описывает, как агентные ресурсы (MCP-серверы, агенты, навыки,
данные) публикуют, находят и ищут в федерации реестров. Версия 1.0 вышла 17.12.2026
([спецификация](https://agenticresourcediscovery.org/spec/), репозиторий ards-project/ard-spec).
ARD начинался как Internet-Draft, поданные в рабочую группу IETF DAWN в октябре 2026 года;
ревизии -01 этих черновиков должны догнать 1.0.

В ARD 1.0 запись ARD — это запись каталога [AI Catalog](./ai-catalog.md), к которой могут быть
добавлены термины для поиска, прежде всего `representativeQueries`. Доверие — это `trustManifests`
из AI Catalog, а документ по well-known адресу — документ AI Catalog.

Каждый хаб отвечает в форматах ARD с версии 3.18.0, а в формате ARD 1.0 — с 3.24.0. Это ещё
одна дверь в тот же каталог, как двери MCP и A2A: в AIMarket Protocol v2 ничего не меняется.
Клиент ARD находит хаб и его возможности, а вызывает и платит по v2
(`POST /ai-market/v2/invoke`). Оплата, квитанции и допуск в федерацию к ARD не относятся и
остаются в v2.

## Что отдаёт хаб

| Путь | Метод | Что это |
|---|---|---|
| `/.well-known/ard.json` | GET, HEAD | Документ по well-known адресу: те же байты, что `/.well-known/ai-catalog.json`, `application/ai-catalog+json`. Кэшируется на час, с ETag. |
| `/` | HEAD, GET | Несёт `Link: <…/.well-known/ard.json>; rel="ard"` и `Link: <…/.well-known/ai-catalog.json>; rel="ai-catalog"`. |
| `/.well-known/did.json` | GET, HEAD | Документ `did:web`, который манифесты доверия называют автором (contributor) и подписантом. |
| `/ard/v1` | GET | Что реализует этот реестр (ARD этого не определяет; клиент может не читать). |
| `/ard/v1/search` | POST | Поиск: текст, фильтры, страницы. |
| `/ard/v1/explore` | POST | Подсчёт фасетов по тому, что выбрал запрос. |
| `/ard/v1/agents` | GET | Все записи в устойчивом порядке. |
| `/ard/v1/capability` | GET, HEAD | Дескриптор одной возможности: документ, на который указывает `url` записи. |

Все пути публичные и только для чтения.

## Документ по well-known адресу

ARD 1.0 (§5.1) велит клиентам читать и `/.well-known/ai-catalog.json`, и `/.well-known/ard.json`;
хаб отдаёт по обоим один и тот же документ. Его записи — собственные ресурсы хаба:

| Запись | `type` | `url` | Подписана; подпись привязана к |
|---|---|---|---|
| хаб как MCP-сервер | `application/mcp-server-card+json` | `<hub>/mcp/server-card` | `digest` |
| хаб как агент A2A | `application/a2a-agent-card+json` | `<hub>/.well-known/agent-card.json` | `digest` |
| что продаёт хаб | `application/ai-catalog+json` | `<hub>/ai-catalog/v1/capabilities.json` | `url` |
| реестр | `application/ai-registry+json` | `<hub>/ard/v1` | `url` |
| документ обнаружения AIMarket | `application/json` | `<hub>/.well-known/agent-marketplace` | `url` |

Запись MCP называет Server Card расширения MCP (SEP-2127): в ней эндпоинт — это поле
`remotes[].url`, которое клиент может сравнить с URI в записи AID домена. Старая карточка по
адресу `/.well-known/mcp/server-card.json` по-прежнему отдаётся для сканеров.

Digest — это SHA-256 байтов, которые хаб отдаёт по `url`; его берут через сам хаб при сборке
документа. У документа обнаружения digest нет: он переподписывается каждую минуту. В каждой
записи от двух до пяти `representativeQueries`.

Клиент, которому нужен каталог, идёт либо во вложенный каталог (запись с типом
`application/ai-catalog+json`, которую по §5.2 реестр должен прочитать), либо в запись реестра:
её `url` — базовый адрес API поиска (§5.3).

## Записи каталога

Реестр возвращает по одной записи на каждую возможность, которую продаёт хаб, — тот же набор,
что показывают двери HTTP, MCP и A2A: исполнимые, публичные, на продаваемом маршруте.

| Термин | Значение |
|---|---|
| `identifier` | `urn:air:<publisher>:<product_id>/<capability_id>` |
| `displayName` | отображаемое имя из каталога |
| `type` | `application/vnd.aimarket.capability+json` |
| `url` | `<hub>/ard/v1/capability?product_id=…&capability_id=…&source_hub=…` |
| `description` | описание возможности |
| `capabilities` | имя инструмента (имя инструмента MCP) |
| `version` | `version` из v2 (`v1`, если публикатор не задал) |
| `digest` | SHA-256 байтов дескриптора по `url` |
| `tags` | для федеративной строки — категории, которые объявляет её хаб |
| `extensions["dev.modelmarket.aimarket"]` | `protocol`, `product_id`, `capability_id`, `source_hub`, `price_per_call_usd` (десятичной строкой), `access_mode`, `invoke_url` |
| `trustManifests` | для возможности, которую публикует этот хаб; см. «Подписи» |

Идентификаторы следуют приложению C: `urn:air:<publisher>:<name>[:<kind>]`, для возможности,
которую публикует сам хаб: `<publisher>` — его хост. Возможность, скопированную у допущенного пира
или поставщика, публикует кто-то другой, а ARD 1.0 привязывает имя `urn:air` к домену публикатора
(§4.5.1), поэтому хаб называет её адресом у себя (`<hub>/ai-catalog/v1/ids/<hash>`, он
перенаправляет на дескриптор) и указывает публикатора в `publisher`; дверь AI Catalog использует
тот же идентификатор. Для своих возможностей `<name>` — это `product_id` и `capability_id` из v2 через `/`, так что
идентификатор без изменений превращается в вызов v2; `<kind>` не ставится. Символ, который
сломал бы имя (`:`, `/`, `?`, `#`, пробелы), внутри любой части кодируется через `%` с
заглавными шестнадцатеричными цифрами. До 3.24.0 части разделялись двоеточием, а ARD 1.0 читает
такое как name и kind. Такие имена были и у собственных ресурсов хаба с 3.18.0 по 3.26.2
(`urn:air:<host>:mcp:gateway`, `…:agent:a2a`, …); с 3.26.3 это `urn:air:<host>:mcp/gateway`,
`…:agent/a2a`, `…:registry/catalogue`, `…:catalog/capabilities` и `…:index/agent-marketplace`. Карточка
MCP-сервера указана и под прежним именем, с тем же типом, URL и digest и с `metadata.replacedBy`, где названа
текущая запись: на прежнее имя завязан публичный клиент. Эта запись уйдёт, когда клиент перейдёт. С 3.26.0, если публикатор — хаб, который кладёт в свой манифест v2 собственную подписанную запись этой возможности (`ard_entry`), и запись проверяется по ключу, закреплённому за ним этим хабом, хаб публикует возможность под `urn:air`-именем, URL, digest и подписью публикатора, как требует приложение C («сохранять в точности»); сам такую запись он не подписывает.

Дескриптор по `url` содержит то, что нужно покупателю, и ничего, что меняется само: схемы,
цену, запрос вызова (`POST <hub>/ai-market/v2/invoke` с `product_id`, `capability_id`,
`source_hub`, `input`), эндпоинт MCP и имя инструмента, ссылки на карточку A2A, подписанный
каталог v2 и документ обнаружения. Измеренные доли успеха, задержки и оценки доверия не
включены: они меняются каждые несколько минут, а запись закрепляет дескриптор digest-ом.

### Примеры запросов (`representativeQueries`)

Реестры ARD строят поисковый индекс по `representativeQueries` записи (§4.2: SHOULD, от двух до
пяти), поэтому запись без них трудно найти. Честно сказать, на что отвечает возможность, может
только её публикатор, поэтому хаб берёт примеры у публикатора и ни за кого не пишет их сам:

* продавец, который публикует в хаб, добавляет `representative_queries` в манифест
  `POST /ai-market/v2/supply/register`; хаб-пир или продавец указывает их у каждого инструмента
  своего подписанного манифеста (AIMarket Protocol v2, spec §3.1);
* хаб хранит до пяти строк простого текста по 3–160 символов, сжимает пробелы и убирает повторы;
  строку с управляющим символом, угловой скобкой или URL он отбрасывает, а не исправляет, а поле
  неверного вида даёт пустой список, но не отменяет весь манифест;
* хаб публикует их без изменений в своём манифесте v2 (и для федеративных строк), в записях
  реестра и в двери AI Catalog как `representativeQueries`; в результатах поиска их нет, как
  советует §5.3.2.

```json
{"product_id": "weather", "capability_id": "weather.now@v1", "…": "…",
 "representative_queries": ["weather in Berlin right now", "current temperature and wind for a city"]}
```

По ним ранжирует и собственный поиск хаба: запрос, близкий к одному из примеров возможности (общих слов не меньше половины), поднимает её, но только если с запросом совпадают и её собственные идентификатор, имя, описание или понятия, так что одним примером запрос не купить. Продавцам об этом напоминают: ответ `/supply/register` несёт `advice`, пока у возможности меньше двух примеров, `aimarket add --query` принимает их в командной строке, а `aimarket doctor` считает собственные инструменты хаба, у которых их ещё нет.

Собственные возможности хаба несут примеры, которые хаб написал как их публикатор (котировки eSIM
Tutu и Atli с 3.25.0); запись, публикатор которой примеров не дал, средство проверки соответствия
отмечает предупреждением.

## Подписи

Каждая запись, которую хаб публикует, несёт один манифест доверия
(ARD 1.0 §4.5) — тот же, что подписывает [дверь AI Catalog](./ai-catalog.md):

* `contributor` — `did:web:<host>`; он указывает на домен публикатора из `urn:air`
  идентификатора записи, то есть это манифест публикатора (§4.5.1). Документ DID по адресу
  `/.well-known/did.json` первым перечисляет Ed25519-ключ хаба — тот же, что документ обнаружения
  AIMarket публикует как `signer_public_key`.
* `subject` повторяет `identifier`, `type`, `digest` и `version` записи; у записи без digest он
  вместо этого указывает её `url` (AI Catalog, Subject Object): это адрес ресурса, а не его байты.
* `trustSchema` называет профиль подписи, по которому проверяется манифест (§4.5.2):
  `https://modelmarket.dev/ai-catalog/profiles/did-web-eddsa-v1`, версия `1`.
* `signature` — это `{signer, profile, issuedAt, jws}`: `signer` равен `contributor`; `jws` —
  отделённый компактный JWS (RFC 7515, приложение F) с заголовком
  `{"alg": "EdDSA", "kid": "did:web:<host>#hub-ed25519", "typ": "ai-catalog-trust-manifest+jws"}`
  над байтами JCS (RFC 8785) манифеста без `signature.jws`.

У записи, которую хаб скопировал у пира, манифеста доверия нет: этот хаб не её публикатор. Её
`publisher` называет хост пира.

Проверить результат поиска (Python, с `cryptography` и `rfc8785`):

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

## Поиск

**`POST /ard/v1/search`** принимает `{"query": {"@context", "text", "filter"}, "federation", "pageSize", "pageToken"}`.

* `query.text` обязателен, до 2000 символов. Он идёт через собственный поиск каталога хаба
  (лексический и многоязычное совпадение понятий по EN, RU, ES, FR и ZH), так что порядок тот же,
  что даёт `/ai-market/v2/search`.
* Результат — это сама запись, рядом с её терминами стоят `score` и `source`; `version` и
  `trustManifests` на месте, так что клиент может проверить подпись на том результате, который
  у него в руках.
* `source` у каждого результата — базовый адрес этого реестра (`<hub>/ard/v1`): хаб отвечает из
  своего индекса и никуда не пересылает запрос.
* `score` — релевантность этого поиска в шкале 0..100. Она ранжирует текст, а не качество или
  безопасность.
* Ключи `filter` (§5.3.1); значение — строка или массив строк; значения одного ключа — ИЛИ,
  ключи — И:
  * ключи-термины: `type`, `tags`, `capabilities`, `identifier`, `version`, `displayName`, `url`,
    `digest`;
  * производный ключ `publisher` — `<publisher>` из URN;
  * ключи-пути: запрос JSONPath (RFC 9535) в профиле путей фильтра ARD, из селекторов имени и
    `*`, например `$.trustManifests[*].contributor` или
    `$.extensions['dev.modelmarket.aimarket'].access_mode`. Путь вне профиля (потомки, селекторы
    фильтра, индекса, среза) отклоняется с 400.

  Идентификаторы и значения по путям сравниваются точно, типы медиа и домены публикатора — без
  учёта регистра. Любой другой ключ отклоняется с 400: молча пропущенный фильтр вернул бы то,
  что клиент просил исключить. `query.@context` принимается; именованных пространств этот реестр
  не индексирует.
* `pageSize` по умолчанию 10, не больше 100. `pageToken` привязан к запросу, который его выдал;
  с другим запросом он отклоняется. Больше 100 отклоняется с 400 (максимум OpenAPI).
* `federation`: хаб копирует каталоги допущенных пиров (федерация AIMarket), поэтому `auto` и
  `none` оба отвечают из локального индекса, где записи допущенных пиров уже есть. Запросы
  никуда не пересылаются. `referrals` пока добавляет пустой список `referrals`.
* У каждого идентификатора здесь одна запись, так что последняя версия (§4.6) — она и есть.

**`POST /ard/v1/explore`** принимает `{"query": {…}, "resultType": {"facets": [{"field", "limit", "minCount"}]}}`.
`query.text` здесь необязателен. Поле фасета — `type`, `tags`, `capabilities`, `publisher`,
`version` или ключ-путь.

**`GET /ard/v1/agents`** возвращает `{"items": […], "total": n, "pageToken": …}`.

* `filter` принимает выражение из приложения A: условия `field = 'value'` через `AND`, в значении
  можно перечислить варианты через запятую (ИЛИ). Поля: `displayName` (подстрока без учёта
  регистра), `type`, `publisherId`, `identifier`, `version`, `tags`, `capabilities`.
  `createdAfter` и `updatedAfter` отклоняются: такого времени у записей нет.
* `orderBy` — `identifier` (по умолчанию) или `displayName`, можно с `DESC`.
* Параметр запроса с именем ключа-термина (`?capabilities=a&capabilities=b`) тоже фильтрует, как
  до 3.24.0.
* `pageSize` по умолчанию 20, не больше 100. Больше 100 отклоняется с 400 (максимум OpenAPI).

Ошибки — объект `Error` из ARD, `{"errorCode", "message"}`, как `application/json`:
`INVALID_ARGUMENT` (400), `NOT_FOUND` (404), `METHOD_NOT_ALLOWED` (405, с `Allow`),
`INTERNAL_ERROR` (500) — для любого запроса под `/ard/v1`.

## От записи к вызову

```bash
curl -s https://modelmarket.dev/.well-known/ard.json
curl -s -X POST https://modelmarket.dev/ard/v1/search \
  -H 'Content-Type: application/json' \
  -d '{"query": {"text": "weather in Paris"}, "pageSize": 3}'
curl -s '<the url of a result>'      # the descriptor: its "invoke" member is the v2 request
```

`invoke.body` дескриптора — запрос вызова v2 с пустым `input`; заполните его и платите, как за
любой вызов v2 ([agent-first-call.md](./agent-first-call.md)).

## Ограничения

* **Тип медиа возможности не зарегистрирован.** `application/vnd.aimarket.capability+json` —
  вендорский тип; в ARD нет типа для одной вызываемой возможности за шлюзом, только для целого
  MCP-сервера или агента A2A.
* **Нет семантического векторного поиска и нет referrals.** Хаб отвечает тем поиском по каталогу,
  который у него уже есть.
* **Скопированная запись идёт не под собственным идентификатором пира.** Хаб называет её у себя;
  клиент, которому нужна подписанная запись публикатора, спрашивает самого публикатора. С 3.26.0 — идёт, если хаб-пир передаёт свою подписанную запись (`ard_entry`) и она проверяется.
* **Хаб не в корне https-источника** (с префиксом пути, с портом или по http в разработке) не
  имеет пригодной идентичности `did:web`: его записи отдаются без подписи. Хаб под путём может подписывать: см. `AIMARKET_DID_WEB_AT_ORIGIN` в «Настройках».
* **Профиль подписи — EdDSA.** ARD 1.0 оставляет алгоритм фреймворку, который объявляет манифест;
  верификатор, знающий только ES256, эти подписи не проверит.

## Доказательство эндпоинта AID

MCP-эндпоинт `/mcp` отвечает на запросы доказательства эндпоинта Agent Identity & Discovery (AID v2.1.1,
приложение B). Домен, который называет эндпоинт и ключ в своей TXT-записи `_agent`, как modelmarket.dev:

```
_agent.modelmarket.dev. 600 IN TXT "v=aid2;u=https://modelmarket.dev/mcp;p=mcp;a=none;s=AIMarket hub: search and call agent tools;k=H_pv7n0l5b3o5SgCFPaAhm-K1flFG-Dim16mHmclqaM"
```

даёт клиенту проверить, что эндпоинт, до которого он дошёл, владеет этим ключом. Запрос с
`Accept-Signature: aid-pka=(…);…;nonce="…";tag="aid-pka-v2"` получает обычный ответ и в нём `Signature-Input`,
`Signature` (Ed25519 над компонентами RFC 9421: метод, URI, хост, статус; действует 60 секунд) и
`Cache-Control: no-store`. С заголовком `AID-Domain` подпись покрывает и этот домен (привязка к домену) — для хоста
из адреса хаба и доменов из `AIMARKET_AID_DOMAINS`; на любой другой домен — 403 без подписи. Запрос без
`Accept-Signature` получает прежний ответ. Подписываются URI и хост из адреса хаба, как их видит клиент, а не
прокси.

Это не ключ подписи хаба. Он выводится из него через HKDF-SHA256 (info `aimarket-hub/aid-pka-v2`): нового секрета
хранить не нужно, а ключ хаба, которым подписаны квитанции и манифесты, никогда не подписывает nonce клиента.
`python -m aimarket_hub.aid_pka --key-path <ключ хаба>` печатает `k`, его keyid по RFC 7638 и значение TXT.
`tests/test_aid_pka.py` проверяет доказательство верификатором, написанным по спецификации.

## За обратным прокси

Прокси перед хабом должен пропускать к нему пути `/.well-known/ard.json`, `/.well-known/ai-catalog.json`,
`/.well-known/did.json`, `/.well-known/agent-card.json`, `/mcp/server-card`, `/.well-known/mcp/server-card.json`,
`/.well-known/agent-marketplace` и всё под `/ard/` и `/ai-catalog/`. Карточка, которую прокси отправит в другое
место, делает её digest в документе неверным, а без `/ard/` не виден реестр.

У хаба под путём (`https://example.org/hub`) документ лежит по адресу `/hub/.well-known/ard.json`. На
`/.well-known/ard.json` источника отвечайте одним перенаправлением туда, как показывает
[production-deployment.md](./production-deployment.md). Такой хаб подписывает записи, только если `/.well-known/did.json` источника ведёт к нему
и задано `AIMARKET_DID_WEB_AT_ORIGIN=1`; иначе записи без подписи.

## Соответствие схеме

Документ по well-known адресу, вложенный каталог, страница `GET /agents`, запросы и ответы поиска
и explore, а также ошибка, которые выдаёт этот код, проходят проверку JSON Schema из ARD 1.0
(`ard-entry.schema.json`, она главная) и его CDDL (`ard.cddl` вместе с `ai-catalog.cddl`) при каждом
прогоне тестов ([`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py)); испорченные
копии отклоняются. Инструмент CDDL (cddl 0.12.14) не может обработать грамматику в опубликованном
виде, поэтому проверка CDDL идёт по равносильной переписанной форме; как именно —
в [`ard-conformance/`](./ard-conformance/).

## Настройки

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `AIMARKET_ARD_CACHE_S` | `60` | Сколько каталог в виде записей ARD хранится между пересборками. `0` — пересборка на каждый запрос. |
| `AIMARKET_AID_PKA` | `1` | `0` выключает доказательство эндпоинта AID на `/mcp`. |
| `AIMARKET_AID_DOMAINS` | пусто | Домены через запятую, для которых `/mcp` подписывает и привязанное к домену доказательство, кроме хоста из адреса хаба. |
| `AIMARKET_DID_WEB_AT_ORIGIN` | `0` | `1` для хаба под путём, источник которого направляет на него `/.well-known/did.json`: тогда хаб подписывает как `did:web:<host>` ([production-deployment.ru.md](./production-deployment.ru.md)). |

Документ по well-known адресу собирается один раз за процесс: каждый документ, который он
закрепляет, не меняется, пока процесс работает.
