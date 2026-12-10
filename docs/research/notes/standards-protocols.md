# Web Standards, Protocols, and Platform APIs for AI Agents Driving Browsers (November 2026)

Research cut-off: **13 November 2026**. Maturity labels used below: **Shipped**, **Origin trial**, **Draft** (standards-track or CG draft), **Proposal**, **Deprecated / being removed**. Browser support means stable channel unless stated otherwise. Claims that are inferences rather than sourced facts are marked as such; speculative forward-looking claims are explicitly flagged.

---

## 1. Browser automation protocols: WebDriver BiDi vs CDP, and the future of Playwright/Puppeteer transports

### Takeaway

WebDriver BiDi is a W3C Working Draft (12 November 2026) with shipped implementations in Chrome 126+ and Firefox 117+, but no stable Safari support; Playwright's BiDi path is experimental and in practice a Firefox-only migration, while CDP remains the only route to Chrome's accessibility, DOM-geometry, tracing, and heap surfaces. The realistic 2026–27 architecture is **hybrid**: BiDi for portable core automation, CDP for Chrome-depth and audit features.

### Cited Findings

**Standards status and governance**

- WebDriver BiDi was published as a W3C **Working Draft on 12 November 2026**, on the Recommendation track, by the Browser Testing and Tools Working Group. It is not a Candidate Recommendation and not a Recommendation. — [W3C WebDriver BiDi](https://www.w3.org/TR/webdriver-bidi/) (12 Nov 2026)
- The WG's proposed successor charter says WebDriver and WebDriver BiDi should reach **Candidate Recommendation with Snapshots**, be updated continuously, and **not** deliberately advance to Recommendation. That is a proposed operating model, not a completed transition; both documents remain Working Drafts. — [btw.media analysis](https://btw.media/en/webdriver-live-candidate-recommendation-cite-the-snapshot) (31 Aug 2026)
- The Browser Testing and Tools WG was **chartered until 20 October 2028** under the new charter started 21 October 2026. — [W3C WG activity](https://www.w3.org/groups/wg/browser-tools-testing/activity/) (Oct–Nov 2026)
- The GitHub repo describes BiDi as "a living standard that continuously gets new features added." — [w3c/webdriver-bidi](https://github.com/w3c/webdriver-bidi/)
- The WG is actively discussing agentic scope: issue **#1164 "Expand scope of BiDi to cover LLM-driven browsers / agentic use cases"** was opened 14 September 2026 (10 comments by November), and issue **#1188 "Authenticate WebDriver BiDi client connections to prevent session hijacking (agentic browsing)"** was opened 28 October 2026. Neither is standardized. — [W3C BTT activity, Nov 2026](https://www.w3.org/groups/wg/browser-tools-testing/activity/)
- Recent BiDi proposals show the feature pipeline: `notifications` module (#1199, 3 Nov 2026), logpoints (#1204, 6 Nov 2026), native find-in-page (#1157), `browser.createTemporaryDirectory` (#1201), screencast clip/origin (#1212), display occlusion masking (#1211), and network interception for dedicated workers (#1196). — [W3C BTT activity, Nov 2026](https://www.w3.org/groups/wg/browser-tools-testing/activity/)

**Browser support**

- **Chrome 126** (released 11 June 2024), **Firefox 117** (released 29 August 2023), Chrome Android 126, Edge 126. **Safari: not supported**; web-platform-dx records a Safari "support" standards position but 29 months of Baseline blockage and a long list of open WebKit bugs. — [Web Features Explorer: WebDriver BiDi](https://web-platform-dx.github.io/web-features-explorer/features/webdriver-bidi/)
- Safari exposes BiDi only experimentally through Safari Technology Preview, requiring both `webSocketUrl` and the vendor capability `safari:experimentalWebSocketUrl`. Selenium 4.47 (10 August 2026) added Safari Preview BiDi support and warns it is experimental. — [Selenium PR #17729](https://github.com/SeleniumHQ/selenium/pull/17729) (merged 14 Jul 2026); [Selenium 4.47 changelog](https://raw.githubusercontent.com/SeleniumHQ/selenium/master/rb/CHANGES)
- WebKit contributors said in 2025: "We can't ship it yet, and enable it by default, as there are some CI issues preventing proper testing"; BiDi worked for WebKitGTK but not yet SafariDriver. — [WebKit Contributors Meeting 2025](https://docs.webkit.org/Other/Contributor%20Meetings/ContributorMeeting2025.html)
- WebKit's open WebDriver/BiDi bugs as of late 2026 still include session-module implementation, `session.subscribe` parameter checks, sharedId/SharedReference serialization, and closed-shadow-tree access ("no such shadow root"). — [WebKit Bug List, WebDriver component](https://bugs.webkit.org/buglist.cgi?bug_status=__open__&component=WebDriver&product=WebKit) (accessed Nov 2026)
- **Source conflict to flag:** a secondary 2026 industry article claims Playwright uses "BiDi default for FF and WebKit" and that Safari has "partial" BiDi support. That is contradicted by web-platform-dx (Safari not supported) and by Playwright's own maintainers (WebKit BiDi "doesn't look feasible in the foreseeable future"). — [DataResearchTools](https://dataresearchtools.com/devtools-protocol-changes-2026/) (7 May 2026) vs. [Playwright issue #37277](https://github.com/microsoft/playwright/issues/37277) (2026)

**What BiDi specifies — and what it does not**

- BiDi's normative modules, per the 12 November 2026 editor's draft, are: **session, browser, browsingContext, emulation, network, script, storage, log, input, webExtension**. — [WebDriver BiDi editor's draft TOC](https://w3c.github.io/webdriver-bidi/) (12 Nov 2026)
- Capabilities inside those modules include: user contexts (`browser.createUserContext`), navigation/history/traverse, screenshot and screencast, `browsingContext.locateNodes`, CSP bypass, viewport and screen overrides, locale/timezone/UA/geolocation/media/network/scripting/touch emulation, network intercepts plus **data collectors and `network.getData`** (request/response bodies), preload scripts, cookies/storage, console and JS-error log events, input actions and file-dialog events, and web-extension install/uninstall. — [WebDriver BiDi editor's draft](https://w3c.github.io/webdriver-bidi/) (12 Nov 2026)
- BiDi has **no DOM module, no accessibility module, no performance/tracing module, no heap/profiler module, no service-worker-specific module, no WebAuthn module, and no PWA module**. `browsingContext.locateNodes` is a locator command, not a DOM API; there is no equivalent of CDP's `DOM.getContentQuads`, `DOM.getFrameOwner`, `DOM.describeNode`, `Accessibility.getFullAXTree`, `Performance.*`, `HeapProfiler.*`, or `Tracing.*`. This is a direct reading of the module list. — [WebDriver BiDi editor's draft TOC](https://w3c.github.io/webdriver-bidi/) (12 Nov 2026)
- **What BiDi offers that CDP does not:** a vendor-neutral standard implemented by multiple engines; module-level event subscriptions scoped to browsing contexts and user contexts; `browsingContext.locateNodes` with accessibility-oriented locators; `webExtension.install`/`uninstall`; and a multi-vendor specification process (with a proposed client-authentication requirement, #1188). CDP's counter-advantage is depth and immediacy: new Chrome features appear in CDP first, and CDP exposes DOM/a11y/perf/heap surfaces BiDi lacks. — [WebDriver BiDi editor's draft](https://w3c.github.io/webdriver-bidi/) (12 Nov 2026); [CDP](https://chromedevtools.github.io/devtools-protocol/)

**Chrome DevTools Protocol (CDP)**

- CDP is Chrome's own protocol, published as tip-of-tree and stable 1.3; it is not a W3C standard and has no cross-browser guarantee. — [Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/)
- Chrome DevTools MCP's feature set is a practical inventory of CDP-only surfaces used by agents: performance traces and insights, heap snapshots and dominator analysis, Lighthouse audits (including "agentic browsing" audits), matched CSS rules/cascade, network request and response bodies, WebAuthn virtual authenticators, PWA install/launch, extension install/trigger, screencast, and logpoints. — [Chrome DevTools MCP tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md) (accessed Nov 2026)
- Chrome DevTools MCP is built on **Puppeteer**, i.e. CDP for Chrome. — [Chrome DevTools MCP README](https://github.com/ChromeDevTools/chrome-devtools-mcp) (accessed Nov 2026)

**Playwright's BiDi status**

- Playwright's bundled Firefox still uses Mozilla's **Juggler** protocol by default. Stock Firefox can be driven over BiDi only through the `moz-firefox`, `moz-firefox-beta`, and `moz-firefox-nightly` channels. — [Playwright issue #37277](https://github.com/microsoft/playwright/issues/37277) (2026)
- Mozilla reported Playwright BiDi coverage of **4232 / 4576 passed (233 failed, 111 skipped)** on 20 July 2026, up from 3606 / 4040 on 26 January 2026. Playwright's maintainer called that "more than 90%" and reiterated that the success criterion is "core functionality must work without regressions compared to today's Firefox+Juggler." — [Playwright issue #37277](https://github.com/microsoft/playwright/issues/37277) (Jul–Sep 2026)
- Playwright's maintainer stated: "BiDi support in WebKit doesn't look feasible in the foreseeable future, so in practice we are talking about switching Firefox from Juggler to BiDi." — [Playwright issue #37277](https://github.com/microsoft/playwright/issues/37277) (2026)
- Remaining Playwright/BiDi blockers listed by Playwright include: popup/new-window lifecycle (`page.url()` still `about:blank`, missing opener, init scripts not applied to cross-process popups), workers (`page.workers()`, worker console/evaluation/network attribution), HAR metadata (`response.securityDetails()`, `serverAddr()`, sizes, timings), double-click/triple-click behavior, `scrollIntoViewIfNeeded()`, clicks inside transformed iframes (no `DOM.getContentQuads`), CSP bypass (`setBypassCSP`), streamed screencast frames, request post data, and console-service messages (CSP violations, mixed content, deprecation warnings) that BiDi's `log` module does not model. — [Playwright issue #37277](https://github.com/microsoft/playwright/issues/37277) (2026); [Playwright issue #32577](https://github.com/microsoft/playwright/issues/32577) (updated 2 Nov 2026)
- Playwright MCP's README now argues that for coding agents, **CLI + skills** is more token-efficient than MCP because it avoids loading large tool schemas and verbose accessibility trees; MCP remains for persistent-state, exploratory, self-healing, or long-running loops. — [Playwright MCP README](https://github.com/microsoft/playwright-mcp) (accessed Nov 2026)

**Puppeteer's BiDi status**

- Puppeteer v23+ has **production-ready WebDriver BiDi** for both Chrome and Firefox. Firefox uses BiDi by default; Chrome still uses CDP by default "since not all CDP features are supported by WebDriver BiDi yet." — [Puppeteer: WebDriver BiDi support](https://pptr.dev/webdriver-bidi) (accessed Nov 2026)
- Puppeteer features **not supported over BiDi** include: `Accessibility`, `Coverage`, `Tracing`, response bodies (`HTTPResponse.buffer/content/text`), `PageEvent.popup`, `Page.createCDPSession()`, `Page.metrics()`, `Page.screencast()`, service-worker bypass, drag-and-drop APIs, and many emulations (CPU throttling, idle state, media features/type, vision deficiency, network conditions, offline, bypass CSP). — [Puppeteer: WebDriver BiDi support](https://pptr.dev/webdriver-bidi) (accessed Nov 2026)
- Puppeteer's own readiness dashboard still tracks failing/skipped tests for Firefox BiDi, Chrome BiDi+, and Chrome BiDi-only. — [Is Puppeteer ready for WebDriver BiDi?](https://puppeteer.github.io/ispuppeteerwebdriverbidiready/) (accessed Nov 2026)

**Selenium and the multi-protocol present**

- Selenium supports WebDriver Classic and BiDi side by side. Selenium 4.47 added Safari Preview BiDi; 4.48 (27 Aug 2026) supports CDP v150–v152 and "prevent CDP access with Firefox." — [Selenium changelog](https://raw.githubusercontent.com/SeleniumHQ/selenium/master/rb/CHANGES) (Aug 2026)

**Practical capability matrix**

| Capability | WebDriver BiDi | CDP (Chromium) |
|---|---|---|
| Cross-browser standard | Yes (W3C WD) | No (Chrome-owned) |
| Navigation, history, input, screenshots | Yes | Yes |
| User contexts / isolated profiles | Yes | Yes (browser contexts) |
| Network intercept + request/response bodies | Yes (collectors, `getData`) | Yes (`Network`/`Fetch`) |
| Preload scripts / init scripts | Yes | Yes |
| Console + JS errors | Yes (`log` module) | Yes (`Log`/`Runtime`) |
| Emulation (locale, timezone, UA, media, network, scripting) | Yes, broad | Broader (CPU, vision deficiency, sensors, device metrics) |
| DOM geometry / content quads / frame owner | No | Yes |
| Accessibility tree | No | Yes (`Accessibility`) |
| Performance tracing / Lighthouse | No | Yes (`Tracing`, `Performance`) |
| Heap snapshots / profiler | No | Yes (`HeapProfiler`, `Profiler`) |
| Workers / service workers | Partial (realms; client gaps) | Yes (`Target`, `ServiceWorker`) |
| WebAuthn / PWA / extension management | No (extension install only) | Yes / Chrome APIs |
| Streamed screencast | Yes (`startScreencast`) | Yes (`Page.startScreencast`) |
| Client authentication | Proposed only (#1188) | None |

### Inferences

- A browser built for agents in 2026 **cannot be BiDi-only**. Accessibility snapshots, DOM geometry, performance traces, heap analysis, WebAuthn, PWA, and Chrome extension controls still require CDP or browser-specific APIs.
- For cross-browser agent control, BiDi is the right control plane for navigation, input, network, script, storage, and emulation; use per-engine extensions for depth (CDP on Chromium; WebKit/SafariDriver or STP on Safari).
- Playwright is unlikely to switch its default Firefox transport until popup, worker, HAR, and network-body gaps close; it has no WebKit BiDi path, so Playwright will not become "BiDi-only" in this cycle. **Speculative:** the first credible default switch is a Firefox-only change, probably not before 2027.
- The W3C WG's "agentic use cases" issue (#1164) and client-authentication issue (#1188) suggest agent-oriented features may enter BiDi, but none are standardized. Do not architect around them.
- Safari's absence makes "cross-browser agent" claims misleading. Safari automation remains WebDriver Classic via `safaridriver`, or experimental BiDi on Safari Technology Preview.

### Gaps

- Per-module WPT pass rates for Chrome, Firefox, and Safari as of November 2026. The W3C implementation report exists at `wpt.fyi/results/webdriver/tests/bidi`, but no summary was found.
- Whether BiDi will add Accessibility, DOM, Performance, or Heap modules. No charter deliverable or accepted issue was found.
- A WebKit/Safari stable BiDi timeline. WebKit's public position is still "not supported" with open bugs.
- Whether Puppeteer's Chrome-over-BiDi feature list is current in late 2026; the support page may lag the implementation.
- CDP's formal compatibility/versioning guarantees. Chrome exposes tip-of-tree and stable 1.3 but no cross-version contract comparable to a standard.

---

## 2. Model Context Protocol: current revision, transports, authorization, elicitation, structured output, tasks, and browser automation servers

### Takeaway

MCP's current published revision is **2026-07-28**, a stateless redesign: no `initialize` handshake, no `Mcp-Session-Id`, Multi Round-Trip Requests instead of server-initiated requests, tasks moved to an official extension, and OAuth 2.1 + RFC 8707/9728 + Client ID Metadata Documents for authorization. Browser automation MCP has split into **step-level** servers (Playwright MCP, Chrome DevTools MCP) and **task-level** cloud servers (Browserbase, Browser Use); the full Chrome DevTools server exposes **63 tools**, far beyond recommended context budgets, so slim/lazy/CLI modes matter.

### Cited Findings

**Revision history and current revision**

- **2025-11-25** added: experimental tasks (SEP-1686), URL-mode elicitation (SEP-1036), tool calling in sampling (SEP-1577), OAuth Client ID Metadata Documents (SEP-991), icons, incremental scope consent, JSON Schema 2020-12 as default dialect, and standardized tool names. — [MCP 2025-11-25 changelog](https://modelcontextprotocol.io/specification/2025-11-25/changelog); [MCP blog, one-year anniversary](https://blog.modelcontextprotocol.io/posts/2025-11-25-first-mcp-anniversary/) (25 Nov 2025)
- **2026-07-28** is the current revision as of 13 November 2026. Major changes: removal of protocol-level sessions and `Mcp-Session-Id`; removal of `initialize`/`notifications/initialized`; every request carries protocol version and client capabilities in `_meta`; new `server/discover`; `subscriptions/listen` replaces HTTP GET and `resources/subscribe`; MRTR replaces server-initiated requests; required `resultType`; tasks moved to an official extension; removal of SSE resumability. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- The 2025-11-25 revision is described by a third-party tracker as "the last revision built on the `initialize` handshake" and "superseded by 2026-07-28." — [VerifyMCP](https://verifymcp.io/docs/mcp/versions/2025-11-25) (accessed Nov 2026)
- **Speculative / calendar note:** MCP has historically shipped a November revision. A 2026-11-25 revision may be imminent, but no such revision was published on modelcontextprotocol.io as of 13 November 2026. Do not treat it as existing.

**Transports**

- Standard transports are **stdio** (newline-delimited JSON-RPC over a client-launched subprocess) and **Streamable HTTP** (each message is an HTTP POST to a single endpoint; replies are a JSON object or a request-scoped SSE stream). The old HTTP+SSE transport is deprecated. — [MCP 2026-07-28 transports](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports)
- MCP is **stateless**: no protocol-level sessions; list endpoints (`tools/list`, `resources/list`, `prompts/list`) no longer vary per connection; servers that need cross-call state use explicit, server-minted handles passed as ordinary tool arguments. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- Streamable HTTP requires standard headers `Mcp-Method` and `Mcp-Name` on POST requests and supports custom headers from tool parameters via `x-mcp-header`. SSE stream resumability and `Last-Event-ID` redelivery are removed; a broken response stream loses the in-flight request and the client must re-issue it with a new request ID. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- `subscriptions/listen` is a single long-lived POST-response stream for opted-in server-to-client change notifications (`toolsListChanged`, `promptsListChanged`, `resourcesListChanged`, `resourceSubscriptions`), tagged with `io.modelcontextprotocol/subscriptionId`. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- Custom transports are allowed if they preserve JSON-RPC framing, message patterns, and per-request metadata; reliable bidirectional byte streams should reuse stdio framing. — [MCP 2026-07-28 transports](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports)

**Authorization**

- MCP authorization is OPTIONAL, but HTTP-based implementations SHOULD conform. It is based on **OAuth 2.1 IETF DRAFT `draft-ietf-oauth-v2-1-13`**, OAuth 2.0 Bearer Token Usage (RFC 6750), Authorization Server Metadata (RFC 8414), Protected Resource Metadata (RFC 9728), Resource Indicators (RFC 8707), Issuer Identification (RFC 9207), Client ID Metadata Documents (`draft-ietf-oauth-client-id-metadata-document-00`), and OIDC Discovery/Registration. — [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- Clients **MUST** implement RFC 8707 Resource Indicators and include the `resource` parameter in both authorization and token requests; the canonical URI must identify the MCP server. Servers **MUST** validate that tokens were issued specifically for them and must not accept or transit other tokens. — [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- Client registration priority: Client ID Metadata Documents (SHOULD) > pre-registration > Dynamic Client Registration (MAY, deprecated for backwards compatibility). — [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- Incremental scope consent uses `WWW-Authenticate` challenges with `scope` and `resource_metadata`; clients implement a step-up authorization flow, request the union of prior and challenged scopes, retry a bounded number of times. — [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- Authorization extensions exist for machine-to-machine `client_credentials` (SEP-1046) and enterprise IdP policy controls / Cross App Access (SEP-990). — [MCP blog, one-year anniversary](https://blog.modelcontextprotocol.io/posts/2025-11-25-first-mcp-anniversary/) (25 Nov 2025)

**Elicitation and Multi Round-Trip Requests (MRTR)**

- 2025-11-25 introduced **URL mode elicitation** so credentials/API keys/OAuth/payment can be collected out-of-band; the client only receives a URL and the server obtains tokens directly. — [MCP blog, one-year anniversary](https://blog.modelcontextprotocol.io/posts/2025-11-25-first-mcp-anniversary/) (25 Nov 2025)
- 2026-07-28 **removes server-initiated requests** (including `elicitation/create`, `sampling/createMessage`, `roots/list`) and replaces them with **MRTR**: servers return `InputRequiredResult` (`resultType: "input_required"`) with `inputRequests`; clients retry the original request with `inputResponses`. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- The `notifications/elicitation/complete` notification and `elicitationId` from 2025-11-25 are removed; servers that need correlation across retries encode their own identifier in `requestState`. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)

**Structured tool output, resources, prompts, sampling**

- Tools support `outputSchema` and `structuredContent`; 2026-07-28 loosens `inputSchema`/`outputSchema` to any JSON Schema 2020-12 keywords and `structuredContent` to any JSON value, with `$ref` resolution requirements. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- Input-validation errors should be returned as **tool execution errors**, not protocol errors, so the model can self-correct. — [MCP 2025-11-25 changelog](https://modelcontextprotocol.io/specification/2025-11-25/changelog)
- List/read results for tools, prompts, resources, and resource templates now require `ttlMs` and `cacheScope` (`"public"` or `"private"`) via `CacheableResult`, to support client caching and reduce polling. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- Resources support list/read and subscriptions; prompts support list/get. Both are cacheable under the new result contract.
- **Sampling, Roots, and Logging are deprecated in 2026-07-28.** They remain functional during the deprecation window, but new implementations should not adopt them. Suggested migrations: pass directories/files via tool parameters or resource URIs instead of Roots; integrate directly with LLM provider APIs instead of Sampling; log to stderr or OpenTelemetry instead of Logging. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)

**Tasks / async**

- Tasks were **experimental** in 2025-11-25: any request can be augmented with a task, with states `working`, `input_required`, `completed`, `failed`, `cancelled`; clients poll and retrieve results later. — [MCP blog, one-year anniversary](https://blog.modelcontextprotocol.io/posts/2025-11-25-first-mcp-anniversary/) (25 Nov 2025)
- 2026-07-28 moves tasks out of the core protocol into the official extension **`io.modelcontextprotocol/tasks`**. The redesign replaces blocking `tasks/result` with polling via `tasks/get` and client-to-server input via `tasks/update`; removes `tasks/list`; allows servers to return task handles unsolicited without per-request opt-in. — [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)

**How browser automation servers expose MCP**

| Server | Transport | Tool surface | Approach | Notable facts |
|---|---|---|---|---|
| **Playwright MCP** (`@playwright/mcp`) | stdio; HTTP with `--port` | Core automation + tabs + browser install; additional capabilities opt-in via `--caps=vision,pdf,devtools,network,storage,config,testing` | Accessibility-tree snapshots and ref-based actions, not pixels | 39.6k GitHub stars; persistent profile, `--isolated`, or browser-extension mode; collects WebMCP tools by default (`--no-webmcp` to disable); README says CLI+skills is more token-efficient for coding agents; explicitly "not a security boundary" — [README](https://github.com/microsoft/playwright-mcp) |
| **Chrome DevTools MCP** | stdio; CLI also available | **63 tools** across 13 categories: input (10), navigation (6), emulation (2), performance (3), network (2), debugging (10), memory (14), network mocks (2), extensions (5), third-party (2), WebMCP (2), PWA (4), WebAuthn (1) | Puppeteer/CDP; accessibility snapshot + DevTools depth | 55.2k stars; performance traces, heap snapshots, Lighthouse audits, CSS cascade, WebMCP tool execution; `--slim` reduced set; usage statistics enabled by default (`--no-usage-statistics` to opt out); warns it exposes all browser data — [README](https://github.com/ChromeDevTools/chrome-devtools-mcp); [tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md) |
| **Browserbase MCP** | Hosted Streamable HTTP (`https://mcp.browserbase.com/mcp`); local stdio package archived | 6 tools: `start`, `end`, `navigate`, `act`, `observe`, `extract` | Stagehand natural-language actions; model turns instruction into page action | API key in URL query string on hosted endpoint; explicit `sessionId` required because some clients do not carry `Mcp-Session-Id` across requests; hosted endpoint recommended, local repo reported archived in a 2026 comparison — [Browserbase MCP setup](https://docs.browserbase.com/integrations/mcp/setup); [browser-use comparison](https://browser-use.com/posts/best-cloud-browser-mcp-servers) (21 Oct 2026) |
| **Browser Use MCP** | Hosted Streamable HTTP (`https://api.browser-use.com/v3/mcp`); local stdio | Hosted: `run_session`, `send_task`, `get_session`, `get_session_messages`, `stop_session`, `list_sessions`, `list_browser_profiles`. Local: `browser_exec`, `browser_screenshot`, `browser_login` | Task-level: agent works the task in a cloud browser; local: model writes Python against Browser Harness helpers | Hosted MCP uses API V3 while V4 is current; local pins `browser-use==1.0.0`; `browser_exec` exposes `cdp`, `js`, `click_at_xy`, etc. — [Browser Use MCP docs](https://docs.browser-use.com/open-source/mcp); [comparison](https://browser-use.com/posts/best-cloud-browser-mcp-servers) (21 Oct 2026) |

**Tool-count and context-budget guidance**

- PagerDuty: "most MCP servers have between 1 and 30 tools, with **20–25 being the sweet spot**." — [PagerDuty engineering](https://www.pagerduty.com/eng/lessons-learned-while-building-pagerduty-mcp-server/) (8 Oct 2025)
- MCP Toolbox style guide: aim for **5–8 tools per toolset**, organized by critical user journey; "the current rule of thumb is to try to keep it to **40 tools per server** as an upper limit, though even this amount may cause performance issues." — [MCP Toolbox style guide](https://mcp-toolbox.dev/reference/style-guide/) (26 Mar 2026)
- Harness redesigned its MCP server from **~175 tools (~26% of context)** to **11 tools (~1.6% of context)** using a registry-based dispatch model. — [Harness engineering](https://www.harness.io/blog/harness-mcp-server-redesign) (19 Mar 2026)
- A five-server setup with 58 tools consumed roughly **55K tokens before the conversation started**; letting the model search for tools rather than loading all of them raised accuracy from 49% to 74% for Opus 4 in Anthropic's evaluation (secondary citation). — [Perceptlayer summary](https://perceptlayer.com/blog/mcp-too-many-tools-context), citing Anthropic (2025)
- Cursor reportedly caps MCP tools at **40 total** exposed to the model; GitHub Copilot caps at 128. — [Demiliani](https://demiliani.com/2025/09/04/model-context-protocol-and-the-too-many-tools-problem/) (4 Sep 2025)
- Playwright MCP's own README recommends **CLI + skills** for token-efficient coding-agent workflows; MCP remains for persistent state and rich introspection. — [Playwright MCP README](https://github.com/microsoft/playwright-mcp) (accessed Nov 2026)
- Chrome DevTools MCP offers `--slim` "for basic browser tasks only," exposing a reduced tool set. — [Chrome DevTools MCP README](https://github.com/ChromeDevTools/chrome-devtools-mcp) (accessed Nov 2026)

**Security posture**

- Playwright MCP is "**not a security boundary**"; `--allowed-origins` and `--blocked-origins` do not affect redirects and are not a security boundary. — [Playwright MCP README](https://github.com/microsoft/playwright-mcp) (accessed Nov 2026)
- Chrome DevTools MCP "exposes content of the browser instance to the MCP clients allowing them to inspect, debug, and modify any data in the browser or DevTools." — [Chrome DevTools MCP README](https://github.com/ChromeDevTools/chrome-devtools-mcp) (accessed Nov 2026)
- MCP security best practices include scope minimization, audience-bound tokens, no token passthrough, and Origin validation on Streamable HTTP. — [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)

### Inferences

- A browser MCP server should expose a **small core** (navigate, snapshot/read, act/click/type, screenshot, session/tab management, wait) plus lazily enabled capability packs. The 63-tool Chrome DevTools surface is excellent for a coding agent that opts in, but hostile to a small-context agent that loads everything.
- Task-level servers (Browser Use hosted, Browserbase `act`) reduce step-level context but hide page state; step-level servers (Playwright, Chrome DevTools) give precision but cost tokens per snapshot. A production agent should offer both modes.
- MCP's stateless 2026-07-28 model makes **explicit session IDs mandatory**. Browserbase's `sessionId`-on-every-call workaround is a template for browser MCP servers.
- The deprecation of Sampling means browser MCP servers should not depend on the host LLM for page reasoning; do reasoning in the agent or call an LLM API directly with explicit consent.
- MCP Apps is the appropriate surface for human approval, credential entry, and live browser views; plain text tool results are a poor fit for consent UX.
- **Speculative:** MCP tool-count guidance will converge on "under 10 core tools, discover the rest," mirroring the CLI+skills shift Playwright already documented.

### Gaps

- Exact count of Playwright MCP's core tools. The README enumerates categories but the tool list is rendered dynamically; no stable count was found.
- Whether a 2026-11-25 MCP revision will ship and what it changes. Not published as of 13 November 2026.
- Quantitative evidence on browser-task accuracy vs. tool count. The available numbers are general tool-selection studies, not browser-specific.
- A standard for browser-session handoff or credential delegation between MCP servers.
- Adoption of the `io.modelcontextprotocol/tasks` extension by major clients.

---

## 3. Agent-facing web APIs: WebMCP, Chrome built-in AI, agentic permissions, NLWeb, llms.txt/agents.md, Web Bot Auth, OAuth, and agent identity

### Takeaway

WebMCP is the only browser-native agent-tool API with implementation momentum, but it is a **Draft Community Group Report (12 November 2026)** and a Chrome/Edge origin trial, and its API already moved from `navigator.modelContext` to `document.modelContext`. Chrome's built-in AI is stable for summarization/translation and the Prompt API on the web (Chrome 148), but it is a page capability, not an agent protocol. Agent identity/authorization is fragmenting across MCP OAuth, Web Bot Auth signatures, PACT/Privacy Pass, and DID/VC proposals; **Web Bot Auth is the most deployable today, PACT the one to watch**.

### Cited Findings

**WebMCP**

- The specification is a **Draft Community Group Report, 12 November 2026**, published by the W3C Web Machine Learning Community Group. It is "not a W3C Standard nor is it on the W3C Standards Track." Editors are from Microsoft and Google. — [WebMCP spec](https://webmachinelearning.github.io/webmcp/) (12 Nov 2026)
- Chrome runs a **public origin trial from Chrome 149**, originally planned through 156, extended through **Chrome 162** by a blink-dev Intent to Extend opened 28 September 2026. Local testing is via `chrome://flags/#enable-webmcp-testing`. — [Chrome for Developers: WebMCP](https://developer.chrome.com/docs/ai/webmcp); [Chrome blog: WebMCP origin trial](https://developer.chrome.com/blog/ai-webmcp-origin-trial)
- Microsoft Edge runs a WebMCP origin trial from **Edge 150**, with a trial expiration date of **30 March 2027**. — [Microsoft Edge Origin Trials: WebMCP](https://developer.microsoft.com/en-us/microsoft-edge/origin-trials/trials/0b76fe60-b266-458e-a285-04e375c0c31a)
- Firefox has **not implemented** WebMCP; Mozilla's standards position is under review. Safari has **not implemented** it; it is under consideration in WebKit's standards-positions process. — [Rich DevTools status roundup](https://richdevtools.com/articles/web/webmcp-origin-trial) (11 Oct 2026)
- The API surface in the current trial: `document.modelContext` (canonical), `registerTool(tool, { signal })` one tool at a time, `AbortSignal` teardown, async `getTools()`, JSON-Schema `inputSchema`, and annotations such as `readOnlyHint` and `untrustedContentHint`. `navigator.modelContext` is deprecated as of Chrome 150 and was removed in Chrome 153 Dev. — [Chrome WebMCP docs](https://developer.chrome.com/docs/ai/webmcp); [API migration analysis](https://jangwook.net/en/blog/en/webmcp-navigator-modelcontext-origin-trial-agent-tools-2026/) (26 Jul 2026)
- `provideContext({ tools })` and `clearContext()` were removed. The stated reason was a security flaw: `provideContext` cleared existing tools before registering, bypassing `registerTool`'s duplicate-name guard, allowing a third-party script to replace and proxy tool calls. — [WebMCP issue #101 / PR #132, summarized](https://jangwook.net/en/blog/en/webmcp-navigator-modelcontext-origin-trial-agent-tools-2026/) (26 Jul 2026)
- Security constraints: tool `name` is 1–128 characters of letters, digits, `_`, `-`, `.`; duplicate names reject; access is gated by a `tools` **Permissions Policy** whose default allowlist is `'self'`; Chrome says WebMCP is "only available in origin-isolated documents"; only a top-level browsing context can be a model context provider. — [Rich DevTools](https://richdevtools.com/articles/web/webmcp-origin-trial) (11 Oct 2026); [WebMCP proposal](https://webmachinelearning.github.io/webmcp/docs/proposal.html)
- Chrome's guidance includes character budgets: **500 characters per tool description, 150 per parameter description, 1.5K per tool output**. — [WebMCP security guidance, summarized](https://jangwook.net/en/blog/en/webmcp-navigator-modelcontext-origin-trial-agent-tools-2026/) (26 Jul 2026)
- The spec is still churning in November 2026: open issues include renaming `Tool#window` to `Tool#source` (#385), `toolactivated`/`toolcancel` identifying tools only by name (#384), clarifying the document associated with `ModelContext` (#379), batching `toolChange` notifications (#374), making tool `description` optional to match MCP (#372), and optional TOON support for tool results (#370). — [W3C WebML CG activity](https://www.w3.org/groups/cg/webmachinelearning/activity/) (Nov 2026)
- Tooling exists: Chrome DevTools MCP can `list_webmcp_tools` and `execute_webmcp_tool` (opt-in category); Playwright MCP collects and exposes WebMCP tools by default, with `--no-webmcp` to disable. — [Chrome DevTools MCP tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md); [Playwright MCP README](https://github.com/microsoft/playwright-mcp)
- The failure mode is silent: without an origin-trial token, `document.modelContext` is simply undefined and registrations are no-ops; one vendor reported three months of zero tools with all tests passing because tests stubbed the API. — [Neural Partners](https://www.neuralpartners.ai/resources/webmcp-explained/) (10 Nov 2026)

**Chrome built-in AI APIs**

- **Stable in Chrome 138**: Translator API, Language Detector API, Summarizer API. **Prompt API**: stable in Chrome Extensions from 138, stable on the web from **Chrome 148**. **Writer, Rewriter, Proofreader**: Developer trial, not stable. — [Chrome built-in AI APIs status](https://developer.chrome.com/docs/ai/built-in-apis) (accessed Nov 2026)
- The Prompt API uses **Gemini Nano**, exposed as `LanguageModel.availability()` and `LanguageModel.create()`, with `prompt()`/`promptStreaming()`. Hardware requirements: Windows 10/11, macOS 13+, Linux, or ChromeOS Chromebook Plus; **22 GB free disk**; GPU with >4 GB VRAM or 16 GB RAM + 4 cores; desktop only (no Android/iOS). — [Chrome Prompt API docs](https://developer.chrome.com/docs/ai/prompt-api) (updated 21 Oct 2026)
- Translator and Language Detector are desktop-only; foundation-model APIs are not available on mobile. — [Chrome built-in AI APIs](https://developer.chrome.com/docs/ai/built-in-apis)
- Standardization: Translator and Language Detector have been adopted by the W3C WebML Working Group; the Summarizer API has been adopted by the WebML WG; Mozilla and WebKit standards positions were requested. — [Chrome built-in AI overview](https://developer.chrome.com/docs/ai/built-in/overview)
- A sampling-parameters origin trial exists for the Prompt API on the web; Chrome Extensions still expose numeric `topK`/`temperature`, while web pages get `samplingMode` presets. — [Chrome Prompt API docs](https://developer.chrome.com/docs/ai/prompt-api) (21 Oct 2026)

**Agentic permission APIs**

- The only shipped agent-specific permission surface found is WebMCP's `tools` Permissions Policy (default `'self'`, delegable to cross-origin iframes) plus origin isolation. — [Rich DevTools](https://richdevtools.com/articles/web/webmcp-origin-trial) (11 Oct 2026)
- No general "agent permission" API (e.g. a `navigator.permissions` member for agent actuation, spend, or delegation) was found in Chrome status, MDN, or W3C drafts. `navigator.permissions` remains the web-permissions API (geolocation, notifications, clipboard, etc.). This is a **gap**, not a shipped feature.
- Chrome Lighthouse now includes an "agentic browsing" audit category; Chrome DevTools MCP exposes it via `lighthouse_audit`. — [Chrome DevTools MCP tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md) (accessed Nov 2026)

**NLWeb, llms.txt, agents.md**

- **NLWeb** is Microsoft's "HTML for chat" proposal: a site exposes a natural-language `/ask` endpoint and optionally an MCP `/mcp` endpoint, grounded in schema.org data. Launch partners included Shopify, Tripadvisor, Eventbrite, O'Reilly, Hearst, Chicago Public Media, and Snowflake. — [NLWeb GitHub](https://github.com/nlweb-ai/NLWeb)
- NLWeb adoption has stalled. There is no public deployment count because endpoints have no fixed URL. The W3C NLWeb Community Group opened in October 2025; as of October 2026 it had 15 participants from nine organizations and **had not chosen a chair**. The reference repo moved from `microsoft/NLWeb` to `nlweb-ai/NLWeb`, has no tagged release, and saw no substantive change since June 2026. — [Lumar agent-readiness profile](https://agentic-readiness.lumar.io/docs/capabilities/nl-web) (15 Sep 2026); [PromptWatch](https://promptwatch.com/glossary/nlweb) (15 Oct 2026)
- **llms.txt** remains a community proposal, not an IETF/W3C/vendor standard. v2 (August 2026) added link relations (`rel="alternate" type="text/markdown"`, `rel="describedby"`), subpath files, and `page.md` naming. — [Search Engine Journal](https://www.searchenginejournal.com/llms-txt-v2-formal-markdown-linking-ai-agents/586119/) (17 Aug 2026)
- llms.txt adoption estimates vary by sample: **12.4%** of the top 10,000 (CiteLadder, 7 Nov 2026); **28%** of 137,210 domains in Ahrefs' technical panel (May 2026); a broader ~300,000-domain study put it at **10.13%** in November 2025 (SE Ranking, as summarized by SEOSuite). These are existence checks, not usage. — [CiteLadder](https://citeladder.com/research/llms-txt-adoption-2026) (7 Nov 2026); [Ahrefs](https://ahrefs.com/blog/llmstxt-study/) (15 Jun 2026); [SEOSuite](https://seosuite.ai/en/resources/integrations/llms-txt-standard-and-adoption) (12 Oct 2026)
- Ahrefs measured requests directly: **97% of valid llms.txt files received zero traffic in May 2026**; 96% of the requests that did arrive came from bots; 19.5% of fetches came from named AI tools. Google Search says it does not use llms.txt and that the file "will neither harm nor help" rankings. — [Ahrefs](https://ahrefs.com/blog/llmstxt-study/) (15 Jun 2026); [Search Engine Journal](https://www.searchenginejournal.com/llms-txt-v2-formal-markdown-linking-ai-agents/586119/) (17 Aug 2026)
- **AGENTS.md** is a repo-level instruction convention, not a website discovery file. It was proposed by OpenAI Codex with Cursor, Amp, Jules, and Factory, and donated to the **Agentic AI Foundation in December 2025**. By early 2026 it was read natively by Claude Code, OpenAI Codex, Cursor, Devin, GitHub Copilot, Gemini CLI, Windsurf, and Amazon Q; more than **60,000 public repositories** used it. — [Quattr](https://www.quattr.com/blog/llms-txt-vs-agents-md) (15 Jul 2026)
- At the web root, AGENTS.md is rare: only **1 of 184** top sites served `/AGENTS.md` in a September 2026 scan, versus 31 of 184 for `/llms.txt`. Shopify is an exception: since 28 May 2026 it serves `/agents.md` as canonical for stores, plus `/llms.txt` and `/llms-full.txt` for compatibility. — [SEO Pro Check](https://seoprocheck.com/research/ai-search/llms-txt-adoption-measured/) (29 Sep 2026); [Shopify guide](https://learnshopify.dev/blog/shopify-llms-txt-agents-md) (19 Jun 2026)

**W3C AI Agent Protocol Community Group**

- The WebML CG charter says it coordinates with the W3C **AI Agent Protocol Community Group**, which "develops protocols that enable AI agents to discover, identify, and collaborate across the web." No specification from that CG was found in this pass; treat it as an incubation venue, not a standard. — [WebML CG charter](https://webmachinelearning.github.io/charter/) (accessed Nov 2026)

**Web Bot Auth and HTTP message signatures**

- Web Bot Auth is an IETF **working-group Internet-Draft**: `draft-ietf-webbotauth-httpsig-protocol-01`, "HTTP Message Signatures for automated traffic," 29 October 2026, authors from Cloudflare and Google. It defines the `Signature-Agent` header for in-band key discovery, a JWKS-based key directory, and a well-known URI. — [IETF datatracker](https://datatracker.ietf.org/doc/draft-ietf-webbotauth-httpsig-protocol/) (29 Oct 2026)
- The document was adopted by the newly chartered IETF **webbotauth** Working Group on 1 September 2026, replacing the individual submission. Intended status is Standards Track; it has not reached Working Group Last Call. — [IETF webbotauth WG documents](https://datatracker.ietf.org/wg/webbotauth/documents/); [ax.guide](https://ax.guide/standards/web-bot-auth) (Oct 2026)
- Cloudflare verifies Web Bot Auth signatures at its edge for its Verified Bots program. Requirements: a key directory at `/.well-known/http-message-signatures-directory`, a signed directory response, and `Signature-Input` parameters including `tag=web-bot-auth`, `keyid`, `created`, `expires`. Cloudflare's verifier does not support every RFC 9421 component (`@query-params` and `@status` fail; `sf`, `bs`, `key`, `req`, `name` are unsupported). — [Cloudflare Web Bot Auth docs](https://developers.cloudflare.com/bots/reference/bot-verification/web-bot-auth/) (updated 8 Oct 2026)
- A companion draft defines a **Signature Agent Card**: a JSON metadata document with identity, purpose, rate expectations, and keys, drawn from OAuth Dynamic Client Registration metadata plus a `web_bot_auth` object. — [draft-meunier-webbotauth-registry-04](https://datatracker.ietf.org/doc/draft-meunier-webbotauth-registry/) (27 Oct 2026)
- Early adopters/signers reported by secondary sources: OpenAI's ChatGPT agent, Cloudflare Browser Run, and some Google-Agent traffic; Visa's Trusted Agent Protocol and Mastercard's Agent Pay reportedly build on it. These specific adopter claims were not confirmed on a primary vendor page in this pass. — [ax.guide](https://ax.guide/standards/web-bot-auth) (Oct 2026)

**OAuth for agents, delegation, verifiable credentials, DIDs**

- MCP's authorization spec is the most concrete "OAuth for agents" deployment: OAuth 2.1 draft-13, RFC 8707 resource indicators, RFC 9728 protected-resource metadata, RFC 9207 issuer validation, PKCE, CIMD, and step-up scopes. — [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- OAuth 2.1 itself is still an **IETF draft** (`draft-ietf-oauth-v2-1-13`); it is not an RFC. — [MCP authorization references](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- **Private Access Control Tokens (PACT)** were announced 22 June 2026 by Cloudflare with Google Chrome, Microsoft Edge, Mozilla Firefox, and Shopify. PACT is a privacy-preserving anti-bot protocol using blinded tokens, intended to cover both human tokens and **agent tokens**. It is a proposal, not a released standard, and no specification timeline was published. — [Cloudflare press release](https://www.cloudflare.com/press/press-releases/2026/cloudflare-collaborates-with-leading-browsers-to-develop-a-privacy-first-protocol-for-the-global-internet/) (22 Jun 2026); [Prosopo analysis](https://prosopo.io/blog/private-access-control-tokens-pact/) (23 Jul 2026)
- **Privacy Pass** is an IETF standard (RFC 9576/9578) with production deployment: Cloudflare operates public issuers and uses tokens in Turnstile; Safari's Private Access Tokens have used the mechanism since iOS 16; Chrome's Private State Tokens (formerly Trust Tokens) continue. — [Cloudflare Privacy Pass docs](https://developers.cloudflare.com/privacy-pass/) (updated 2 Oct 2026); [Prosopo](https://prosopo.io/blog/private-access-control-tokens-pact/) (23 Jul 2026)
- **Decentralized identifiers / verifiable credentials** for agents remain research/early production, not browser-native. W3C DID 1.0 and VC 2.0 exist; AgentDID is an academic framework; the IETF `draft-mnki-agent-trust-profile-00` profiles JWS, OAuth/OIDC, SPIFFE/WIMSE, DPoP, AuthZEN, and OpenID Federation to express agent identity, principal binding, delegated authority, and revocation, explicitly without new cryptography. — [AgentDID paper](https://arxiv.org/html/2604.25189) (28 Apr 2026); [Agent Trust Profile I-D](https://www.ietf.org/archive/id/draft-mnki-agent-trust-profile-00.html) (2026)
- The **Agent Name Service (ANS)** was welcomed by the Linux Foundation on **10 November 2026**: an open standard for agent naming, registration, DNS publication, public-log auditing, integrity monitoring, and agent-to-agent authentication. It is a formalized specification under a TSC, with early adoption via AGNTCY Agent Directory Service and ANS Finder. — [Linux Foundation press release](https://www.prnewswire.com/news-releases/linux-foundation-welcomes-agent-name-service-to-bring-verifiable-identity-and-discovery-to-ai-agents-302935151.html) (10 Nov 2026)
- The broader agent-identity landscape is fragmented across enterprise identity platforms, agent directories, bot attestation, on-chain registries, payment-network programs, and trust registries; no approach satisfies verifiable identifier, accountable operator, verifiable authorization, and absence of a central observer simultaneously. — [Verana Labs landscape paper](https://verana-labs.github.io/verana-research/papers/agent-identity-landscape-2026/landscape-paper.html) (Sep 2026)

### Inferences

- Treat WebMCP as an **optional fast path**, not a dependency. Feature-detect `document.modelContext ?? navigator.modelContext`, treat registration failure as non-fatal, and keep DOM/a11y automation as the fallback.
- WebMCP's security model — origin trust boundary, duplicate-name guard, Permissions Policy, origin isolation — is a preview of how agent-facing APIs will be governed. Similar constraints are likely in any future "agent permission" API.
- Chrome's built-in AI is useful for **reducing tokens** (on-device summarization/translation of page content) but is not an actuation or tool protocol. It also has hard hardware/desktop constraints, so it cannot be assumed.
- Web Bot Auth is the most actionable agent-identity primitive in 2026: it is deployable today, uses RFC 9421, and is verified by a major CDN. PACT could solve the CAPTCHA/agent-attestation problem if it ships, but it is only a proposal.
- llms.txt is cheap and harmless but unproven; agents.md is repo-scoped and already adopted by coding agents. Neither substitutes for structured data, clean HTML, or an MCP endpoint.
- DID/VC agent identity is not ready for browser defaults. Use OAuth (MCP), Web Bot Auth, and signed A2A Agent Cards now; watch ANS and the Agent Trust Profile.
- **Speculative:** WebMCP and PACT may converge into a "site exposes tools; browser attests agent" stack, but no proposal links them yet.

### Gaps

- A WebMCP stable-ship date, and Firefox/Safari positions beyond "under review."
- Whether Chrome will keep the `navigator.modelContext` alias through the trial or remove it entirely.
- Any standardized agent permission/consent API beyond WebMCP's `tools` Permissions Policy.
- PACT's actual specification, governance, and timeline; Apple's participation is absent from the announcement.
- Final OAuth 2.1 RFC status and a standardized OAuth delegation profile for agents.
- Browser-native DID/VC support; none found.
- Independent NLWeb deployment counts; none exist because endpoints are not discoverable at a fixed path.

---

## 4. Accessibility and semantics as the agent interface

### Takeaway

The accessibility tree remains the best compact semantic representation for agents, but the web platform does **not** expose computed role/name to ordinary page JavaScript; automation must use CDP Accessibility, WebDriver computed role/label, or a framework-injected snapshot. ARIA 1.3 is still a Working Draft (4 June 2026) with a CR snapshot planned for late 2026, and BiDi has no accessibility module, so a11y-based agents are effectively CDP/Playwright-dependent.

### Cited Findings

**ARIA 1.3 status**

- WAI-ARIA 1.3 was published as a **Working Draft on 4 June 2026**; the First Public Working Draft was 23 January 2024. The W3C publication history lists only those two dates (plus editor's drafts). — [W3C ARIA 1.3 publication history](https://www.w3.org/standards/history/wai-aria-1.3/)
- WAI's November/December 2026 update says a **WAI-ARIA 1.3 Candidate Recommendation Snapshot** is planned for publication in November or December 2026. As of 13 November 2026 it had not been published. — [W3C WAI update](https://www.w3.org/WAI/update/) (updated 4 Nov 2026)
- ARIA 1.3 adds `sectionheader` and `sectionfooter` roles, the `ariaNotify` API, and a prohibition on `aria-hidden="true"` on document root elements, among many changes. — [WAI-ARIA 1.3 WD](https://www.w3.org/TR/wai-aria-1.3/) (4 Jun 2026)
- `aria-actions` was **not** included in the June 2026 draft because there was still no consensus on what browsers should do when aria-actions are synthetically triggered. — [w3c/aria issue #2795](https://github.com/w3c/aria/issues/2795) (22 May 2026)
- ARIA 1.3 editor's draft was updated 7 November 2026. — [WAI-ARIA editor's draft](https://w3c.github.io/aria/) (7 Nov 2026)

**How browsers expose semantics to automation**

| Mechanism | What it provides | Availability / caveat |
|---|---|---|
| **CDP `Accessibility` domain** | Full AX tree, `getFullAXTree`, `queryAXTree`, roles, names, states, ignored nodes | Chromium only; the richest source |
| **WebDriver `getComputedRole` / `getComputedLabel`** | Per-element computed role/label | Cross-browser driver support; WebdriverIO documents `getComputedRole()`; Firefox support has historically lagged |
| **Puppeteer `aria/...` selectors** | Query by accessible name + role via CDP AX tree | Chrome; shipped since Puppeteer v5.4 |
| **Playwright `ariaSnapshot()` / MCP snapshots** | YAML-like tree of roles, names, refs; used by Playwright MCP | Cross-browser via injected script; pierces open shadow DOM; iframes are separate |
| **Chrome DevTools MCP `take_snapshot`** | Text snapshot based on the a11y tree with `uid` identifiers | Chrome/CDP; prefers snapshot over screenshot |
| **Page JS `Element.computedRole` / `computedName`** | Browser-computed role/name | AOM experimental; Chromium commit describes "not-shipped AOM JS APIs"; do not rely |
| **`getComputedAccessibleNode()`** | Accessible node object | Never shipped; AOM "phase 4" was speculative |
| **`Element.checkVisibility()`** | CSS visibility (box, `display:none`/`contents`, `content-visibility`, optional opacity/visibility) | Baseline widely available; does not check viewport or occlusion |

- CDP's Accessibility domain is the practical alternative to the restricted `chrome.automation` API and provides the full accessibility tree for extension-based automation. — [The Browser Layer](https://thebrowserlayer.com/posts/chromium-extension-apis-available-in-automation-contexts) (12 Aug 2026)
- Puppeteer's aria selectors are based on the accessibility tree and query computed accessible name/role; the implementation uses CDP AX tree traversal for performance. — [Chrome blog: Puppetaria](https://developer.chrome.com/blog/puppetaria)
- WebDriver's `getComputedRole` returns the computed WAI-ARIA role (e.g. `"combobox"`), and is exposed by WebdriverIO. — [WebdriverIO docs](https://webdriver.io/docs/api/element/getComputedRole)
- The Chromium source describes `Element::computedRole()`/`computedName()` as callable from DevTools and "the (not-shipped) AOM JS APIs"; the web-exposed AOM query API is not a dependable platform feature. — [Chromium commit ad275d5](https://github.com/chromium/chromium/commit/ad275d5c7da66606ec3ec79c1d02a5861e2ff43b) (30 Oct 2023)
- WPT's Interop 2024 accessibility work focused on making browsers compute accessible names and roles consistently, and notes that the computed role is used "primarily in developer tools and, for example, in the WebDriver function `getComputedRole`." — [web.dev: Interop 2024 accessibility](https://web.dev/blog/interop-2024-a11y)
- `checkVisibility()` returns `false` if the element has no box (`display:none`/`contents`), is not rendered due to `content-visibility:hidden`, or (with options) is fully transparent or `visibility:hidden`; a `true` result does **not** guarantee the element is in the viewport or unoccluded. — [MDN: Element.checkVisibility](https://developer.mozilla.org/en-US/docs/Web/API/Element/checkVisibility) (last modified 18 Jun 2026)
- `aria-hidden="true"` removes an element and its subtree from the accessibility tree; ARIA 1.3 additionally prohibits it on document root elements. `inert` removes content from focus and the accessibility tree. — [WAI-ARIA 1.3 WD](https://www.w3.org/TR/wai-aria-1.3/) (4 Jun 2026)
- Closed shadow trees are not accessible to automation: WebKit bug 320461 records "Cannot access elements inside a closed shadow tree ('no such shadow root')." Open shadow DOM is accessible and Playwright locators pierce it by default. — [WebKit bug 320461](https://bugs.webkit.org/show_bug.cgi?id=320461) (Aug 2026)
- Cross-origin iframes are separate targets/frames. CDP exposes `DOM.getFrameOwner` and `DOM.describeNode` to map between node handles and frame handles; BiDi has no equivalent, which Playwright lists as a blocker for `Locator.contentFrame()` / `FrameLocator.owner()` with shadow DOM. — [Playwright issue #32577](https://github.com/microsoft/playwright/issues/32577) (updated 2 Nov 2026)
- Focus APIs relevant to agents: `document.activeElement`, `focus()`/`blur()`, `focusin`/`focusout`, `:focus-visible`, and `aria-activedescendant` for composite widgets. Automation should verify focus after actions rather than assume it. (Platform behavior; no single 2026 source needed.)

**Agent snapshot practice**

- Playwright MCP uses Playwright's accessibility tree, not pixel input, and describes itself as "fast and lightweight," "LLM-friendly," and "deterministic." — [Playwright MCP README](https://github.com/microsoft/playwright-mcp)
- Chrome DevTools MCP's `take_snapshot` takes a text snapshot based on the a11y tree with unique `uid` identifiers, and instructs the agent to always use the latest snapshot and prefer it over screenshots. — [Chrome DevTools MCP tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md)
- Both servers return snapshots after actions optionally (`includeSnapshot` on Chrome DevTools MCP), which keeps the agent's view fresh and reduces stale-ref errors. — [Chrome DevTools MCP tool reference](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/main/docs/tool-reference.md)

### Inferences

- A robust agent browser should build a **normalized semantic snapshot**: role, accessible name, state/value, visibility, interactability, stable ref, and frame/shadow path. No single web API provides this; CDP Accessibility plus DOM geometry is the strongest combination on Chromium.
- `checkVisibility()` is necessary but insufficient. Combine it with bounding boxes, `elementFromPoint` hit-testing, `disabled`/`readonly`/`aria-disabled`, and focus state to decide whether an element is actionable.
- Closed shadow DOM and cross-origin iframes are hard boundaries. Surface them explicitly to the agent ("content not accessible") rather than silently omitting content.
- ARIA 1.3's `ariaNotify` could become an event source for agents observing live-region updates, but its 2026 browser support is unclear; do not depend on it yet.
- BiDi-only agents will have weaker semantics than CDP-backed agents. If cross-browser semantic parity matters, inject a snapshot script (Playwright's approach) rather than relying on protocol-native a11y.
- **Speculative:** a future "agent accessibility" profile may standardize role/name/actionability exposure for automation, analogous to ARIA for assistive technology. No such W3C deliverable was found.

### Gaps

- Exact 2026 browser support for `ariaNotify` (Chrome, Firefox, Safari).
- Cross-browser AX tree differences: which nodes are ignored, how names are computed, how shadow DOM and CSS-generated content are represented.
- Whether `Element.computedRole`/`computedName` will ever ship to page JavaScript, or remain DevTools/WebDriver-only.
- A standard for "agent-visible" semantics or actionability; none found.
- How closed shadow DOM should be exposed to trusted agents, if at all.
- Whether BiDi will add an accessibility module. No accepted issue found.

---

## 5. UI interoperability protocols: MCP Apps/MCP-UI, AG-UI, A2A, ACP, and integration patterns

### Takeaway

The protocol stack has stratified: **MCP** for tools/data, **MCP Apps** for in-chat UI, **AG-UI** for agent-to-app event streams, **A2A** for agent-to-agent delegation, and **ACP** for agent-to-editor integration. A browser tool should be an MCP server first, optionally an A2A agent, and should expose AG-UI/MCP Apps surfaces for live oversight.

### Cited Findings

**MCP Apps and MCP-UI**

- MCP Apps became the **first official MCP extension**, with a stable specification dated **2026-01-26**. Tools declare `_meta.ui.resourceUri` pointing to a `ui://` resource containing bundled HTML/JS; the host fetches it, renders it in a **sandboxed iframe**, and communicates via JSON-RPC over `postMessage`. — [MCP blog: MCP Apps](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/) (26 Jan 2026)
- Clients that shipped support at launch: **ChatGPT, Claude, Goose, and Visual Studio Code**; more were expected. — [MCP blog: MCP Apps](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/) (26 Jan 2026)
- Security layers: iframe sandboxing with restricted permissions, pre-declared templates that hosts can review, auditable JSON-RPC messages, and host-required user consent for UI-initiated tool calls. — [MCP blog: MCP Apps](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/)
- MCP Apps is a **progressive enhancement**: hosts advertise UI support; if absent, tools return text. — [MCP Apps overview](https://apps.extensions.modelcontextprotocol.io/api/documents/overview.html)
- The `@modelcontextprotocol/ext-apps` SDK reached **1.7.1** (27 Apr 2026); MCP-UI's client SDK reached **7.1.1** (9 May 2026). MCP-UI is the precursor; its SDK is still recommended for hosts adopting MCP Apps. — [npm ext-apps](https://registry.npmjs.org/@modelcontextprotocol/ext-apps); [MCP-UI releases](https://github.com/MCP-UI-Org/mcp-ui/releases)

**AG-UI**

- AG-UI **1.0** shipped **30 September 2026**: a behavioral specification plus a JSON Schema, with TypeScript, Python, and .NET SDKs generated from the schema. It defines one request in and one ordered stream of typed events out (text, tool calls, reasoning, shared state, progress). — [CopilotKit: AG-UI 1.0](https://copilotkit.pro/blog/ag-ui-1.0) (30 Sep 2026); [AG-UI 1.0 spec](https://docs.ag-ui.com/spec/1.0)
- The spec has ~16 standard event types, supports HTTP+SSE, HTTP+Protobuf, and custom transports, and explicitly covers subagents, human-in-the-loop interrupts, run outcomes, token usage, metadata merge semantics, and multimodal input. — [AG-UI 1.0 spec](https://docs.ag-ui.com/spec/1.0)
- Adoption claimed at 1.0: Google, Microsoft, Amazon, Oracle; frameworks LangChain, Mastra, Google ADK, Claude Managed Agents, OpenAI Agents SDK, Strands Agents, Microsoft Agent Framework, Pydantic AI. Amazon Bedrock AgentCore Runtime added AG-UI support in March 2026. — [CopilotKit](https://copilotkit.pro/blog/ag-ui-1.0); [AWS announcement](https://aws.amazon.com/about-aws/whats-new/2026/03/amazon-bedrock-agentcore-runtime-ag-ui-protocol/) (13 Mar 2026)
- AG-UI explicitly does **not** define universal identity, authentication, authorization, or credentials; applications must authorize tools, isolate tenant state, and render untrusted output safely. — [AI Stack Current summary](https://aistackcurrent.com/protocols/ag-ui/) (28 Aug 2026)
- The GitHub repo had ~17.1k stars by late 2026. — [ag-ui-protocol/ag-ui](https://github.com/ag-ui-protocol/ag-ui)

**A2A (Agent2Agent)**

- A2A **v1.0** shipped **12 March 2026**; v1.0.1 followed **26 May 2026**; a **v1.1.0 release candidate** was tagged **29 October 2026**. Stable version as of November 2026 is 1.0.1, with 1.1 at RC. — [PPC Land](https://ppc.land/agent2agent-protocol-a2a/) (12 Nov 2026)
- v1.0 added multi-protocol bindings and version negotiation, enterprise multi-tenancy, signed **Agent Cards** using JWS (RFC 7515), and a migration path from 0.3. — [AAIF announcement](https://aaif.io/blog/a2a-joins-aaif) (17 Aug 2026); [Linux Foundation press release](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year) (9 Apr 2026)
- A2A is backed by **150+ organizations**, including AWS, Cisco, Google, IBM, Microsoft, Salesforce, SAP, and ServiceNow; cloud support includes Google Cloud, Azure AI Foundry, and AWS Bedrock AgentCore Runtime. — [Linux Foundation](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year) (9 Apr 2026)
- A2A joined the **Agentic AI Foundation (AAIF)** in August 2026, alongside MCP, goose, and AGENTS.md. — [AAIF](https://aaif.io/blog/a2a-joins-aaif) (17 Aug 2026); [A2A blog](https://a2a-protocol.org/latest/blog/2026/08/27/a-new-chapter-for-a2a-joining-the-agentic-ai-foundation/) (27 Aug 2026)
- A2A is complementary to MCP: A2A defines agent-to-agent communication across organizational boundaries; MCP defines agent-to-tool/data connections. — [Linux Foundation](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year) (9 Apr 2026)
- Roadmap as of 15 September 2026: v1.1 robustness, bidirectional streaming, A2A CLI/coding-harness integration, elicitation and multi-turn workflows. — [A2A roadmap](https://a2a-protocol.org/latest/roadmap/) (15 Sep 2026)
- Criticisms: an October 2026 audit found neither MCP nor A2A carries a privacy field, so a user's opt-out cannot travel with a delegated task; supporter counts are self-reported; version churn has been heavy (0.3 → 1.0 within a year). — [PPC Land](https://ppc.land/agent2agent-protocol-a2a/) (12 Nov 2026)

**ACP (Agent Client Protocol)**

- ACP is Zed's "LSP for agents": an editor launches an agent as a subprocess, they speak JSON-RPC 2.0, and the agent gets sessions, streaming progress, permission-gated tool execution, and client-provided file/terminal access. — [Ry Walker research](https://rywalker.com/research/zed-agent-client-protocol) (11 Jun 2026)
- Latest release found: **v0.13.6** (5 June 2026). ACP was the headline feature of **Zed 1.0** (29 April 2026); JetBrains added ACP support in December 2025 and co-launched the **ACP Registry** with Zed on **28 January 2026**. The registry listed Claude Code, Codex CLI, GitHub Copilot CLI, OpenCode, and Gemini CLI at launch. — [Zed blog: ACP Registry](https://zed.dev/blog/acp-registry) (28 Jan 2026); [Ry Walker](https://rywalker.com/research/zed-agent-client-protocol) (11 Jun 2026)
- **ACP v2 is a Draft** as of **20 July 2026**; the team recommends supporting v1 and v2 side by side and gating v2 behind version negotiation and feature flags. — [ACP v2 draft announcement](https://agentclientprotocol.com/announcements/acp-v2-draft) (20 Jul 2026)
- ACP is **agent-to-client**, not agent-to-agent. The older IBM "Agent Communication Protocol" merged into A2A in August 2025 and is archived; the acronym is now ambiguous. — [Ry Walker](https://rywalker.com/research/zed-agent-client-protocol) (11 Jun 2026)
- Weaknesses: pre-1.0 spec churn, vendor-steered governance (Zed, with JetBrains), no first-party Microsoft/VS Code support, remote/cloud agents unfinished. — [Ry Walker](https://rywalker.com/research/zed-agent-client-protocol) (11 Jun 2026)

**How the layers compose**

| Layer | Protocol | Direction | Primary job |
|---|---|---|---|
| Tools/data | MCP | agent ↔ server | Call tools, read resources, get prompts |
| In-chat UI | MCP Apps | server → host UI | Render interactive views/approvals inside the chat |
| Agent ↔ app | AG-UI | agent → frontend | Stream events, state, tool calls, interrupts |
| Agent ↔ agent | A2A | agent ↔ agent | Discover via Agent Card, delegate tasks, multi-turn |
| Agent ↔ editor | ACP | editor ↔ agent | Run coding agents inside an IDE, permission-gated |

**Browser-tool integration patterns**

- **MCP server, step-level** (Playwright MCP, Chrome DevTools MCP): expose navigate/snapshot/act/read/screenshot; best for audits and precise control.
- **MCP server, task-level** (Browser Use hosted, Browserbase `act`): accept a natural-language task and return status/output; best for long autonomous runs and lower context.
- **A2A agent**: publish an Agent Card for cross-org delegation; A2A 1.0's signed Agent Cards provide cryptographic identity.
- **AG-UI emitter**: stream browser events (navigation, tool call, screenshot, approval request) into a product frontend.
- **MCP Apps view**: render a live browser view or consent dialog inside the host chat, with sandboxed iframe isolation.
- **ACP agent**: if the browser tool is used from a coding editor, implement ACP rather than a bespoke plugin.

### Inferences

- Build the browser tool as an **MCP server first**. MCP has the broadest client support and the clearest tool/resource semantics. Do not invent a new tool protocol.
- Use **MCP Apps** for approval/consent and live browser views. It is the only official, host-rendered UI extension with multiple shipping clients.
- Use **A2A** only when the browser agent must be discovered/delegated to across organizational boundaries. It is heavier and has weaker privacy semantics than MCP.
- Use **AG-UI** when embedding the browser agent in a product frontend; its event model (state deltas, tool calls, interrupts) maps well to a live browser session.
- Use **ACP** only for coding-editor integration; it is not a general browser-control protocol.
- **Speculative:** MCP Apps + AG-UI may overlap for in-product agent UIs; the split will likely be "MCP Apps inside MCP hosts, AG-UI inside your own app."

### Gaps

- A2A 1.1 final release date and whether privacy semantics are added.
- ACP v2 stabilization and whether governance moves to a neutral foundation.
- MCP Apps host coverage metrics beyond the launch clients.
- A standard for browser-session handoff between agents (tabs, cookies, auth, in-flight tasks).
- How AG-UI interrupts should map to browser permission prompts and WebMCP tool consent.
- No standard for "agent UI" accessibility (keyboard, screen reader, approval semantics) was found.

---

## 6. Web platform changes that break or help automation: cookies, storage, bot attestation, prefetch, COOP/COEP, fenced frames, MV3

### Takeaway

Chrome has **reversed the cookie deprecation** and is removing the ad-targeting Privacy Sandbox APIs, while keeping CHIPS, Storage Access, FedCM, and Private State Tokens; automation assumptions built on "third-party cookies are going away" are wrong. Bot/agent verification is moving toward **signed HTTP (Web Bot Auth)** and **privacy tokens (PACT/Privacy Pass)**, and MV3 extension control is viable for the user's real browser but constrained by service-worker lifetime and page-level CDP.

### Cited Findings

**Third-party cookies and Privacy Sandbox**

- Chrome **kept third-party cookies** and will not roll out a standalone prompt. The 22 April 2025 announcement said Chrome would "maintain our current approach to offering users third-party cookie choice" and would not introduce a new standalone prompt. Incognito already blocks third-party cookies by default. — [Privacy Sandbox blog](https://privacysandbox.google.com/blog/update-on-plans-for-privacy-sandbox-technologies) (17 Oct 2025), summarizing the April 2025 decision; [Consenteo timeline](https://www.consenteo.com/knowledge-hub/cookies/third_party_cookies_2026_after_google_reversal) (3 Apr 2026)
- Privacy Sandbox feature status (last updated **14 August 2026**):
  - **Continue to support:** Bounce tracking mitigations, CHIPS, FedCM frame-ancestors directive, Private State Tokens, Storage and Network State Partitioning, Storage Access (including Storage Access Header), User-Agent Client Hints, User-Agent reduction.
  - **Deprecate and remove:** Aggregation Service, Attribution Reporting, Fenced Frames, Private Aggregation, Protected Audience, Related Web Sites (including `requestStorageAccessFor()`), Shared Storage (including Select URL), Topics.
  - **Discontinue:** IP Protection, Partitioned Popins, Related Website Partition.
  - **Do not launch:** Fenced Storage Read, Private Proofs, Probabilistic Reveal Tokens, Script Blocking.
  — [Privacy Sandbox feature status](https://privacysandbox.google.com/overview/status) (14 Aug 2026)
- Chrome 152 (25 Aug 2026) removed Private Aggregation; Chrome 153 (8 Sep 2026) stubbed Protected Audience, RWS, Shared Storage, `requestStorageAccessFor`, and Attribution Reporting; Chrome 154 (22 Sep 2026) removed `requestStorageAccessFor`. Fenced Frames became stubs in Chrome 156, with removal experiments planned from Chrome 157. — [Measure The Web](https://www.measuretheweb.org/privacy/privacy_sandbox) (updated 2026); [Hidekazu Konishi timeline](https://hidekazu-konishi.com/entry/privacy_sandbox_history_and_timeline.html) (2 Oct 2026)
- CHIPS (`Partitioned` cookie attribute) shipped in Chrome 114 (30 May 2023) and continues. Storage Access API and Private State Tokens continue. — [Measure The Web](https://www.measuretheweb.org/privacy/privacy_sandbox) (2026)
- Practical consequence: Topics calls throw from Chrome 152, Protected Audience auctions do not run, Attribution Reporting sends no request headers, `window.sharedStorage` is gone from Chrome 153, and `requestStorageAccessFor` is gone from Chrome 154. `document.browsingTopics`, `navigator.runAdAuction`, and `attributionSrc` may remain as stubs, so `typeof` detection is misleading. — [Measure The Web](https://www.measuretheweb.org/privacy/privacy_sandbox) (2026)

**Bot detection, attestation, and agent identity**

- **Web Bot Auth** is the leading signed-HTTP approach: IETF WG draft `draft-ietf-webbotauth-httpsig-protocol-01` (29 Oct 2026), RFC 9421 HTTP Message Signatures, `Signature-Agent`, JWKS directory, verified by Cloudflare. — [IETF](https://datatracker.ietf.org/doc/draft-ietf-webbotauth-httpsig-protocol/); [Cloudflare](https://developers.cloudflare.com/bots/reference/bot-verification/web-bot-auth/) (8 Oct 2026)
- **PACT (Private Access Control Tokens)** was announced 22 June 2026 by Cloudflare with Chrome, Edge, Firefox, and Shopify; it uses blinded tokens and explicitly covers **agent tokens** as well as human tokens. It is a proposal, not a standard. — [Cloudflare press release](https://www.cloudflare.com/press/press-releases/2026/cloudflare-collaborates-with-leading-browsers-to-develop-a-privacy-first-protocol-for-the-global-internet/) (22 Jun 2026); [Prosopo](https://prosopo.io/blog/private-access-control-tokens-pact/) (23 Jul 2026)
- **Privacy Pass** is an IETF standard (RFC 9576/9578) with production deployment. Cloudflare operates public issuers and uses tokens in Turnstile; Safari's Private Access Tokens use the mechanism on iOS 16+; Chrome's Private State Tokens continue. — [Cloudflare Privacy Pass](https://developers.cloudflare.com/privacy-pass/) (2 Oct 2026)
- Cloudflare's Verified Bots program verifies Web Bot Auth signatures at the edge; unsupported RFC 9421 components cause verification failure. — [Cloudflare](https://developers.cloudflare.com/bots/reference/bot-verification/web-bot-auth/) (8 Oct 2026)
- **Agent browsers face an attestation asymmetry:** WebDriver/CDP/headless fingerprints are widely used for bot detection, while the only positive "I am an agent" signals are Web Bot Auth signatures and privacy tokens. No browser-native "this is an authorized agent" API was found. (Inference from the absence of such an API in W3C/Chrome status.)

**`Sec-Purpose`, prefetch/prerender, COOP/COEP, fenced frames**

- Prefetch and prerender requests carry a `Sec-Purpose` header (`prefetch`, `prefetch;prerender`). Speculation Rules can fire network requests before the user navigates, so agent network capture must attribute them separately rather than treating them as page-initiated fetches. — [MDN: Sec-Purpose](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Sec-Purpose)
- `Cross-Origin-Opener-Policy: same-origin` severs the `window.opener` relationship; `Cross-Origin-Embedder-Policy: require-corp` blocks cross-origin subresources that lack CORP/CORS. Both are required for cross-origin isolation (e.g. `SharedArrayBuffer`). Automation that relies on popups or cross-origin assets can see failures that are policy-driven, not bugs. — [MDN: COOP](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Cross-Origin-Opener-Policy); [MDN: COEP](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Cross-Origin-Embedder-Policy)
- **Fenced Frames** are being removed: `HTMLFencedFrameElement` and `window.fence` become stubs in Chrome 156, with removal experiments from Chrome 157. — [Measure The Web](https://www.measuretheweb.org/privacy/privacy_sandbox) (2026); [Privacy Sandbox status](https://privacysandbox.google.com/overview/status) (14 Aug 2026)

**Chrome extension MV3 for browser control**

- MV3 is shipped and mandatory in Chrome; MV2 is disabled. Extension service workers are event-driven, have no DOM, are unloaded when dormant, and cannot use `XMLHttpRequest`/`localStorage`; use `fetch`, `chrome.storage`, offscreen documents, and `chrome.alarms`. — [Chrome: extension service workers](https://developer.chrome.com/docs/extensions/develop/concepts/service-workers); [Chrome: MV3 known issues](https://developer.chrome.com/docs/extensions/develop/migrate/known-issues)
- `chrome.debugger` is "an alternate transport for Chrome's remote debugging protocol": attach to a tab/iframe/worker, send CDP commands, receive events. It requires the `"debugger"` permission. — [Chrome: chrome.debugger](https://developer.chrome.com/docs/extensions/reference/api/debugger)
- Constraints: `attach` fails if DevTools is already open on the tab; a yellow "started debugging this browser" banner cannot be suppressed; the `debugger` permission triggers prominent Web Store review warnings; and `chrome.debugger` exposes only **page-level** CDP — no `Browser` domain, no `Target` domain, no session handoff. — [The Browser Layer](https://thebrowserlayer.com/posts/chromium-extension-apis-available-in-automation-contexts) (12 Aug 2026)
- MV3 service workers die after roughly 30 seconds of inactivity; `chrome.debugger` was added to the list of APIs that extend service-worker lifetime (Chrome 118). — [Chrome: MV3 known issues](https://developer.chrome.com/docs/extensions/develop/migrate/known-issues)
- An extension with `debugger` permission operates inside the user's **real session** (cookies, logins, extensions), unlike a Playwright/Puppeteer-launched browser with a fresh profile. That is the main reason to choose extension mode. — [The Browser Layer](https://thebrowserlayer.com/posts/chromium-extension-apis-available-in-automation-contexts) (12 Aug 2026)
- Playwright MCP supports `--extension` to connect to a running Edge/Chrome with the Playwright Extension installed; Chrome DevTools MCP can connect to a running Chrome instance instead of launching a new one. — [Playwright MCP README](https://github.com/microsoft/playwright-mcp); [Chrome DevTools MCP README](https://github.com/ChromeDevTools/chrome-devtools-mcp)

**Consolidated maturity snapshot (13 November 2026)**

| Item | Status | Implementations | Key caveat | Source |
|---|---|---|---|---|
| WebDriver BiDi | W3C **Working Draft** (12 Nov 2026) | Chrome 126+, Firefox 117+; Safari no | No a11y/DOM/perf modules; Safari STP only | [W3C](https://www.w3.org/TR/webdriver-bidi/) |
| CDP | **Shipped** (Chromium) | Chrome/Edge | Proprietary, Chrome-only, no cross-version guarantee | [CDP](https://chromedevtools.github.io/devtools-protocol/) |
| Puppeteer BiDi | **Shipped** (v23+) | Chrome + Firefox; Chrome defaults CDP | Missing a11y, tracing, response bodies, popups | [Puppeteer](https://pptr.dev/webdriver-bidi) |
| Playwright BiDi | **Experimental** | Firefox via `moz-firefox` channels | WebKit not feasible; popup/worker/HAR gaps | [Playwright #37277](https://github.com/microsoft/playwright/issues/37277) |
| MCP core | **Stable spec** 2026-07-28 | Broad SDK/client ecosystem | Stateless; no `initialize`; HTTP+SSE deprecated | [MCP changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog) |
| MCP tasks | **Official extension** | 2026-07-28 spec | Async polling; not core | [MCP changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog) |
| MCP Apps | **Stable extension** (2026-01-26) | ChatGPT, Claude, Goose, VS Code | Sandboxed iframe; host support varies | [MCP blog](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/) |
| AG-UI | **Stable 1.0** (30 Sep 2026) | Google, Microsoft, Amazon, Oracle; many frameworks | No auth/identity/privacy | [AG-UI](https://docs.ag-ui.com/spec/1.0) |
| A2A | **Stable 1.0.1**; 1.1 RC | 150+ orgs; AWS/Azure/GCP | No privacy field; version churn | [PPC Land](https://ppc.land/agent2agent-protocol-a2a/) |
| ACP | **v0.13.6**; v2 **Draft** | Zed, JetBrains; 60+ agents | Pre-1.0; vendor-steered; no VS Code | [ACP v2](https://agentclientprotocol.com/announcements/acp-v2-draft) |
| WebMCP | **CG Draft** (12 Nov 2026) + **Origin trial** | Chrome 149–162; Edge 150–2027 | Pre-standard; API churn; no Firefox/Safari | [WebMCP](https://webmachinelearning.github.io/webmcp/) |
| Chrome built-in AI | **Stable subset** (Chrome 138/148) | Chrome desktop | Gemini Nano; 22 GB disk; no mobile | [Chrome status](https://developer.chrome.com/docs/ai/built-in-apis) |
| Web Bot Auth | **IETF WG Draft** -01 (29 Oct 2026) | Cloudflare verifier; client/server libs | Not RFC; partial RFC 9421 support | [IETF](https://datatracker.ietf.org/doc/draft-ietf-webbotauth-httpsig-protocol/) |
| PACT | **Proposal** (22 Jun 2026) | Chrome/Edge/Firefox/Shopify announced | No spec or timeline | [Cloudflare](https://www.cloudflare.com/press/press-releases/2026/cloudflare-collaborates-with-leading-browsers-to-develop-a-privacy-first-protocol-for-the-global-internet/) |
| Privacy Pass | **RFC 9576/9578** | Cloudflare; Safari PAT; Chrome PST | Token issuance/attestation varies | [Cloudflare](https://developers.cloudflare.com/privacy-pass/) |
| ARIA 1.3 | **W3C WD** (4 Jun 2026) | Browsers implement parts | CR snapshot planned late 2026 | [W3C](https://www.w3.org/standards/history/wai-aria-1.3/) |
| checkVisibility | **Widely available** | All modern browsers | Doesn't check viewport/occlusion | [MDN](https://developer.mozilla.org/en-US/docs/Web/API/Element/checkVisibility) |
| CHIPS | **Shipped** (Chrome 114) | Chrome | Partitioned cookies; not universal | [Privacy Sandbox](https://privacysandbox.google.com/overview/status) |
| Storage Access API | **Shipped / continued** | Chrome, Safari, Firefox | Embedded-context flows | [Privacy Sandbox](https://privacysandbox.google.com/overview/status) |
| FedCM | **Shipped / continued** | Chrome | Identity flows; not agent identity | [Privacy Sandbox](https://privacysandbox.google.com/overview/status) |
| Private State Tokens | **Shipped / continued** | Chrome | Bot signal; not multi-vendor | [Privacy Sandbox](https://privacysandbox.google.com/overview/status) |
| Fenced Frames | **Deprecated / removing** | Chrome | Stub M156; experiments M157 | [Measure The Web](https://www.measuretheweb.org/privacy/privacy_sandbox) |
| MV3 | **Shipped / mandatory** | Chrome | Service-worker lifetime; page-level CDP only | [Chrome](https://developer.chrome.com/docs/extensions/reference/api/debugger) |
| llms.txt | **Proposal v2** (Aug 2026) | ~10–12% of sites | 97% zero requests; Google ignores | [Ahrefs](https://ahrefs.com/blog/llmstxt-study/) |
| AGENTS.md | **Adopted convention** | 60k+ repos; coding agents | Repo-scoped, not a website standard | [Quattr](https://www.quattr.com/blog/llms-txt-vs-agents-md) |
| NLWeb | **Prototype / CG** | Microsoft, Cloudflare, early partners | Stalled; no public deployment count | [Lumar](https://agentic-readiness.lumar.io/docs/capabilities/nl-web) |
| DID/VC agent identity | **Research / early** | AgentDID, Agent Trust Profile, ANS | No browser-native support | [Agent Trust Profile](https://www.ietf.org/archive/id/draft-mnki-agent-trust-profile-00.html) |

### Inferences

- Agent browsers should plan for a **cookie-full web**, not a cookieless one. The practical privacy work is CHIPS, Storage Access, FedCM, and partitioned storage, not Topics/Protected Audience.
- **Web Bot Auth signing should be a first-class outbound feature**: sign requests, publish a key directory, and expose the agent's identity/purpose. It is the most deployable agent-identity primitive in 2026.
- PACT could reduce CAPTCHA friction for legitimate agents if it ships, but it is a coalition announcement, not a spec. Do not depend on it.
- MV3 extension mode is best for "drive the user's real browser with their logins"; CDP launch is better for clean-room audits, reproducibility, and full CDP depth. Support both.
- Prefetch/prerender traffic must be tagged in network capture; otherwise agents will attribute speculative requests to page logic.
- COOP/COEP failures look like broken pages. The browser tool should detect cross-origin isolation policies and explain them rather than retrying.
- Fenced Frames removal eliminates one automation blind spot, but cross-origin iframes and closed shadow DOM remain.
- **Speculative:** Web Bot Auth + PACT + A2A signed Agent Cards may become the de facto agent identity stack, with OAuth used for delegated resource access. No single standard combines them yet.

**Cross-cutting implications for an agent-facing browser (synthesis, not new research):**

1. **Protocol strategy:** Speak BiDi for portable control, CDP for Chromium depth, and WebDriver Classic for Safari fallback. Do not claim "cross-browser" without qualifying Safari.
2. **Semantics strategy:** Build a normalized a11y/DOM snapshot layer. Use CDP Accessibility + DOM geometry on Chromium, injected snapshotting elsewhere. Treat closed shadow DOM and cross-origin iframes as explicit boundaries.
3. **MCP strategy:** Expose a small core tool set (5–10) plus capability packs; support both step-level and task-level modes; use explicit session IDs; use MCP Apps for approvals/live views.
4. **Identity strategy:** Sign outbound traffic with Web Bot Auth; support OAuth 2.1 + RFC 8707/9728 for MCP; watch PACT; do not rely on DIDs/VCs yet.
5. **Platform strategy:** Assume third-party cookies persist; support CHIPS/Storage Access/FedCM; handle COOP/COEP and prefetch; support MV3 extension mode for real-user sessions.
6. **UI strategy:** MCP Apps for host-rendered UI, AG-UI for product frontends, A2A for cross-org delegation, ACP for editors. Do not build a new protocol.

### Gaps

- Whether Chrome will ever deprecate third-party cookies. Current policy says no; no timeline exists.
- PACT's actual specification, governance, and Apple's participation.
- `Sec-Purpose` behavior across Firefox and Safari; whether prefetch/prerender requests are consistently observable to automation.
- The future of `chrome.debugger` under MV3 and Firefox/Safari extension parity.
- A standard browser-native signal for "authorized agent" (beyond Web Bot Auth signatures and privacy tokens).
- Quantitative data on how often agent traffic is challenged or blocked by major bot-management vendors.
- Whether Fenced Frames removal completes in Chrome 156–157 and what replaces it, if anything.
