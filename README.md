# Active Scam Campaign Analysis

**Teardown of the "box project" task scam kit, observed as a Migros "Christmas gift" campaign**

Static analysis of a live task scam that impersonates the Swiss retailer Migros (`traderjoesloot[.]com`) and is one localised instance of a kit used against 70+ retail brands worldwide. Captured on 2026-11-24 (UTC). Malicious domains and IP addresses are defanged with `[.]`.

> **Safety note.** No code from the scam site was executed. The kit's own code, the raw captures and the decoded configs are intentionally not part of this repository.

## Contents

1. [Executive summary](#1-executive-summary)
2. [Scope and methodology](#2-scope-and-methodology)
3. [The victim's journey](#3-the-victims-journey)
4. [Funnel stage map](#4-funnel-stage-map)
5. [Kit internals](#5-kit-internals)
6. [Infrastructure](#6-infrastructure)
7. [Timeline](#7-timeline)
8. [Scale and impact](#8-scale-and-impact)
9. [Attribution and confidence](#9-attribution-and-confidence)
10. [Detection and mitigation](#10-detection-and-mitigation)
11. [Limitations](#11-limitations)
12. [Indicators of compromise](#12-indicators-of-compromise)
13. [Repository contents](#13-repository-contents)
14. [Appendix: config protocol](#14-appendix-config-protocol)

---

## 1. Executive summary

The page `traderjoesloot[.]com` shows a fake "Migros Christmas promotion" and promises a gift card worth CHF 500. **No prize is ever delivered.** The promise is bait for a three-part monetisation funnel (a task scam), not a credential phish:

| Mechanism | What the victim is made to do | How the operator benefits |
|---|---|---|
| **Forced sharing** | Forward the link to 5 groups or 20 friends via WhatsApp, Telegram, LINE, Viber or Messenger | Free, self-propagating distribution through the victims' own social graph |
| **Phone number "verification"** | Enter a phone number after a fake survey, which leads to an ad-network offer page | Lead generation, most likely a premium-SMS or CPA subscription trap (not verified) |
| **Forced ad views** | Complete 15 ad visits of at least 15 seconds each | Paid per forced, "engaged" ad click |

Key findings:

- The Swiss Migros campaign is **one localised instance of a global kit**. In 30 days, 1,609 distinct urlscan.io scans over 602 page domains reference the same infrastructure and imitate more than 70 retail brands (among them Kroger, Lidl, Cadbury, Sam's Club, 7-Eleven, Publix, dm, Intermarché and Migros).
- The kit calls itself **"box project"** (app v3.14). Its client code is obfuscated, but the config API only requires a request "signed" with a **hard-coded XOR secret**, and the response key is chosen by the client. The full campaign can therefore be requested and decoded outside a browser.
- The infrastructure was built up over almost a year (2025-12 to 2026-09), which points to a **long-running service**, not a one-day campaign.
- The campaign **spreads through its own victims**. The funnel keeps pushing them to forward the link to their own contacts, so each victim becomes a distributor.
- The kit reuses no third-party malware. The only third-party library it loads (SweetAlert2) is byte-identical to the genuine npm release, and all of the scam logic is in the operator's own `app.js`.

---

## 2. Scope and methodology

**Goal.** Understand what the campaign does to a victim, how the kit works, and which infrastructure it relies on, so that the domains can be blocked and reported.

**Approach.**

1. Retrieve the landing page, its resources and the lure image over HTTPS (headers and body only).
2. Deobfuscate `app.js` and the helper scripts **statically**. A custom deobfuscator reconstructs the string array, the decoder offset and the rotation without running the code.
3. Reconstruct the config protocol from the decoded code and confirm it with **two read-only requests** to the live config API (one desktop English variant, one German-Swiss WhatsApp variant). Both returned HTTP 200 and valid JSON.
4. Follow the funnel statically to the next stages (jump domains, verification host, "My gift" page), retrieving only headers and HTML.
5. Collect passive reconnaissance: DNS, RDAP, Certificate Transparency, TLS certificates, IP ownership and urlscan.io history.

**Rules followed.**

- No scam code was executed in a browser.
- Nothing was submitted to any form. No personal or payment data was entered.
- The ad click links were **not** requested, because a request would credit the operator with a paid click.
- No protection was bypassed. The analysis machine's antivirus quarantined one saved response (see [Limitations](#11-limitations)), and that detection was left in place.

---

## 3. The victim's journey

![Funnel: messenger link to forced sharing, phone verification, forced ad views and ad trackers](docs/funnel.png)

### 3.1 Lure and preview image

When the link is shared through a messenger, the page produces a link preview with a striking image: four young people and a Santa Claus hold Migros gift cards up to the camera in front of a Migros branch. The slogans read "WEIHNACHTS-FREUDE TEILEN!" and "JETZT TEILEN & MITFEIERN" (German for "Share Christmas joy" and "Share now and celebrate along"), and social media icons (Instagram, Facebook, WhatsApp, TikTok) frame the scene.

The picture shows typical signs of AI generation: over-smooth faces, waxy skin and distorted micro-text on the cards. It is served from `cdnwix[.]com`, a domain whose name imitates a CDN platform, and is stored on Google Cloud Storage with a last-modified date of **2026-11-23**, one day before capture. The campaign is fresh.

### 3.2 The landing page is only a loader

The HTML is 740 bytes and contains an empty `<div id="app">`. It loads four resources:

| Resource | Purpose |
|---|---|
| `cdn.jsdelivr[.]me/static/js/xmas.js` | A Vue loading spinner. The host is a **typosquat** of the real jsDelivr CDN (`cdn.jsdelivr.net`) and is meant to look legitimate to a casual reader of the source. |
| `/static/js/utils/tools.v2.js` | Telemetry library ("BeeTools") |
| `cdn.jsdelivr.net/npm/sweetalert2@11.26.24/...` | The genuine SweetAlert2 library, used for popups |
| `/static/js/v3/14/app.js` | The obfuscated scam logic (version v3.14) |

The SweetAlert2 copy is byte-identical (SHA-256 `7506c8f4d85e4707ab46f9858f0c6e65e3316b9d2f122dcf485b9dbf39d5a7ac`) to the genuine npm release, so the scam logic lives entirely in `app.js`.

After one second the page also loads a 1x1 tracking pixel from `img.tanmi[.]net` and forces a `location.reload()` on every hash change to interfere with back navigation.

### 3.3 Survey, fake verification and fake winners

All visible content comes from an encrypted server response (see [section 5](#5-kit-internals)). For the Swiss variant it contains:

- **Prize:** "Geschenkkarte im Wert von CHF500" (gift card worth CHF 500).
- **Survey:** four questions (awareness of the Migros promotion, shopping frequency, rating of the shopping experience, whether the person wants to win a voucher). The questions only exist to give the victim the feeling of a genuine process.
- **Fake verification lines:** for example "your IP address is valid for this promotion" and "gifts are available and in stock".
- **Fake winner comments:** ten invented people with avatar, cheering text and relative timestamps ("5 minutes ago", "10 minutes ago", and so on), to fake social proof.

### 3.4 The progress bar that never fills

The progress bar has **27 steps**: 50, 50, 75, 75, 85, 87, 89, 90, 91, 93, 95, 95.5, 96, 97, 97.5, 98, 98.5, 99, 99.1, 99.3, 99.5, 99.6, 99.7, 99.8, 99.9, 99.95, 99.99.

The values approach 100 percent but never reach it. Each forward moves the bar a little further, so the victim keeps sharing in the hope of finishing.

### 3.5 Forced forwarding and the subscription trap

The "rules" in the config require the victim to tell 5 groups or 20 friends about the promotion, then "enter your address and complete the registration". The verification texts mention adding a phone number, installing something or doing "another task". The German original reads:

> "Wir bitten Sie möglicherweise um Folgendes: Herunterladen, Telefonnummer hinzufügen, Installieren, Befragen oder eine andere Aufgabe, um Ihr Telefon zu verifizieren."
> (We may ask you to do the following: download, add a phone number, install, take a survey or complete another task, to verify your phone.)

This is the classic wording of a CPA (cost-per-action) offer page. Combined with the redirect to an ad-network offer host, it is **consistent with** a premium-SMS or app-install subscription trap. This could not be verified because the offer page was not analysed (see [Limitations](#11-limitations)).

The links the victim is told to share point to two further domains, `kbpdi[.]com` and `cashappcashback[.]com`, with **31 rotating URLs each** in the config. These "jump domains" serve a byte-identical copy of the same kit landing page, each URL with its own campaign code. The kit is therefore delivered in parallel over several domains.

### 3.6 The end of the funnel: ad-view fraud

The "My gift" page is `watchadclaim[.]com`. It is unobfuscated and fully readable:

- The victim must complete **15 ad visits** (`length: 15`).
- A visit only counts after the victim was away for **at least 15 seconds** (`REQUIRED_VIEW_SECONDS = 15`), measured through `blur`, `focus` and `visibilitychange` events.
- Each ad click goes to `go.mollyclick[.]com` with `utm_campaign=Step4` and an ID.
- After all 15 visits the page redirects to `finish.watchadclaim[.]com`.
- The page contains text packs for about 50 languages and Chinese developer remnants in the HTML (for example the text "查看广告后领取礼品", "claim the gift after viewing the ad"). The tool is built for global use.

In the delivered v3.14 variant, in review mode each of the three "Verify" buttons simply opens the ad link and, after eight seconds of absence, marks the step as "VERIFIED". **No step ever delivers a prize.** The monetisation consists of the ad clicks and of the phone number that feeds the ad-network offer.

---

## 4. Funnel stage map

Stages were retrieved statically (headers and HTML only) and nothing was submitted. The ad tracker links (stage 6) were deliberately not opened, and for stage 4 only the response headers could be kept (see [Limitations](#11-limitations)).

| Stage | Host | What happens |
|---|---|---|
| 1. Landing page | `traderjoesloot[.]com` | Migros lure, loads the kit |
| 2. Config API | `traderjoesloot[.]com/v1/api/` | Delivers the encrypted campaign |
| 3. Sharing | `kbpdi[.]com`, `cashappcashback[.]com` | Identical kit copy, self-propagation |
| 4. "Verification" | `v2.verifyoyo[.]com` | Ad-network offer (phone number, likely subscription) |
| 5. "My gift" | `watchadclaim[.]com` | 15 forced ad visits |
| 6. Ad trackers | `go.mollyclick[.]com`, `app.yxclick[.]com`, `app.moxclick[.]com` | Count clicks, collect revenue |
| 7. Finish | `finish.watchadclaim[.]com` | End of the funnel, no prize |

**The link between verification and ad fraud.** The page-local verification link redirects with HTTP 302 to `v2.verifyoyo[.]com` with the same `utm_medium` hash (`443ba8b874fa2012945e5e1f2c6bac1e55eb47b6`) and the same campaign (`utm_campaign=target_CH_default`, `5=def10new`) as the direct ad link on `app.yxclick[.]com`. The verification page and the ad page are therefore the same offer from the same ad network.

---

## 5. Kit internals

### 5.1 Obfuscation and decoding results

`app.js` (166 KB, a single line) is obfuscated with `javascript-obfuscator`:

- a base64 string array with a **reordered alphabet**,
- a decoder with **offset 168** and checksum-driven rotation,
- control-flow flattening,
- per-scope wrapper functions.

It contains no `_0x` names because the identifiers are minified.

The string array was decoded **statically**, without executing the code:

| Metric | Result |
|---|---|
| Encoded strings | 2,313 |
| Strings that decode cleanly | **2,313 (100 percent)** |
| Calls resolved | 3,217 |
| Calls left open | 4, all inside library code (anime.js and an MD5 implementation), not in the scam logic |

A decode rate of 100 percent is strong evidence that the custom base64 alphabet was reconstructed correctly. The rotation is confirmed by the kit's own checksum expression: the deobfuscator evaluates it statically and only accepts a rotation for which it holds. The deobfuscator was also validated end to end against a synthetic obfuscated sample that uses the same constructs as the real kit, compared with a plain reference version (see [Reproducing the deobfuscator check](#reproducing-the-deobfuscator-check)).

### 5.2 Victim detection and camouflage

- Detects in-app browsers (WhatsApp, Telegram, LINE, Viber, Messenger). User-agent markers such as `FBAN`, `FBAV` and `MicroMessenger` appear in plain text in the decoded code.
- Reads a **3-character campaign ID** from the URL path (here `ghc`).
- Adds random decoy elements and **scrambles all CSS class names per session**. The original names describe the functions: `bingo`, `boxes_container`, `prize_big_pic_container`, `spinloader`, `verify_container`, `share_*`, `survey_*`.
- Rewrites the browser history (`pushState`, `replaceState`) after every forward to interfere with back navigation.

### 5.3 Config retrieval

![Sequence of the config request: browser, landing host, encrypted campaign config](docs/config-request.png)

The page loads its configuration from the scam host through one of two randomly chosen paths: the real request `/v1/api/?appid=<random>&functionId=<random>`, or a **decoy** `/log/m?std=<timestamp>`. The real request is "signed" in a `user-signature` header, and the response is encrypted.

The "encryption" is thin. It is an XOR with a repeating key, followed by base64url with a small character shift (by -1, -3 or -7 depending on the index). The request header is built with the hard-coded secret `box_project_secret_key_2025` (the name the kit uses for itself). It carries a small JSON object with the campaign ID, a random 4-character key (`pjkey`) chosen by the client, and a timestamp. The server answers with a random prefix and an encoded payload, which is decrypted with the client's own `pjkey` plus that prefix. The full protocol is in the [appendix](#14-appendix-config-protocol).

Because the secret is fixed and the response key is supplied by the client, anyone who has read `app.js` can forge a valid request and decode the campaign configuration **outside a browser**. This was done with two read-only requests, both of which returned HTTP 200 and valid JSON, confirming the reconstructed protocol against the live server.

### 5.4 What the config contains

| Field | Meaning |
|---|---|
| `lang` | Language of the variant |
| `prize_txt` | Prize text ("Gift card worth CHF500") |
| `general[0]` | Campaign title ("Migros - Christmas Gift") |
| `progressPercents` | The 27 progress bar values |
| `rules`, `guides` | Sharing rules and verification texts |
| `links.newJumps` | 31 rotating share URLs for each jump domain |
| `links.ads` | Ad tracker URLs (for example `ads.bad`) |
| `tongjis` | Baidu Tongji analytics IDs |

### 5.5 Server-side localisation and rotation

The server localises per browser language and swaps details per request:

| Field | Desktop (en-US) | WhatsApp (de-CH) |
|---|---|---|
| `lang` | `en` | `de` |
| `prize_txt` | Gift card worth CHF500 | Geschenkkarte im Wert von CHF500 |
| `general[0]` | Migros - Christmas Gift | Migros - Weihnachten Geschenk |
| Ad tracker (`ads.bad`) | `app.moxclick[.]com` (`5=mox925`) | `app.yxclick[.]com` (`5=yx925`) |

The brand stays Migros in both variants and the campaign stays `target_CH_default`. The operator only switches language and ad tracker domain.

### 5.6 Telemetry and analytics

- **BeeTools telemetry.** `tools.v2.js` sends a beacon to `app.clickpoint[.]top/hm.gif` with a campaign ID, a fingerprint (`sb`), the project name (`pn`) and the kit version (`pt=v3.14`). The function is called `trackBeeStat`. urlscan.io captured this beacon twice as its own page, which confirms the live URL form.
- **Operator analytics.** The config contains two Google Analytics 4 measurement IDs (`G-M6PBM3QQDB`, `G-75T6DW82TB`) and four Baidu Tongji IDs. Analytics IDs are often reused across several campaigns of the same operator, which makes them valuable for attribution and takedown.

---

## 6. Infrastructure

### 6.1 Fronting and direct hosts

Landing pages, telemetry, image and jump hosts sit behind **Cloudflare**, so the origin IP stays hidden. Two hosts in the funnel are served **directly**, without a CDN:

- `v2.verifyoyo[.]com` answers with `Server: nginx` from Internap/SingleHop addresses in `216.104.32[.]0/20` (for example `216.104.36[.]156` and `216.104.36[.]158`).
- `go.mollyclick[.]com` is also served directly from Internap/SingleHop (`198.143.165[.]222`).

The same cluster also uses `67.212.173[.]78` (in `67.212.160[.]0/19`). All four direct IPs belong to Internap Holding LLC (the former SingleHop blocks), a US provider of dedicated servers, so the ad tracker and the verification host share a hosting provider. Both direct hosts use single-name Let's Encrypt certificates, so the certificates list no sibling domains.

### 6.2 Domain inventory

| Role | Host | Registrar | Registered |
|---|---|---|---|
| Landing page | `traderjoesloot[.]com` | West263 | 2026-08-20 |
| Share / jump | `kbpdi[.]com` | West263 | 2026-09-30 |
| Share / jump | `cashappcashback[.]com` | West263 | 2026-08-02 |
| Forced ad views | `watchadclaim[.]com` | West263 | 2026-07-21 |
| Telemetry | `clickpoint[.]top` | West263 | 2026-07-04 |
| Ad tracker | `moxclick[.]com` | West263 | 2026-08-19 |
| Ad tracker | `yxclick[.]com` | Cloudflare | 2026-06-23 |
| Ad tracker | `mollyclick[.]com` | Cloudflare | 2026-03-06 |
| Phone verification offer | `verifyoyo[.]com` | Cloudflare | 2025-12-06 |
| Lure image host | `cdnwix[.]com` | Porkbun | 2025-12-09 |
| Secondary image host | `cdnbaby[.]com` | Cloudflare | 2025-12-09 |
| Loader typosquat | `jsdelivr[.]me` | no RDAP service for `.me` | unknown |
| Tracking pixel | `tanmi[.]net` | MAFF Inc. | 2022-02-03 |

West263 International Limited (IANA ID 1915) is a Chinese registrar. Its abuse contact is `abuse@hkdns.hk`.

### 6.3 Cluster correlations

- **Shared Cloudflare account.** The four offer and tracker domains (`verifyoyo`, `mollyclick`, `yxclick`, `moxclick`) share the nameserver pair `dora.ns.cloudflare.com` and `logan.ns.cloudflare.com`, consistent with a single account.
- **Shared registrar.** The landing page, the telemetry host and several jump and tracker domains are registered through West263.
- **Telemetry and funnel end.** `watchadclaim[.]com` uses the same Cloudflare nameserver pair (`kira.ns.cloudflare.com` and `nitin.ns.cloudflare.com`) as `clickpoint[.]top`, which links the telemetry to the funnel end.
- **Partly exposed registrants.** The registry data of `clickpoint[.]top` names a QQ email address and Hong Kong as the country, and the registrar contact of `tanmi[.]net` exposes another QQ email address. These addresses are not reproduced here. All other registrants are hidden by privacy services.

### 6.4 A reused, aged host

`tanmi[.]net` falls outside the pattern. Its current registration dates from 2022-02-03, but Certificate Transparency logs show certificates back to 2021 for subdomains such as `shop.`, `store.`, `magento.` and `gitlab.`, which point to a former Magento shop. The name was apparently re-registered or taken over and now serves only as a tracking pixel (`img.tanmi[.]net`). An aged domain name evades reputation-based filters better than a freshly registered one.

---

## 7. Timeline

| Date (UTC) | Event |
|---|---|
| 2025-12-06 | `verifyoyo[.]com` registered |
| 2025-12-09 | `cdnwix[.]com` and `cdnbaby[.]com` registered |
| 2026-03-06 | `mollyclick[.]com` registered |
| 2026-06-23 | `yxclick[.]com` registered |
| 2026-07-04 | `clickpoint[.]top` registered (telemetry) |
| 2026-07-21 | `watchadclaim[.]com` registered |
| 2026-08-02 | `cashappcashback[.]com` registered |
| 2026-08-19 | `moxclick[.]com` registered |
| 2026-08-20 | `traderjoesloot[.]com` registered (landing page) |
| 2026-09-30 | `kbpdi[.]com` registered |
| 2026-10-22 | `app.js` v3.14 last modified (build date) |
| 2026-10-25 | oldest urlscan.io trace in the 30-day window |
| 2026-11-23 | lure image stored on Google Cloud Storage |
| 2026-11-24 | config served live, analysis captured |

The infrastructure was built up over almost a year: the offer, image and first tracker domains from December 2025 to June 2026, telemetry and the ad-view page in July, the landing page with further tracker and jump domains in August and September, and the lure image last. This points to an established, continuously operated service.

---

## 8. Scale and impact

- **Breadth.** 1,609 distinct urlscan.io scans over 602 page domains in the 30 days before capture reference the same infrastructure. They imitate more than 70 retail brands worldwide. The figure is the de-duplicated union of all `domain:` searches and covers only the 30-day window of the anonymous API.
- **Professional build.** Server-side localisation of the landing kit, text packs for about 50 languages on the ad-view page, ad tracker domains swapped per request, per-session scrambled CSS classes with decoy elements (to evade automatic classifiers), own telemetry and GA4 and Baidu analytics for conversion measurement, and multi-tenant branding. This is a product, not a one-off page.
- **Self-propagation.** Because victims forward the link, the reach grows without operator effort. The link arrives from a known contact, which makes it more credible than spam from a stranger.
- **Victim harm.** The victim's social contacts are exposed to the scam, victims may be signed up to premium-SMS or subscription services through the phone number step (likely, not verified), and the Migros brand is abused.

---

## 9. Attribution and confidence

| Claim | Confidence | Basis |
|---|---|---|
| The page is a scam and no prize is delivered | **High** | Full funnel read in code; no step ever delivers a prize |
| The funnel forces sharing and 15 ad views | **High** | Directly readable in config and unobfuscated page code |
| The campaign is one instance of a multi-brand kit | **High** | 1,609 scans over 602 domains, shared `box project` code and infrastructure |
| Offer and tracker domains belong to the same account | **Medium** | Shared Cloudflare nameserver pair, shared utm hash |
| Telemetry and funnel end belong to the same operator | **Medium** | Shared Cloudflare nameserver pair (`kira` and `nitin`) |
| The phone number step leads to a premium-SMS or subscription trap | **Low to medium** | Wording and redirect pattern are consistent; the offer page was not analysed |
| The operator is paid per forced click | **Medium** | Ad-network structure and forced engagement logic; no payment data seen |
| A single operator runs everything | **Likely, not proven** | Several weak signals (registrar, nameservers, naming); a shared Cloudflare nameserver pair only indicates one account |

---

## 10. Detection and mitigation

### 10.1 Patterns that identify the kit

- **URL shape.** The first path segment starts with a three-character campaign ID (here `ghc`), followed by a random segment and a numeric fragment.
- **Config request.** `GET /v1/api/?appid=<random>&functionId=<random>` with a `user-signature` header, plus the decoy `GET /log/m?std=<timestamp>`.
- **Telemetry beacon.** `app.clickpoint[.]top/hm.gif` with parameters such as `hca`, `sb`, `pn` and `pt=v3.14`.
- **Lure image.** `cdnwix[.]com/upload/<32 hex characters>.webp`.
- **Typosquat loader.** `cdn.jsdelivr[.]me/static/js/xmas.js`.
- **Page shape.** A 740 byte HTML loader with an empty `<div id="app">` and a `/static/js/v3/<n>/app.js` script.

### 10.2 For defenders

- Block all domains in [`report/iocs_domains.csv`](report/iocs_domains.csv) at DNS or proxy level. At minimum: `traderjoesloot[.]com`, `cdn.jsdelivr[.]me`, `app.clickpoint[.]top`, `img.tanmi[.]net`, `cdnwix[.]com`, `kbpdi[.]com`, `cashappcashback[.]com`, `watchadclaim[.]com`, `verifyoyo[.]com`, `mollyclick[.]com`, `yxclick[.]com`, `moxclick[.]com`.
- Add a detection for the config request and the telemetry beacon above. Because the kit rotates domains, detections that match behaviour will outlast domain blocklists.

### 10.3 For victims

- Do not forward the link. The campaign lives on forwarding, so warn the people you already sent it to.
- If you entered a phone number, check with your mobile provider for unwanted premium-SMS subscriptions and ask for a third-party billing block.
- No legitimate retailer asks you to forward a link to 20 friends or to enter a phone number "for verification" to claim a prize.
- Open links from chats in the external browser and check the URL. In-app browsers show fewer security indicators.

### 10.4 Reporting channels

- Swiss National Cyber Security Centre (NCSC / BACS) voluntary report form.
- Registrar abuse contacts: West263 (`abuse@hkdns.hk`) and Porkbun.
- Cloudflare abuse form (for the fronted hosts) and Google Safe Browsing.
- The GA4 measurement IDs can be reported to Google, because they link campaigns of the same operator.
- Brand abuse can be reported to Migros.

---

## 11. Limitations

- **No dynamic analysis.** No scam code was executed in a browser, so behaviour rests on static reading plus two protocol-conformant config requests. Those requests show the analyst's IP address in the operator's logs.
- **Verification host not read.** The content of `v2.verifyoyo[.]com` could not be analysed. The analysis machine's antivirus quarantined the saved response twice and classified it as a malicious HTML redirector. The detection was not bypassed, and only the response headers were available. The subscription-trap conclusion is therefore an inference.
- **Ad links not opened.** The ad click links were deliberately not requested, to avoid generating paid clicks for the operator.
- **Time window.** The urlscan.io figures cover only the 30-day window of the anonymous API. Earlier activity is not visible without an API key.
- **Attribution.** Linking domains to one operator relies on indirect signals and is not proven.

---

## 12. Indicators of compromise

Machine-readable lists: [`report/iocs_domains.csv`](report/iocs_domains.csv), [`report/iocs_ips.csv`](report/iocs_ips.csv) and [`report/iocs_hashes.csv`](report/iocs_hashes.csv).

### Domains and hosts

| Host | Role |
|---|---|
| `traderjoesloot[.]com` | Landing page |
| `kbpdi[.]com`, `cashappcashback[.]com` | Share / jump domains |
| `v2.verifyoyo[.]com` | Phone verification offer (direct host) |
| `watchadclaim[.]com`, `finish.watchadclaim[.]com` | Forced ad views, finish |
| `go.mollyclick[.]com`, `app.yxclick[.]com`, `app.moxclick[.]com` | Ad trackers |
| `app.clickpoint[.]top`, `clickpoint[.]top` | Telemetry |
| `cdnwix[.]com`, `cdnbaby[.]com` | Image and asset hosts |
| `cdn.jsdelivr[.]me`, `jsdelivr[.]me` | Typosquat loader |
| `img.tanmi[.]net` | Tracking pixel |

### Direct IP ranges

| Range or address | Owner |
|---|---|
| `216.104.32[.]0/20` | Internap Holding LLC (former SingleHop) |
| `67.212.160[.]0/19` | Internap Holding LLC (former SingleHop) |
| `198.143.165[.]222` | Internap Holding LLC (former SingleHop) |

### File hashes (SHA-256)

| File | SHA-256 |
|---|---|
| `app.js` v3.14 (obfuscated kit logic) | `05df2f9a4d0549a9c4ce88bbfeaa6aa3b15447770627b66dd77e88bd28d97a8d` |
| `xmas.js` (loader from the fake CDN) | `e6970dcdfbba44af84704e89f641d3e0c4e5f6b37a26245d049612d1d21fe980` |
| `tools.v2.js` (BeeTools telemetry) | `11158d94df134c527f90a16ab26182d8ba103417241e14df555e9293243f641e` |
| Lure image (Migros, WebP) | `b3fb9b68b5277cf1699045dbc2f5ead6d0c31f60fa5ae4bde516bc49dab78428` |
| `sweetalert2.all.min.js` (benign, genuine npm build) | `7506c8f4d85e4707ab46f9858f0c6e65e3316b9d2f122dcf485b9dbf39d5a7ac` |

### Identifiers and parameters

| Type | Value |
|---|---|
| Kit name | `box project` (app v3.14) |
| Config request secret (XOR) | `box_project_secret_key_2025` |
| Campaign ID in URL path | `ghc` (3 characters) |
| Ad campaign | `utm_campaign=target_CH_default` |
| Shared `utm_medium` hash | `443ba8b874fa2012945e5e1f2c6bac1e55eb47b6` |
| Ad parameters | `5=def10new`, `5=yx925`, `5=mox925` |
| Google Analytics 4 | `G-M6PBM3QQDB`, `G-75T6DW82TB` |
| Baidu Tongji IDs | four IDs in the decoded config |
| Telemetry beacon | `app.clickpoint[.]top/hm.gif?hca=...&sb=...&pn=...&pt=v3.14` |

---

## 13. Repository contents

```
README.md          this write-up
docs/              diagrams (PNG) and their Mermaid sources
report/            IOC lists (CSV): domains, IPs, hashes
scripts/           deobfuscator, pretty-printer, config client, image collector
```

The raw captures, decoded configs and the kit's own code contain the live kit and its config key. They are kept out of this repository on purpose and are excluded by `.gitignore`.

### Scripts

| Script | Purpose |
|---|---|
| `scripts/deob.py` | Static deobfuscator for `javascript-obfuscator` output: custom-alphabet base64 string array with checksum rotation, per-scope offset wrappers, key-map objects and constant folding. The target is treated as text only; nothing reaches a JavaScript engine. |
| `scripts/jsfmt.py` | Tokenizer-based pretty lister and string extractor for minified JavaScript |
| `scripts/fetch_config.py` | Requests the campaign config (one read-only GET) and decodes the response |
| `scripts/collect_images.py` | Downloads the images a campaign config refers to (GET only), verifies magic bytes and builds a local contact sheet |
| `scripts/mk_obf_sample.py` | Builds a synthetic obfuscated sample plus a plain reference to validate `deob.py` |
| `scripts/selftest.js`, `scripts/selfcheck.js` | Self-check for `jsfmt.py`: the listed version of the project's own test script must behave like the original |
| `scripts/selfcheck2.js` | Self-check for `deob.py`: the synthetic sample, its deobfuscated version and the plain reference must produce the same output |
| `scripts/dbg_*.py` | Debug helpers used while building the deobfuscator |

### Requirements

Python 3 (standard library only). Node.js is needed only for the two self-checks.

### Reproducing the deobfuscator check

The check uses only the synthetic sample, so no kit code is needed or executed:

```
python -I scripts/mk_obf_sample.py out
python -I scripts/deob.py out/obf_sample.js out/deob.js out/deob.map.tsv out/deob.strings.tsv out/deob.report.txt
node scripts/selfcheck2.js out/obf_sample.js out/deob.js out/plain_ref.js
```

The last command prints the output of all three scripts and ends with `ALL IDENTICAL: true`.

---

## 14. Appendix: config protocol

Reconstructed from the deobfuscated `app.js` and confirmed against the live server.

**Request**

```
GET <origin>/v1/api/?appid=<random>&functionId=<random>
user-signature: <random 8-16 alphanumeric characters>:<encoded>
```

where

```
encoded   = shift(base64url_nopad(utf8(XOR(plaintext, "box_project_secret_key_2025" + random))))
plaintext = {"project": "<3-character campaign ID>", "pjkey": "<4 random alphanumeric characters>", "ts": <milliseconds>}
```

`shift` moves characters by -1, -3 or -7 depending on the index. The inverse operation is applied when decoding.

**Response**

```
<random>:<encoded>
```

The separator is the first `:`. The payload is decoded by undoing the shift, decoding base64url, applying the XOR with the key `pjkey + random` and reading the result as UTF-8. The result is the campaign configuration as JSON (prize text, survey, fake winners, share links, ad links, analytics IDs).

**Why this matters**

As described in [section 5.3](#53-config-retrieval), the fixed secret and the client-chosen response key let anyone who has read `app.js` request and decode the configuration without a browser and without running any scam code. This is what allowed the Swiss and the English variants to be compared directly. The "encryption" only hides the configuration from casual inspection.

**Decoy path**

The kit randomly chooses between the real request and a decoy `GET /log/m?std=<timestamp>`. The decoy was identified in the code and not analysed further.
