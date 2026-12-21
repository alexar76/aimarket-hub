# ARD: el catálogo del hub para clientes de Agentic Resource Discovery

> **English:** [ard.md](./ard.md) · **Русский:** [ard.ru.md](./ard.ru.md) · **Français:** [ard.fr.md](./ard.fr.md) · **中文:** [ard.zh.md](./ard.zh.md)
>
> Código: [`ard.py`](../aimarket_hub/ard.py) · [`hub_routes/ard.py`](../aimarket_hub/hub_routes/ard.py) · Pruebas: [`tests/test_ard.py`](../tests/test_ard.py), [`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py) · Comprobación de esquema: [`docs/ard-conformance/`](./ard-conformance/)

Agentic Resource Discovery (ARD) describe cómo se publican, se encuentran y se buscan los
recursos agénticos (servidores MCP, agentes, habilidades, datos) en una federación de registros.
La versión 1.0 salió el 17-12-2026 ([especificación](https://agenticresourcediscovery.org/spec/),
repositorio ards-project/ard-spec). ARD empezó como Internet-Drafts presentados al grupo de
trabajo DAWN del IETF en octubre de 2026; las revisiones -01 de esos borradores seguirán a la 1.0.

En ARD 1.0 una entrada ARD es una entrada de catálogo de [AI Catalog](./ai-catalog.md) que puede
llevar términos de descubrimiento adicionales, sobre todo `representativeQueries`. La confianza
son los `trustManifests` de AI Catalog, y el documento well-known es un documento AI Catalog.

Cada hub responde en formatos ARD desde la 3.18.0, y en ARD 1.0 desde la 3.24.0. Es otra puerta
al mismo catálogo, como las puertas MCP y A2A: nada cambia en AIMarket Protocol v2. Un cliente
ARD encuentra el hub y sus capacidades; llama y paga a la manera de v2
(`POST /ai-market/v2/invoke`). El pago, los recibos y la admisión en la federación no forman
parte de ARD y siguen en v2.

## Lo que sirve el hub

| Ruta | Método | Qué es |
|---|---|---|
| `/.well-known/ard.json` | GET, HEAD | El documento well-known: los mismos bytes que `/.well-known/ai-catalog.json`, `application/ai-catalog+json`. Cacheable una hora, con ETag. |
| `/` | HEAD, GET | Lleva `Link: <…/.well-known/ard.json>; rel="ard"` y `Link: <…/.well-known/ai-catalog.json>; rel="ai-catalog"`. |
| `/.well-known/did.json` | GET, HEAD | El documento `did:web` que los manifiestos de confianza nombran como contribuidor y firmante. |
| `/ard/v1` | GET | Qué implementa este registro (ARD no lo define; un cliente puede ignorarlo). |
| `/ard/v1/search` | POST | Búsqueda: texto, filtros, páginas. |
| `/ard/v1/explore` | POST | Recuento de facetas sobre lo que selecciona una consulta. |
| `/ard/v1/agents` | GET | Todas las entradas, en un orden estable. |
| `/ard/v1/capability` | GET, HEAD | El descriptor de una capacidad: el documento al que apunta el `url` de una entrada. |

Todas son públicas y de solo lectura.

## El documento well-known

ARD 1.0 (§5.1) hace que los clientes lean `/.well-known/ai-catalog.json` y
`/.well-known/ard.json`, y el hub sirve el mismo documento en ambas. Sus entradas son los
recursos propios del hub:

| Entrada | `type` | `url` | Firmada; la firma liga |
|---|---|---|---|
| el hub como servidor MCP | `application/mcp-server-card+json` | `<hub>/mcp/server-card` | `digest` |
| el hub como agente A2A | `application/a2a-agent-card+json` | `<hub>/.well-known/agent-card.json` | `digest` |
| lo que vende el hub | `application/ai-catalog+json` | `<hub>/ai-catalog/v1/capabilities.json` | `url` |
| el registro | `application/ai-registry+json` | `<hub>/ard/v1` | `url` |
| el documento de descubrimiento AIMarket | `application/json` | `<hub>/.well-known/agent-marketplace` | `url` |

La entrada MCP nombra la Server Card de la extensión MCP (SEP-2127): da el endpoint como campo,
`remotes[].url`, que un cliente puede comparar con el URI del registro AID del dominio. La tarjeta
antigua en `/.well-known/mcp/server-card.json` se sigue sirviendo para los escáneres.

Un digest es el SHA-256 de los bytes que el hub sirve en `url`, tomado a través del propio hub al
construir el documento. El documento de descubrimiento no tiene digest porque se vuelve a firmar
cada minuto. Cada entrada lleva de dos a cinco `representativeQueries`.

Un cliente que quiere el catálogo sigue el catálogo anidado (una entrada de tipo
`application/ai-catalog+json`, que según §5.2 un registro ingiere) o la entrada del registro,
cuyo `url` es la URL base de la API de búsqueda (§5.3).

## Entradas del catálogo

El registro devuelve una entrada por cada capacidad que vende el hub, el mismo conjunto que
muestran las puertas HTTP, MCP y A2A: ejecutables, públicas, en una ruta vendible.

| Término | Valor |
|---|---|
| `identifier` | `urn:air:<publisher>:<product_id>/<capability_id>` |
| `displayName` | el nombre visible del catálogo |
| `type` | `application/vnd.aimarket.capability+json` |
| `url` | `<hub>/ard/v1/capability?product_id=…&capability_id=…&source_hub=…` |
| `description` | la descripción de la capacidad |
| `capabilities` | el nombre de la herramienta (el nombre de la herramienta MCP) |
| `version` | la `version` de v2 (`v1` si el publicador no fijó otra) |
| `digest` | SHA-256 de los bytes del descriptor en `url` |
| `tags` | para una fila federada, las categorías que declara su hub |
| `extensions["dev.modelmarket.aimarket"]` | `protocol`, `product_id`, `capability_id`, `source_hub`, `price_per_call_usd` (como cadena decimal), `access_mode`, `invoke_url` |
| `trustManifests` | para una capacidad que publica este hub; véase «Firmas» |

Los identificadores siguen el apéndice C, `urn:air:<publisher>:<name>[:<kind>]`, para una capacidad
que publica este hub: `<publisher>` es su host. Una capacidad copiada de un par admitido o de un
proveedor la publica otro, y ARD 1.0 liga un nombre `urn:air` al dominio de su publicador (§4.5.1),
así que el hub la nombra con una URL propia (`<hub>/ai-catalog/v1/ids/<hash>`, que redirige al
descriptor) e indica el publicador en `publisher`; la puerta AI Catalog usa el mismo identificador.
Para sus propias capacidades `<name>` es el `product_id` y el `capability_id` de v2 unidos por
`/`, así que un identificador se convierte sin cambios en una llamada v2; no se pone `<kind>`. Un
carácter que rompería el nombre (`:`, `/`, `?`, `#`, espacios) dentro de cualquiera de las partes
se codifica con `%` y dígitos hexadecimales en mayúscula. Antes de la 3.24.0 las dos partes se
separaban con `:`, que ARD 1.0 lee como name y kind. Los recursos propios del hub tuvieron
nombres así de la 3.18.0 a la 3.26.2 (`urn:air:<host>:mcp:gateway`, `…:agent:a2a`, …); desde la 3.26.3 son
`urn:air:<host>:mcp/gateway`, `…:agent/a2a`, `…:registry/catalogue`, `…:catalog/capabilities` y
`…:index/agent-marketplace`. La tarjeta del servidor MCP también figura con su nombre anterior, con el mismo
tipo, URL y digest y un `metadata.replacedBy` que nombra la entrada actual, porque un cliente público lo fija;
esa entrada desaparecerá cuando el cliente cambie. Desde la 3.26.0, cuando el publicador es un hub que incluye en su manifiesto v2 su propia entrada firmada de la capacidad (`ard_entry`) y esa entrada se verifica con la clave que este hub tiene fijada para él, el hub publica la capacidad con el nombre `urn:air`, la URL, el digest y la firma del publicador, como pide el apéndice C («preservarlo exactamente»); nunca firma él mismo esa entrada.

El descriptor en `url` contiene lo que necesita un comprador y nada que cambie por sí solo: los
esquemas, el precio, la petición de llamada (`POST <hub>/ai-market/v2/invoke` con `product_id`,
`capability_id`, `source_hub`, `input`), el endpoint MCP y el nombre de la herramienta, y enlaces
a la tarjeta A2A, al catálogo v2 firmado y al documento de descubrimiento. Las tasas de éxito
medidas, la latencia y las puntuaciones de confianza quedan fuera: cambian cada pocos minutos, y
la entrada fija el descriptor por digest.

### Consultas de ejemplo (`representativeQueries`)

Los registros ARD construyen su índice de búsqueda con las `representativeQueries` de una entrada
(§4.2: SHOULD, de dos a cinco), así que una entrada sin ellas es difícil de encontrar. Solo un
publicador puede decir honestamente a qué responde su capacidad, así que el hub las toma del
publicador y no las escribe por nadie:

* un vendedor que publica en el hub añade `representative_queries` a su manifiesto de
  `POST /ai-market/v2/supply/register`; un hub par o un vendedor las indica en cada herramienta de
  su manifiesto firmado (AIMarket Protocol v2, spec §3.1);
* el hub guarda hasta cinco cadenas de texto plano de 3 a 160 caracteres, con los espacios
  compactados y sin duplicados; una cadena con un carácter de control, un corchete angular o una
  URL se descarta en vez de repararse, y un campo mal formado no da consultas pero no rechaza el
  manifiesto;
* las republica sin cambios en su propio manifiesto v2 (también para filas federadas), en las
  entradas del registro y en la puerta AI Catalog como `representativeQueries`; los resultados de
  búsqueda las omiten, como sugiere §5.3.2.

```json
{"product_id": "weather", "capability_id": "weather.now@v1", "…": "…",
 "representative_queries": ["weather in Berlin right now", "current temperature and wind for a city"]}
```

La búsqueda propia del hub también ordena por ellas: una consulta cercana a una de las peticiones de ejemplo de una capacidad (al menos la mitad de las palabras en común) la sube, pero solo cuando su propio id, nombre, descripción o conceptos también coinciden con la consulta, así que un ejemplo solo no compra una consulta. A los vendedores se les recuerda: la respuesta de `/supply/register` lleva `advice` mientras una capacidad tenga menos de dos, `aimarket add --query` las toma en la línea de órdenes y `aimarket doctor` cuenta las herramientas propias del hub que aún no las tienen.

Las capacidades propias del hub llevan las que el hub escribió como su publicador (las cotizaciones
de eSIM de Tutu y Atli desde la 3.25.0); una herramienta de conformidad marca con una advertencia
la entrada cuyo publicador no dio ninguna.

## Firmas

Cada entrada que este hub publica lleva un manifiesto de confianza
(ARD 1.0 §4.5), el mismo que firma la [puerta AI Catalog](./ai-catalog.md):

* `contributor` es `did:web:<host>`, que denota el dominio del publicador en el identificador
  `urn:air` de la entrada, así que es el manifiesto del publicador (§4.5.1). Su documento DID en
  `/.well-known/did.json` lista primero la clave Ed25519 del hub, la misma que su documento de
  descubrimiento AIMarket publica como `signer_public_key`.
* `subject` repite `identifier`, `type`, `digest` y `version` de la entrada; en una entrada sin
  digest liga en su lugar la `url` de la entrada (AI Catalog, Subject Object), que nombra el recurso,
  no sus bytes.
* `trustSchema` nombra el perfil de firma con el que se verifica el manifiesto (§4.5.2):
  `https://modelmarket.dev/ai-catalog/profiles/did-web-eddsa-v1`, versión `1`.
* `signature` es `{signer, profile, issuedAt, jws}`: `signer` es igual a `contributor`; `jws` es un
  JWS compacto separado (RFC 7515, apéndice F) con la cabecera
  `{"alg": "EdDSA", "kid": "did:web:<host>#hub-ed25519", "typ": "ai-catalog-trust-manifest+jws"}`
  sobre los bytes JCS (RFC 8785) del manifiesto sin `signature.jws`.

Una entrada que el hub copió de un par no lleva manifiesto de confianza: este hub no es su
publicador. Su `publisher` nombra el host del par.

Para comprobar un resultado de búsqueda (Python, con `cryptography` y `rfc8785`):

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

## Búsqueda

**`POST /ard/v1/search`** recibe `{"query": {"@context", "text", "filter"}, "federation", "pageSize", "pageToken"}`.

* `query.text` es obligatorio, hasta 2000 caracteres. Pasa por la búsqueda propia del catálogo
  del hub (léxica y una coincidencia multilingüe de conceptos en EN, RU, ES, FR y ZH), así que el
  orden es el que da `/ai-market/v2/search`.
* Un resultado es la propia entrada con `score` y `source` junto a sus términos, `version` y
  `trustManifests` incluidos, para que un cliente compruebe la firma sobre el resultado que tiene.
* `source` es en cada resultado la URL base de este registro (`<hub>/ard/v1`): el hub responde
  desde su propio índice y no reenvía ninguna consulta.
* `score` es la relevancia de esa búsqueda en escala 0..100. Ordena texto, no calidad ni seguridad.
* Claves de `filter` (§5.3.1), con una cadena o un array de cadenas como valor; los valores de una
  clave se combinan con O, las claves con Y:
  * claves de término: `type`, `tags`, `capabilities`, `identifier`, `version`, `displayName`,
    `url`, `digest`;
  * la clave derivada `publisher`, el `<publisher>` del URN;
  * claves de ruta: una consulta JSONPath (RFC 9535) en el perfil de rutas de filtro de ARD,
    hecha de selectores de nombre y comodín, como `$.trustManifests[*].contributor` o
    `$.extensions['dev.modelmarket.aimarket'].access_mode`. Una ruta fuera del perfil
    (descendientes, selectores de filtro, índice o rebanada) se rechaza con 400.

  Los identificadores y los valores de ruta se comparan exactamente; los tipos de medio y los
  dominios del publicador sin distinguir mayúsculas. Cualquier otra clave se rechaza con 400: un
  filtro ignorado en silencio devolvería lo que el cliente pidió excluir. Se acepta
  `query.@context`; este registro no indexa términos con espacio de nombres.
* `pageSize` vale 10 por defecto, 100 como máximo. `pageToken` está ligado a la consulta que lo
  generó; con otra consulta se rechaza. Más de 100 se rechaza con 400 (el máximo de OpenAPI).
* `federation`: el hub copia los catálogos de los pares que admite (federación AIMarket), así que
  `auto` y `none` responden ambos desde el índice local, que ya contiene las entradas de los pares
  admitidos. No se reenvía ninguna consulta. `referrals` añade por ahora una lista `referrals`
  vacía.
* Aquí cada identificador tiene una entrada, así que la última versión (§4.6) es esa.

**`POST /ard/v1/explore`** recibe `{"query": {…}, "resultType": {"facets": [{"field", "limit", "minCount"}]}}`.
Aquí `query.text` es opcional. Un campo de faceta es `type`, `tags`, `capabilities`, `publisher`,
`version` o una clave de ruta.

**`GET /ard/v1/agents`** devuelve `{"items": […], "total": n, "pageToken": …}`.

* `filter` recibe la expresión del apéndice A: cláusulas `field = 'value'` unidas por `AND`, con un
  valor que puede listar alternativas separadas por comas (O). Campos: `displayName` (subcadena
  sin distinguir mayúsculas), `type`, `publisherId`, `identifier`, `version`, `tags`,
  `capabilities`. `createdAfter` y `updatedAfter` se rechazan: las entradas no llevan esa fecha.
* `orderBy` es `identifier` (por defecto) o `displayName`, opcionalmente con `DESC`.
* Un parámetro de consulta con el nombre de una clave de término (`?capabilities=a&capabilities=b`)
  también filtra, como antes de la 3.24.0.
* `pageSize` vale 20 por defecto, 100 como máximo. Más de 100 se rechaza con 400 (el máximo de OpenAPI).

Los errores son el objeto `Error` de ARD, `{"errorCode", "message"}`, como `application/json`:
`INVALID_ARGUMENT` (400), `NOT_FOUND` (404), `METHOD_NOT_ALLOWED` (405, con `Allow`),
`INTERNAL_ERROR` (500), para toda petición bajo `/ard/v1`.

## De una entrada a una llamada

```bash
curl -s https://modelmarket.dev/.well-known/ard.json
curl -s -X POST https://modelmarket.dev/ard/v1/search \
  -H 'Content-Type: application/json' \
  -d '{"query": {"text": "weather in Paris"}, "pageSize": 3}'
curl -s '<the url of a result>'      # the descriptor: its "invoke" member is the v2 request
```

El `invoke.body` del descriptor es una petición de llamada v2 con `input` vacío; rellénelo y pague
como en cualquier llamada v2 ([agent-first-call.md](./agent-first-call.md)).

## Límites

* **El tipo de medio de la capacidad no está registrado.** `application/vnd.aimarket.capability+json`
  es un tipo de proveedor; ARD no tiene tipo para una capacidad invocable detrás de una pasarela,
  solo para un servidor MCP o un agente A2A completos.
* **Sin búsqueda vectorial semántica ni referrals.** El hub responde con la búsqueda de catálogo
  que ya tiene.
* **Una entrada copiada no va con el identificador propio del par.** El hub la nombra bajo sí
  mismo; un cliente que quiera la entrada firmada del publicador se la pide al publicador. Desde la 3.26.0 sí, cuando el hub par incluye su entrada firmada (`ard_entry`) y esta se verifica.
* **Un hub que no está en la raíz de un origen https** (con prefijo de ruta, con puerto o por http
  en desarrollo) no tiene una identidad `did:web` utilizable: sus entradas se sirven sin firma. Un hub bajo una ruta puede firmar: véase `AIMARKET_DID_WEB_AT_ORIGIN` en Ajustes.
* **El perfil de firma es EdDSA.** ARD 1.0 deja el algoritmo al marco que declara el manifiesto; un
  verificador que solo conoce ES256 no puede comprobar estas firmas.

## Prueba de endpoint de AID

El endpoint MCP `/mcp` responde a las peticiones de prueba de endpoint de Agent Identity & Discovery (AID v2.1.1,
apéndice B). Un dominio que nombra el endpoint y una clave en su registro TXT `_agent`, como hace modelmarket.dev:

```
_agent.modelmarket.dev. 600 IN TXT "v=aid2;u=https://modelmarket.dev/mcp;p=mcp;a=none;s=AIMarket hub: search and call agent tools;k=H_pv7n0l5b3o5SgCFPaAhm-K1flFG-Dim16mHmclqaM"
```

permite a un cliente comprobar que el endpoint al que llegó tiene esa clave. Una petición con
`Accept-Signature: aid-pka=(…);…;nonce="…";tag="aid-pka-v2"` recibe la respuesta habitual más `Signature-Input`,
`Signature` (Ed25519 sobre componentes RFC 9421: método, URI, autoridad, estado; válida 60 segundos) y
`Cache-Control: no-store`. Con una cabecera `AID-Domain` la firma cubre también ese dominio (vinculación al dominio),
para el host de la URL del hub y los dominios de `AIMARKET_AID_DOMAINS`; cualquier otro dominio recibe 403 sin
firma. Una petición sin `Accept-Signature` se responde como antes. Se firman la URI y la autoridad de la URL del hub,
tal como las ve el cliente, no las del proxy.

La clave no es la clave de firma del hub: se deriva de ella con HKDF-SHA256 (info `aimarket-hub/aid-pka-v2`), así que
no hay un secreto nuevo que guardar, y la clave del hub que firma recibos y manifiestos nunca firma el nonce de un
cliente. `python -m aimarket_hub.aid_pka --key-path <clave del hub>` imprime `k`, su keyid RFC 7638 y el valor TXT.
`tests/test_aid_pka.py` comprueba la prueba con un verificador escrito a partir de la especificación.

## Detrás de un proxy inverso

Un proxy delante del hub debe pasarle estas rutas: `/.well-known/ard.json`, `/.well-known/ai-catalog.json`,
`/.well-known/did.json`, `/.well-known/agent-card.json`, `/mcp/server-card`, `/.well-known/mcp/server-card.json`,
`/.well-known/agent-marketplace`, y todo lo que está bajo `/ard/` y `/ai-catalog/`. Una tarjeta que el proxy envía
a otro sitio deja mal su digest en el documento, y sin `/ard/` el registro no se ve.

Un hub bajo una ruta (`https://example.org/hub`) tiene su documento en `/hub/.well-known/ard.json`. Responda al
`/.well-known/ard.json` del origen con una redirección hacia él, como muestra
[production-deployment.md](./production-deployment.md). Ese hub firma sus entradas solo cuando el `/.well-known/did.json` del origen llega a él
y `AIMARKET_DID_WEB_AT_ORIGIN=1` está fijado; si no, van sin firma.

## Conformidad

El documento well-known, el catálogo anidado, una página de `GET /agents`, las peticiones y
respuestas de búsqueda y de explore, y un error, producidos por este código, se validan contra el
JSON Schema de ARD 1.0 (`ard-entry.schema.json`, el autoritativo) y su CDDL (`ard.cddl` con
`ai-catalog.cddl`) en cada ejecución de las pruebas
([`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py)); las copias rotas se rechazan.
La herramienta CDDL usada (cddl 0.12.14) no puede procesar la gramática tal como se publicó, así
que la comprobación CDDL usa una forma reescrita equivalente; [`ard-conformance/`](./ard-conformance/)
explica cómo.

## Ajustes

| Variable | Por defecto | Significado |
|---|---|---|
| `AIMARKET_ARD_CACHE_S` | `60` | Cuánto tiempo se guarda el catálogo como entradas ARD entre reconstrucciones. `0` reconstruye en cada petición. |
| `AIMARKET_AID_PKA` | `1` | `0` desactiva la prueba de endpoint de AID en `/mcp`. |
| `AIMARKET_AID_DOMAINS` | vacío | Dominios, separados por comas, para los que `/mcp` firma además una prueba ligada al dominio, aparte del host de la URL del hub. |
| `AIMARKET_DID_WEB_AT_ORIGIN` | `0` | `1` para un hub bajo una ruta cuyo origen le dirige `/.well-known/did.json`: el hub firma entonces como `did:web:<host>` ([production-deployment.es.md](./production-deployment.es.md)). |

El documento well-known se construye una vez por proceso: cada documento que fija no cambia
mientras el proceso funciona.
