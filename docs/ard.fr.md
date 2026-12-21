# ARD : le catalogue du hub pour les clients d’Agentic Resource Discovery

> **English:** [ard.md](./ard.md) · **Русский:** [ard.ru.md](./ard.ru.md) · **Español:** [ard.es.md](./ard.es.md) · **中文:** [ard.zh.md](./ard.zh.md)
>
> Code : [`ard.py`](../aimarket_hub/ard.py) · [`hub_routes/ard.py`](../aimarket_hub/hub_routes/ard.py) · Tests : [`tests/test_ard.py`](../tests/test_ard.py), [`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py) · Vérification de schéma : [`docs/ard-conformance/`](./ard-conformance/)

Agentic Resource Discovery (ARD) décrit comment des ressources agentiques (serveurs MCP, agents,
compétences, données) sont publiées, trouvées et recherchées dans une fédération de registres.
La version 1.0 est sortie le 17/12/2026 ([spécification](https://agenticresourcediscovery.org/spec/),
dépôt ards-project/ard-spec). ARD a commencé comme Internet-Drafts soumis au groupe de travail
DAWN de l’IETF en octobre 2026 ; les révisions -01 de ces brouillons doivent suivre la 1.0.

Dans ARD 1.0, une entrée ARD est une entrée de catalogue [AI Catalog](./ai-catalog.md) qui peut
porter des termes de découverte supplémentaires, avant tout `representativeQueries`. La confiance
passe par les `trustManifests` d’AI Catalog, et le document well-known est un document AI Catalog.

Chaque hub répond dans les formats ARD depuis la 3.18.0, et en ARD 1.0 depuis la 3.24.0. C’est une
autre porte vers le même catalogue, comme les portes MCP et A2A : rien ne change dans AIMarket
Protocol v2. Un client ARD trouve le hub et ses capacités ; il appelle et paie à la manière v2
(`POST /ai-market/v2/invoke`). Le paiement, les reçus et l’admission dans la fédération ne font
pas partie d’ARD et restent dans v2.

## Ce que sert le hub

| Chemin | Méthode | Ce que c’est |
|---|---|---|
| `/.well-known/ard.json` | GET, HEAD | Le document well-known : les mêmes octets que `/.well-known/ai-catalog.json`, `application/ai-catalog+json`. Cacheable une heure, avec un ETag. |
| `/` | HEAD, GET | Porte `Link: <…/.well-known/ard.json>; rel="ard"` et `Link: <…/.well-known/ai-catalog.json>; rel="ai-catalog"`. |
| `/.well-known/did.json` | GET, HEAD | Le document `did:web` que les manifestes de confiance nomment comme contributeur et signataire. |
| `/ard/v1` | GET | Ce que ce registre implémente (non défini par ARD ; un client peut l’ignorer). |
| `/ard/v1/search` | POST | Recherche : texte, filtres, pages. |
| `/ard/v1/explore` | POST | Comptes de facettes sur ce qu’une requête sélectionne. |
| `/ard/v1/agents` | GET | Toutes les entrées, dans un ordre stable. |
| `/ard/v1/capability` | GET, HEAD | Le descripteur d’une capacité : le document vers lequel pointe le `url` d’une entrée. |

Tous sont publics et en lecture seule.

## Le document well-known

ARD 1.0 (§5.1) fait lire aux clients `/.well-known/ai-catalog.json` et `/.well-known/ard.json`, et le
hub sert le même document aux deux adresses. Ses entrées sont les ressources propres du hub :

| Entrée | `type` | `url` | Signée ; la signature lie |
|---|---|---|---|
| le hub comme serveur MCP | `application/mcp-server-card+json` | `<hub>/mcp/server-card` | `digest` |
| le hub comme agent A2A | `application/a2a-agent-card+json` | `<hub>/.well-known/agent-card.json` | `digest` |
| ce que vend le hub | `application/ai-catalog+json` | `<hub>/ai-catalog/v1/capabilities.json` | `url` |
| le registre | `application/ai-registry+json` | `<hub>/ard/v1` | `url` |
| le document de découverte AIMarket | `application/json` | `<hub>/.well-known/agent-marketplace` | `url` |

L’entrée MCP nomme la Server Card de l’extension MCP (SEP-2127) : elle donne l’endpoint comme champ,
`remotes[].url`, qu’un client peut comparer à l’URI de l’enregistrement AID du domaine. L’ancienne
carte à `/.well-known/mcp/server-card.json` reste servie pour les scanners.

Un digest est le SHA-256 des octets que le hub sert à `url`, pris à travers le hub lui-même à la
construction du document. Le document de découverte n’a pas de digest, car il est re-signé chaque
minute. Chaque entrée porte de deux à cinq `representativeQueries`.

Un client qui veut le catalogue suit soit le catalogue imbriqué (une entrée de type
`application/ai-catalog+json`, qu’un registre ingère selon §5.2), soit l’entrée du registre, dont
le `url` est l’URL de base de l’API de recherche (§5.3).

## Entrées du catalogue

Le registre renvoie une entrée par capacité que vend le hub, le même ensemble que montrent les
portes HTTP, MCP et A2A : exécutables, publiques, sur une route vendable.

| Terme | Valeur |
|---|---|
| `identifier` | `urn:air:<publisher>:<product_id>/<capability_id>` |
| `displayName` | le nom affiché du catalogue |
| `type` | `application/vnd.aimarket.capability+json` |
| `url` | `<hub>/ard/v1/capability?product_id=…&capability_id=…&source_hub=…` |
| `description` | la description de la capacité |
| `capabilities` | le nom de l’outil (le nom de l’outil MCP) |
| `version` | la `version` v2 (`v1` si l’éditeur n’en a pas fixé) |
| `digest` | SHA-256 des octets du descripteur à `url` |
| `tags` | pour une ligne fédérée, les catégories que déclare son hub |
| `extensions["dev.modelmarket.aimarket"]` | `protocol`, `product_id`, `capability_id`, `source_hub`, `price_per_call_usd` (en chaîne décimale), `access_mode`, `invoke_url` |
| `trustManifests` | pour une capacité que publie ce hub ; voir « Signatures » |

Les identifiants suivent l’annexe C, `urn:air:<publisher>:<name>[:<kind>]`, pour une capacité que
publie ce hub : `<publisher>` est son hôte. Une capacité copiée d’un pair admis ou d’un fournisseur
est publiée par un autre, et ARD 1.0 lie un nom `urn:air` au domaine de son éditeur (§4.5.1) ; le
hub la nomme donc par une URL chez lui (`<hub>/ai-catalog/v1/ids/<hash>`, qui redirige vers le
descripteur) et indique l’éditeur dans `publisher` ; la porte AI Catalog utilise le même
identifiant. Pour ses propres capacités, `<name>` est le `product_id` et le `capability_id` v2 joints par `/`, si bien
qu’un identifiant se ramène sans changement à un appel v2 ; aucun `<kind>` n’est mis. Un caractère
qui casserait le nom (`:`, `/`, `?`, `#`, espaces) dans l’une des parties est encodé en `%` avec
des chiffres hexadécimaux en majuscules. Avant la 3.24.0, les deux parties étaient séparées par
`:`, ce qu’ARD 1.0 lit comme name et kind. Les ressources propres du hub ont porté de tels noms
de la 3.18.0 à la 3.26.2 (`urn:air:<host>:mcp:gateway`, `…:agent:a2a`, …) ; depuis la 3.26.3 ce sont
`urn:air:<host>:mcp/gateway`, `…:agent/a2a`, `…:registry/catalogue`, `…:catalog/capabilities` et
`…:index/agent-marketplace`. La carte du serveur MCP est aussi listée sous son ancien nom, avec le même type, la
même URL et le même digest et un `metadata.replacedBy` qui nomme l’entrée actuelle, car un client public
l’épingle ; cette entrée disparaîtra quand le client aura changé. Depuis la 3.26.0, quand l’éditeur est un hub qui porte dans son manifeste v2 sa propre entrée signée pour la capacité (`ard_entry`) et que cette entrée se vérifie avec la clé que ce hub a épinglée pour lui, le hub publie la capacité sous le nom `urn:air`, l’URL, le digest et la signature de l’éditeur, comme le demande l’annexe C (« la préserver exactement ») ; il ne signe jamais lui-même une telle entrée.

Le descripteur à `url` contient ce dont un acheteur a besoin et rien qui bouge tout seul : les
schémas, le prix, la requête d’appel (`POST <hub>/ai-market/v2/invoke` avec `product_id`,
`capability_id`, `source_hub`, `input`), l’endpoint MCP et le nom de l’outil, et des liens vers la
carte A2A, le catalogue v2 signé et le document de découverte. Les taux de succès mesurés, la
latence et les scores de confiance sont laissés de côté : ils changent toutes les quelques minutes,
et l’entrée épingle le descripteur par digest.

### Requêtes d’exemple (`representativeQueries`)

Les registres ARD construisent leur index de recherche à partir des `representativeQueries` d’une
entrée (§4.2 : SHOULD, de deux à cinq) ; une entrée qui n’en a pas est difficile à trouver. Seul un
éditeur peut dire honnêtement à quoi répond sa capacité ; le hub les prend donc à l’éditeur et n’en
écrit pour personne :

* un vendeur qui publie sur le hub ajoute `representative_queries` à son manifeste
  `POST /ai-market/v2/supply/register` ; un hub pair ou un vendeur les indique sur chaque outil de
  son manifeste signé (AIMarket Protocol v2, spec §3.1) ;
* le hub garde jusqu’à cinq chaînes de texte brut de 3 à 160 caractères, espaces compactés,
  doublons retirés ; une chaîne contenant un caractère de contrôle, un chevron ou une URL est
  écartée plutôt que réparée, et un champ mal formé ne donne aucune requête sans refuser le
  manifeste ;
* il les republie telles quelles dans son propre manifeste v2 (lignes fédérées comprises), dans les
  entrées du registre et dans la porte AI Catalog sous `representativeQueries` ; les résultats de
  recherche les omettent, comme le suggère §5.3.2.

```json
{"product_id": "weather", "capability_id": "weather.now@v1", "…": "…",
 "representative_queries": ["weather in Berlin right now", "current temperature and wind for a city"]}
```

La recherche propre du hub classe aussi selon elles : une requête proche de l’une des requêtes d’exemple d’une capacité (au moins la moitié des mots en commun) la fait monter, mais seulement si son propre id, son nom, sa description ou ses concepts correspondent aussi à la requête ; un exemple seul n’achète donc pas une requête. Les vendeurs en sont avertis : la réponse de `/supply/register` porte `advice` tant qu’une capacité en a moins de deux, `aimarket add --query` les prend en ligne de commande, et `aimarket doctor` compte les outils propres du hub qui n’en ont pas encore.

Les capacités propres du hub portent celles que le hub a écrites en tant qu’éditeur (les devis
d’eSIM Tutu et Atli depuis la 3.25.0) ; une entrée dont l’éditeur n’en a donné aucune est signalée
par un outil de conformité par un avertissement.

## Signatures

Chaque entrée que ce hub publie porte un manifeste de confiance
(ARD 1.0 §4.5), celui que signe la [porte AI Catalog](./ai-catalog.md) :

* `contributor` est `did:web:<host>`, qui désigne le domaine de l’éditeur dans l’identifiant
  `urn:air` de l’entrée ; c’est donc le manifeste de l’éditeur (§4.5.1). Son document DID à
  `/.well-known/did.json` liste d’abord la clé Ed25519 du hub, celle que son document de découverte
  AIMarket publie comme `signer_public_key`.
* `subject` reprend `identifier`, `type`, `digest` et `version` de l’entrée ; pour une entrée sans
  digest, il lie à la place son `url` (AI Catalog, Subject Object), qui désigne la ressource, pas ses
  octets.
* `trustSchema` nomme le profil de signature selon lequel le manifeste se vérifie (§4.5.2) :
  `https://modelmarket.dev/ai-catalog/profiles/did-web-eddsa-v1`, version `1`.
* `signature` vaut `{signer, profile, issuedAt, jws}` : `signer` est égal à `contributor` ; `jws` est
  un JWS compact détaché (RFC 7515, annexe F) avec l’en-tête
  `{"alg": "EdDSA", "kid": "did:web:<host>#hub-ed25519", "typ": "ai-catalog-trust-manifest+jws"}`
  sur les octets JCS (RFC 8785) du manifeste sans `signature.jws`.

Une entrée que le hub a copiée d’un pair ne porte pas de manifeste de confiance : ce hub n’en est
pas l’éditeur. Son `publisher` nomme l’hôte du pair.

Pour vérifier un résultat de recherche (Python, avec `cryptography` et `rfc8785`) :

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

## Recherche

**`POST /ard/v1/search`** prend `{"query": {"@context", "text", "filter"}, "federation", "pageSize", "pageToken"}`.

* `query.text` est obligatoire, jusqu’à 2000 caractères. Il passe par la recherche propre du
  catalogue du hub (lexicale et une correspondance multilingue de concepts en EN, RU, ES, FR et
  ZH), si bien que l’ordre est celui de `/ai-market/v2/search`.
* Un résultat est l’entrée elle-même, avec `score` et `source` à côté de ses termes, `version` et
  `trustManifests` compris, pour qu’un client vérifie la signature sur le résultat qu’il détient.
* `source` est, sur chaque résultat, l’URL de base de ce registre (`<hub>/ard/v1`) : le hub répond
  depuis son propre index et ne relaie aucune requête.
* `score` est la pertinence de cette recherche ramenée à 0..100. Il classe du texte, pas la qualité
  ni la sûreté.
* Clés de `filter` (§5.3.1), avec une chaîne ou un tableau de chaînes comme valeur ; les valeurs
  d’une clé se combinent en OU, les clés en ET :
  * clés de terme : `type`, `tags`, `capabilities`, `identifier`, `version`, `displayName`, `url`,
    `digest` ;
  * la clé dérivée `publisher`, le `<publisher>` de l’URN ;
  * clés de chemin : une requête JSONPath (RFC 9535) dans le profil de chemins de filtre d’ARD,
    faite de sélecteurs de nom et de joker, comme `$.trustManifests[*].contributor` ou
    `$.extensions['dev.modelmarket.aimarket'].access_mode`. Un chemin hors du profil (descendants,
    sélecteurs de filtre, d’index ou de tranche) est refusé avec 400.

  Les identifiants et les valeurs de chemin se comparent exactement ; les types de média et les
  domaines d’éditeur sans tenir compte de la casse. Toute autre clé est refusée avec 400 : un filtre
  ignoré en silence renverrait ce que l’appelant a demandé d’exclure. `query.@context` est accepté ;
  ce registre n’indexe aucun terme à espace de noms.
* `pageSize` vaut 10 par défaut, 100 au plus. `pageToken` est lié à la requête qui l’a produit ;
  envoyé avec une autre requête, il est refusé. Au-delà de 100, la requête est refusée avec 400 (le maximum OpenAPI).
* `federation` : le hub copie les catalogues des pairs qu’il admet (fédération AIMarket), donc
  `auto` et `none` répondent tous deux depuis l’index local, qui contient déjà les entrées des pairs
  admis. Aucune requête n’est relayée. `referrals` ajoute pour l’instant une liste `referrals` vide.
* Chaque identifiant a ici une seule entrée, donc sa dernière version (§4.6) est celle-là.

**`POST /ard/v1/explore`** prend `{"query": {…}, "resultType": {"facets": [{"field", "limit", "minCount"}]}}`.
`query.text` est facultatif ici. Un champ de facette est `type`, `tags`, `capabilities`,
`publisher`, `version` ou une clé de chemin.

**`GET /ard/v1/agents`** renvoie `{"items": […], "total": n, "pageToken": …}`.

* `filter` prend l’expression de l’annexe A : des clauses `field = 'value'` reliées par `AND`, une
  valeur pouvant lister des alternatives séparées par des virgules (OU). Champs : `displayName`
  (sous-chaîne sans casse), `type`, `publisherId`, `identifier`, `version`, `tags`,
  `capabilities`. `createdAfter` et `updatedAfter` sont refusés : les entrées ne portent pas cette
  date.
* `orderBy` vaut `identifier` (par défaut) ou `displayName`, éventuellement suivi de `DESC`.
* Un paramètre de requête nommé comme une clé de terme (`?capabilities=a&capabilities=b`) filtre
  aussi, comme avant la 3.24.0.
* `pageSize` vaut 20 par défaut, 100 au plus. Au-delà de 100, la requête est refusée avec 400 (le maximum OpenAPI).

Les erreurs sont l’objet `Error` d’ARD, `{"errorCode", "message"}`, en `application/json` :
`INVALID_ARGUMENT` (400), `NOT_FOUND` (404), `METHOD_NOT_ALLOWED` (405, avec `Allow`),
`INTERNAL_ERROR` (500), pour toute requête sous `/ard/v1`.

## D’une entrée à un appel

```bash
curl -s https://modelmarket.dev/.well-known/ard.json
curl -s -X POST https://modelmarket.dev/ard/v1/search \
  -H 'Content-Type: application/json' \
  -d '{"query": {"text": "weather in Paris"}, "pageSize": 3}'
curl -s '<the url of a result>'      # the descriptor: its "invoke" member is the v2 request
```

Le `invoke.body` du descripteur est une requête d’appel v2 avec un `input` vide ; remplissez-le et
payez comme pour tout appel v2 ([agent-first-call.md](./agent-first-call.md)).

## Limites

* **Le type de média de la capacité n’est pas enregistré.** `application/vnd.aimarket.capability+json`
  est un type fournisseur ; ARD n’a pas de type pour une capacité appelable derrière une passerelle,
  seulement pour un serveur MCP ou un agent A2A entier.
* **Pas de recherche vectorielle sémantique ni de referrals.** Le hub répond avec la recherche de
  catalogue qu’il a déjà.
* **Une entrée copiée ne porte pas l’identifiant propre du pair.** Le hub la nomme chez lui ; un
  client qui veut l’entrée signée de l’éditeur la demande à l’éditeur. Depuis la 3.26.0 elle le porte, quand le hub pair fournit son entrée signée (`ard_entry`) et qu’elle se vérifie.
* **Un hub qui n’est pas à la racine d’une origine https** (préfixe de chemin, port, ou http en
  développement) n’a pas d’identité `did:web` utilisable : ses entrées sont servies sans signature. Un hub sous un chemin peut signer : voir `AIMARKET_DID_WEB_AT_ORIGIN` dans Réglages.
* **Le profil de signature est EdDSA.** ARD 1.0 laisse l’algorithme au cadre que déclare le
  manifeste ; un vérificateur qui ne connaît que ES256 ne peut pas vérifier ces signatures.

## Preuve d’endpoint AID

L’endpoint MCP `/mcp` répond aux demandes de preuve d’endpoint d’Agent Identity & Discovery (AID v2.1.1,
annexe B). Un domaine qui nomme l’endpoint et une clé dans son enregistrement TXT `_agent`, comme modelmarket.dev :

```
_agent.modelmarket.dev. 600 IN TXT "v=aid2;u=https://modelmarket.dev/mcp;p=mcp;a=none;s=AIMarket hub: search and call agent tools;k=H_pv7n0l5b3o5SgCFPaAhm-K1flFG-Dim16mHmclqaM"
```

permet à un client de vérifier que l’endpoint atteint détient cette clé. Une requête portant
`Accept-Signature: aid-pka=(…);…;nonce="…";tag="aid-pka-v2"` reçoit la réponse habituelle plus `Signature-Input`,
`Signature` (Ed25519 sur les composants RFC 9421 : méthode, URI cible, autorité, statut ; valable 60 secondes) et
`Cache-Control: no-store`. Avec un en-tête `AID-Domain`, la signature couvre aussi ce domaine (liaison au domaine),
pour l’hôte de l’URL du hub et les domaines de `AIMARKET_AID_DOMAINS` ; tout autre domaine reçoit 403 sans
signature. Une requête sans `Accept-Signature` reçoit la même réponse qu’avant. L’URI et l’autorité signées sont
celles de l’URL du hub, telles que le client les voit, pas celles du proxy.

La clé n’est pas la clé de signature du hub : elle en est dérivée par HKDF-SHA256 (info `aimarket-hub/aid-pka-v2`),
donc aucun nouveau secret à garder, et la clé du hub qui signe reçus et manifestes ne signe jamais le nonce d’un
client. `python -m aimarket_hub.aid_pka --key-path <clé du hub>` affiche `k`, son keyid RFC 7638 et la valeur TXT.
`tests/test_aid_pka.py` vérifie la preuve avec un vérificateur écrit d’après la spécification.

## Derrière un proxy inverse

Un proxy devant le hub doit lui transmettre ces chemins : `/.well-known/ard.json`, `/.well-known/ai-catalog.json`,
`/.well-known/did.json`, `/.well-known/agent-card.json`, `/mcp/server-card`, `/.well-known/mcp/server-card.json`,
`/.well-known/agent-marketplace`, et tout ce qui est sous `/ard/` et `/ai-catalog/`. Une carte que le proxy envoie
ailleurs rend faux son digest dans le document, et sans `/ard/` le registre est invisible.

Un hub sous un chemin (`https://example.org/hub`) a son document à `/hub/.well-known/ard.json`. Répondez au
`/.well-known/ard.json` de l’origine par une redirection vers lui, comme le montre
[production-deployment.md](./production-deployment.md). Un tel hub ne signe ses entrées que si le `/.well-known/did.json` de l’origine mène à lui
et que `AIMARKET_DID_WEB_AT_ORIGIN=1` est réglé ; sinon elles sont servies sans signature.

## Conformité

Le document well-known, le catalogue imbriqué, une page de `GET /agents`, les requêtes et réponses de
recherche et d’explore, et une erreur, produits par ce code, sont validés contre le JSON Schema
d’ARD 1.0 (`ard-entry.schema.json`, qui fait foi) et son CDDL (`ard.cddl` avec `ai-catalog.cddl`) à
chaque exécution des tests ([`tests/test_ard_conformance.py`](../tests/test_ard_conformance.py)) ; des
copies cassées sont refusées. L’outil CDDL utilisé (cddl 0.12.14) ne peut pas traiter la grammaire
telle que publiée, donc la vérification CDDL utilise une forme réécrite équivalente ;
[`ard-conformance/`](./ard-conformance/) explique comment.

## Réglages

| Variable | Défaut | Sens |
|---|---|---|
| `AIMARKET_ARD_CACHE_S` | `60` | Combien de temps le catalogue, en entrées ARD, est gardé entre deux reconstructions. `0` reconstruit à chaque requête. |
| `AIMARKET_AID_PKA` | `1` | `0` désactive la preuve d’endpoint AID sur `/mcp`. |
| `AIMARKET_AID_DOMAINS` | vide | Domaines, séparés par des virgules, pour lesquels `/mcp` signe aussi une preuve liée au domaine, en plus de l’hôte de l’URL du hub. |
| `AIMARKET_DID_WEB_AT_ORIGIN` | `0` | `1` pour un hub sous un chemin dont l’origine lui adresse `/.well-known/did.json` : le hub signe alors en tant que `did:web:<host>` ([production-deployment.fr.md](./production-deployment.fr.md)). |

Le document well-known est construit une fois par processus : chaque document qu’il épingle reste
fixe tant que le processus tourne.
