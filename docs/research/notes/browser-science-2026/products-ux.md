# 2026 Product & UX Landscape: Agentic Browsers and Browser-as-a-Tool Platforms

*Snapshot date: 13 November 2026. Every claim is dated inline. Status labels: **GA** = generally available, **Preview** = early access / limited rollout, **Retired** = discontinued. Vendor-authored claims are marked "(vendor claim)".*

*Method note: the WebSearch tool returned zero results for every query in this session, so searches were run through DuckDuckGo's HTML endpoint and primary pages were fetched directly. Where only a secondary source was reachable, that is stated. This affects confidence, not the direction of the findings.*

---

## Consumer agentic browsers: what shipped, what runs where, and what replaced Atlas

### Takeaway
The standalone "AI browser" thesis lost ground in 2026: OpenAI retired Atlas after ten months and folded browsing into the ChatGPT desktop app plus a browser extension, while Google, Microsoft, Perplexity, Opera and Brave converged on the same shape — an assistant side panel plus an agent that drives a real tab, with a plan-approval step and per-action confirmation gates. The architectural split that matters is now local-vs-remote execution of the agent, not which browser you install.

### Cited Findings

**OpenAI / ChatGPT Atlas — Retired 9 Aug 2026**
- ChatGPT Atlas launched 21 Oct 2025 as a macOS-only browser; OpenAI announced retirement on 9 Jul 2026 and the browser stopped working on 9 Aug 2026, i.e. 292 days after launch — [9to5Mac, 9 Jul 2026](https://9to5mac.com/2026/07/09/openai-is-discontinuing-chatgpt-atlas-its-standalone-desktop-browser/); [TNW, 10 Jul 2026](https://thenextweb.com/news/openai-chatgpt-atlas-browser-shutdown-superapp); [Presenc AI timeline](https://presenc.ai/research/chatgpt-atlas-shutdown-2026) (secondary).
- The replacement is threefold: a built-in browser inside the ChatGPT **desktop app**, a **ChatGPT browser extension for Chrome/Edge and other browsers**, and a **cloud browser**; Codex and ChatGPT Work also absorb browsing tasks — [9to5Mac, 9 Jul 2026](https://9to5mac.com/2026/07/09/openai-is-discontinuing-chatgpt-atlas-its-standalone-desktop-browser/); [beesensible, 2026](https://beesensible.eu/resources/blog/chatgpt-atlas-retired/) (secondary).
- OpenAI's own retirement article exists at [help.openai.com/en/articles/20001371-chatgpt-atlas-retirement](https://help.openai.com/en/articles/20001371-chatgpt-atlas-retirement) but was unreachable from this session (transport error), so its exact wording is unverified.
- Bookmarks/history/tabs did **not** migrate automatically; server-side "Browser Memories" were purged at shutdown, and users had a ~30-day window to export — [Terabox migration guide](https://insights.terabox.com/hub/what-happened-to-openai-atlas-and-how-to-migrate-your-data) (secondary, low authority); [WindowsForum, Jul 2026](https://windowsforum.com/news/chatgpt-atlas-shuts-down-august-9-2026-migration-guide.437530/) (secondary).

**Perplexity Comet — GA, cross-platform**
- Comet is Chromium-based; Windows/macOS 9 Jul 2025, Android 20 Nov 2025, iOS 18 Mar 2026 — [Wikipedia](https://en.wikipedia.org/wiki/Comet_(browser)) (tertiary but date-specific); product page lists Mac, Windows, iOS, Android — [perplexity.ai/comet, published 11 Mar 2026](https://www.perplexity.ai/comet).
- Free worldwide download since 2 Oct 2025; **Comet Plus** is a publisher-revenue subscription (80% to publishers) — [KeywordEverywhere timeline](https://keywordseverywhere.com/news/perplexity-updates/comet-browser/) (secondary); [Perplexity blog: Introducing Comet Plus](https://www.perplexity.ai/hub/blog/introducing-comet-plus) (vendor claim).
- Comet's positioning is a general "personal assistant" that emails, shops, builds and researches inside the browser, not a separate agent product — [perplexity.ai/comet, 11 Mar 2026](https://www.perplexity.ai/comet).
- Pricing claim that "full AI autonomy costs $200/month" (Max tier) comes from a third-party pricing breakdown, not Perplexity's page — [eesel.ai, 2026](https://www.eesel.ai/blog/perplexity-comet-pricing) (secondary; treat as unconfirmed).

**Google Chrome — Gemini side panel + auto browse (Preview → broader rollout)**
- Announced 28 Jan 2026: new Gemini side panel on macOS/Windows/Chromebook Plus (US), built on Gemini 3, Connected Apps (Gmail, Calendar, YouTube, Maps, Shopping, Flights), Nano Banana image editing, and **auto browse** in preview for Google AI Pro/Ultra subscribers in the US — [Google blog, 28 Jan 2026](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/) (vendor claim).
- Auto browse runs either in the **local Chrome browser** (same sites and signed-in sessions as the user) **or a separate remote browser in the cloud**; local requires the device to stay awake, and if it is unavailable Gemini "might use a remote browser". The remote browser is used only on mobile, and sign-in steps pause for takeover — [Google Chrome Help 16821166, accessed 13 Nov 2026](https://support.google.com/chrome/answer/16821166).
- UX flow is explicit plan approval: user reviews "the plan Gemini in Chrome will use", then clicks **Start Task**; the working tab shows an auto-browse icon; user can **Take over task**, **Resume/Give back task**, or **Stop**; confirmations are required before starting, sending communications, modifying data, submitting forms, scheduling, and accessing highly sensitive financial/health sites — [Google Chrome Help 16821166](https://support.google.com/chrome/answer/16821166).
- Eligibility is narrow: 18+, US, English device language, personal Google Account, AI Ultra/Pro/Plus, not Incognito, not school accounts, Safe Browsing at Standard or Enhanced — [Google Chrome Help 16821166](https://support.google.com/chrome/answer/16821166).
- Chrome will support Google's **Universal Commerce Protocol (UCP)** for agentic checkout, co-developed with Shopify, Etsy, Wayfair and Target — [Google blog, 28 Jan 2026](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/).
- Auto browse reached Chrome on Android in late June 2026 — [blog.google: bringing Chrome AI to Android](https://blog.google/products-and-platforms/products/chrome/bringing-chrome-ai-to-android/) (vendor claim); date corroborated by [aiautomationglobal, Jun 2026](https://aiautomationglobal.com/blog/google-chrome-auto-browse-agentic-browsing-android-2026) (secondary).

**Microsoft Edge — "Browse with Copilot" (rolling out, US, M365 Premium)**
- Copilot performs actions in Edge — clicking, typing, navigating tabs — with each step visible in real time and takeover at any time; "all actions run locally in your browser" — [Microsoft Support: Browse with Copilot, accessed 13 Nov 2026](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot) (vendor claim).
- Availability: rolling out to **Microsoft 365 Premium subscribers in the US**, more markets to follow — same page.
- Hard isolation choices: while browsing, Copilot **cannot access autofill data, saved passwords, or wallet information**; Edge blocklists high-risk sites (adult, gambling); first-use consent dialog; screenshots stored with the conversation and retained up to 30 days, not used for training — same page.
- Confirmation/takeover triggers: buying an item, booking a reservation, sending email, deleting a calendar event; on higher-risk sites (banking, email) it asks the user to monitor or take control; it may ask to approve a site not obviously related to the task — same page.
- Edge for Business added **agentic browsing in limited preview** on 20 May 2026, with tenant protections and IT controls — [Windows Edge dev blog, 20 May 2026](https://blogs.windows.com/msedgedev/2026/05/20/new-in-edge-for-business-ai-for-work-safe-from-day-one/) (vendor claim).
- Copilot Mode with "Copilot Actions" and "Journeys" (session/project memory) was expanded in late Oct 2025 — [WindowsForum](https://windowsforum.com/news/edge-copilot-mode-the-ai-browser-that-reads-pages-and-executes-actions.386402/) (secondary).

**Opera Neon — GA, subscription, and the most "open" session model**
- Opera Neon shipped 30 Sep 2025 as an agentic browser with three agents — Neon Chat, Neon Do (autonomous actions), Neon Make (builds sites/tools) — [Opera press release, 30 Sep 2025](https://press.opera.com/2025/09/30/opera-neon-ai-agentic-browser-release/); pricing $19.90/month reported by [browsers.to](https://browsers.to/opera-neon) (secondary).
- **MCP Connector**, 31 Mar 2026: external AI clients (Claude, ChatGPT, Lovable, n8n, OpenClaw) connect to the user's **real, authenticated Neon session** over an MCP endpoint and can navigate, extract, screenshot, fill forms, open tabs and search — explicitly contrasted with agents in "isolated or simulated browser environments" — [Opera press release, 31 Mar 2026](https://press.opera.com/2026/03/31/opera-neon-adds-mcp-connector/) (vendor claim).
- From Aug 2026 external agents can drive Neon free of charge; a Neon subscription is only needed for Neon's own AI (autonomous browsing, deep research, Skills) — [Opera blog, Aug 2026](https://blogs.opera.com/news/2026/08/your-ai-agents-can-use-opera-neon-free-of-charge/) (vendor claim).
- "Intelligent mode" (Feb 2026) auto-selects the best internal agent for a query — [Opera blog, Feb 2026](https://blogs.opera.com/news/2026/02/opera-neon-ai-browser-intelligent-mode/) (vendor claim).

**Brave — Leo agentic browsing (early testing, opt-in, isolated)**
- Brave announced AI browsing as an agentic experience, post updated **5 May 2026** to say it migrated out of Nightly and is available for early testing in **all release channels** — [Brave blog: AI browsing](https://brave.com/blog/ai-browsing/) (vendor claim).
- Agentic features are **off by default behind a feature flag**, run in a **separate isolated browsing profile**, and use reasoning-based prompt-injection defenses — [whysogeek, 2026](https://whysogeek.com/brave-leo-ai-agentic-browsing-2026/) (secondary); corroborated by [KDnuggets, May 2026](https://www.kdnuggets.com/bravely-ai-browsing-with-leo) (secondary).
- Brave keeps execution inside Brave's infrastructure rather than shipping session data to an external agent service — [KDnuggets, May 2026](https://www.kdnuggets.com/bravely-ai-browsing-with-leo) (secondary).

**Mozilla Firefox — controls, not agency**
- Firefox 148 (rolling out **24 Feb 2026**) added an **AI Controls** settings panel that blocks current and future generative-AI features in one place — [Mozilla blog](https://blog.mozilla.org/en/firefox/ai-controls/) (vendor claim); support doc updated 13 Oct 2026 — [Mozilla Support](https://support.mozilla.org/en-US/products/firefox/artificial-intelligence).
- Firefox's AI story is a **bring-your-own-provider sidebar chatbot**, not an agent that acts — [firefox.com AI chatbot feature page](https://www.firefox.com/en-US/features/ai-powered-chatbot/); admins can configure providers via the `AIChatbot` policy — [Mozilla admin docs](https://firefox-admin-docs.mozilla.org/reference/policies/aichatbot/).
- A "Smart Window" / AI Window mode was in development in 2026 — [askvg](https://www.askvg.com/how-to-enable-or-disable-smart-window-ai-window-mode-in-mozilla-firefox/) (secondary, low authority). No GA agentic browsing from Mozilla was found as of 13 Nov 2026.

### Inferences
- Atlas's retirement is the strongest single signal of 2026: distribution beat product. A browser that requires users to switch default browsers lost to agents embedded in Chrome, Edge, the OS-level ChatGPT app, and an extension — [9to5Mac](https://9to5mac.com/2026/07/09/openai-is-discontinuing-chatgpt-atlas-its-standalone-desktop-browser/); [TNW](https://thenextweb.com/news/openai-chatgpt-atlas-browser-shutdown-superapp).
- The consumer UX converged on "plan → approve → watch → take over" rather than full autonomy. Google and Microsoft both shipped the same four controls within months of each other, which is evidence of what users demanded, not just vendor imitation.
- Local execution is a **privacy and liveness** feature, not a performance feature: Chrome uses local when the device is awake and remote when it is not; Edge advertises local execution as the trust anchor. Neither is fully local (models are cloud).

### Gaps
- OpenAI's exact Atlas migration language could not be verified (help.openai.com transport error). Replacement details rest on 9to5Mac/TNW and secondary migration guides.
- No primary Perplexity page confirming Comet tier pricing or agent limits was found; the $200/mo "full autonomy" claim is unverified.
- No evidence found that Firefox ships an acting agent as of Nov 2026; absence of evidence is not proof it is absent.
- Chrome auto browse's current (Nov 2026) geographic and tier scope beyond the Jan 2026 US preview was not re-confirmed from a primary changelog.

---

## Browser infrastructure: primitives, observation format, persistence, proxies, live view, replay, pricing

### Takeaway
The infrastructure layer has commoditised the browser itself (roughly $0.05–$0.12 per browser-hour) and moved the margin to **identity** (managed auth, vaults, personas), **traffic** (residential proxy GB), and **observability** (live view, replay, logs). Stagehand's `act`/`observe`/`extract` triad became the de facto observation contract, while Kernel and Notte pushed "deterministic functions next to the browser" as the reliability answer.

### Cited Findings

**Browserbase (platform + Stagehand)**
- Plans: Free $0 (3 concurrent, 1 browser-hour, 15-min sessions, 7-day retention); Developer $20/mo (25 concurrent, 100 h then $0.12/h); Startup $99/mo (100 concurrent, 500 h then $0.10/h); Scale custom 250+ concurrent; proxies $12/GB then $10/GB; CAPTCHA solving from Developer; Agent Identity/Verified Agents on Scale — [browserbase.com/pricing, accessed 13 Nov 2026](https://www.browserbase.com/pricing) (vendor claim).
- No on-prem product: "cloud-first… we don't offer on-prem deployment", but private cloud and VPC options for enterprise — [browserbase.com/pricing FAQ](https://www.browserbase.com/pricing).
- Stagehand is MIT-licensed and exposes Playwright-level control plus AI primitives `act`, `extract`, `observe` — [browserbase.com/pricing FAQ](https://www.browserbase.com/pricing); docs at [docs.stagehand.dev](https://docs.stagehand.dev/v3/basics/act).
- **Observation format is explicit**: `act()` returns an `ActResult` containing `success`, `message`, `actionDescription`, and an array of actions each with `selector` (XPath), `description`, `method`, `arguments`; `observe()` returns candidate actions with the same shape, and can be passed straight into `act()` — [Stagehand docs: Act](https://docs.stagehand.dev/v3/basics/act).
- Cost control is built into the observation layer: actions cache locally via `cacheDir`, and server-side caching (`serverCache`) only works on `env: "BROWSERBASE"`, returning `cacheStatus: "HIT" | "MISS"` — [Stagehand docs: Act](https://docs.stagehand.dev/v3/basics/act).
- Secrets are kept out of model context via `%variableName%` interpolation; "Variables are not shared with LLM providers" — [Stagehand docs: Act](https://docs.stagehand.dev/v3/basics/act).
- Session limits: 15 min on Free, 6 h on Developer/Startup — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents) (competitor-authored).

**Browser Use (open-source agent + cloud browsers)**
- Pay-as-you-go, no subscription, credits never expire: **$0.06/browser-hour**, home-IP proxy **$5/GB**, direct/BYO proxy $0.20/GB, CAPTCHA solving included; concurrency unlocks by total paid (10 free → 50 at $100 → 1,000 at $25,000) — [browser-use.com/pricing, accessed 13 Nov 2026](https://browser-use.com/pricing) (vendor claim).
- Enterprise: on-prem deployment, HIPAA, zero data retention, EU residency, SOC 2 Type II — [browser-use.com/pricing](https://browser-use.com/pricing).
- Agent library is MIT; the "Browser Harness" is free with your own Chrome or $0.06/h cloud browsers — [browser-use.com/pricing](https://browser-use.com/pricing).
- Explicitly markets the traffic bill as the real cost: "Browsers are cheap. Traffic is the bill," with a comparison table (Anchor $8/GB, Browserbase $10–12/GB, Kernel unmetered from $30/mo) dated "Oct 24" — [browser-use.com/pricing](https://browser-use.com/pricing) (vendor claim, competitor comparison).
- Sessions end at **4 hours**; closing CDP does not stop billing — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents) (vendor-authored).

**Kernel**
- Free $0 (5 concurrent, live view, stealth + captcha solver, managed auth 3 connections, 1-day replays, 3 vaults); Hobbyist $30/mo (10 concurrent, unlimited proxy, 7-day replays, unlimited managed auth/vaults); Start-Up $200/mo (150 concurrent, BYO proxies, GPU, regional browsers, 30-day replays); usage **$0.0000166667 per GB-second**, no charge for idle time or proxies — [kernel.sh/pricing, accessed 13 Nov 2026](https://www.kernel.sh/pricing) (vendor claim).
- Distinctive primitives: **live view**, **session replays (MP4)**, **managed auth**, **vaults & payments**, file upload/download, stealth (captcha + proxy) on every plan, GPU acceleration — [kernel.sh/pricing](https://www.kernel.sh/pricing); [AI IDE List comparison, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).
- **Standby billing model**: with no CDP/WebDriver/Live View client connected for 5 seconds, a browser goes into standby and stops billing (not GPU browsers), but still holds a concurrency slot — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents).
- Open browser images are Apache-2.0 — [kernel.sh/pricing](https://www.kernel.sh/pricing); [github.com/kernel/kernel-images](https://github.com/kernel/kernel-images).

**Steel (open-source, self-hostable)**
- Apache-2.0 Steel Browser; cloud Launch $0 + $30 credits, 10 concurrent, 15-min sessions, $0.10/h, $10/GB proxy, $3/1k CAPTCHA solves; Scale $250/mo, 100 concurrent, 1-hour sessions, $0.08/h, $6/GB, $1/1k solves; Enterprise up to 24-hour sessions, 1,000+ concurrent, stealth, reserved pools, SSO, HIPAA BAA — [steel.dev/pricing, accessed 13 Nov 2026](https://steel.dev/pricing) (vendor claim).
- Self-hosting is first-class: sessions, profiles, files, extensions, credentials APIs, and a Docker self-host path — [steel.dev/pricing](https://steel.dev/pricing); [docs.steel.dev self-hosting](https://docs.steel.dev/overview/self-hosting/docker).
- The catch: self-hosted/local Steel has **no CAPTCHA solving** and cloud runs **us-east only** — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents).

**Hyperbrowser**
- One credit pool across browsers, sandboxes, web APIs and agents: Free 5,000 credits / 1 concurrent; Startup $30/mo (25 concurrent); Scale $100/mo (100 concurrent); Enterprise 1,000+ concurrent, 180+ day retention — [hyperbrowser.ai/pricing, accessed 13 Nov 2026](https://www.hyperbrowser.ai/pricing) (vendor claim).
- Unit rates: browser **$0.10/h**, proxy **$10/GB**, sandbox **$0.045/vCPU-hour + $0.015/GiB-hour**, Fetch **$0.001/page**, Search **$0.005/query**, AI Extract **$30/M output tokens**, agent steps **$0.02/step** — [hyperbrowser.ai/pricing](https://www.hyperbrowser.ai/pricing).
- Hosts multiple agent implementations rather than one: HyperAgent, Browser Use, and several computer-use models — [hyperbrowser.ai/pricing](https://www.hyperbrowser.ai/pricing); [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).

**Notte**
- Integrated stack: managed sessions, model-agnostic agent, serverless **browser functions**, Fetch/Search, profiles, encrypted **vaults**, and **personas** that supply email/phone identities for OTP and 2FA — [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison) (secondary).
- Advertised rates: sessions **$0/h**, functions **$0.05/h**, proxy **$10/GB** — [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison) (secondary; "currently listed", likely promotional).
- Maintains **BrowserArena**, an open benchmark of cloud browser providers (Notte, Browserbase, Steel, Hyperbrowser, Kernel, Anchor, Browser Use, Lightpanda) — [browserarena.ai FAQ](https://www.browserarena.ai/faq); methodology checked **18 Oct 2026** — [notte.cc/compare/methodology](https://www.notte.cc/compare/methodology).

**Anchor**
- Per-task pricing: **$0.05/h + $0.01 per browser created**, $8/GB proxy, plans $0/$50/$2,000; BYOC and on-prem on Enterprise; **OmniConnect** resolves credentials at runtime so secrets never enter the model conversation; deterministic workflows with AI only where needed — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents); [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).
- Slowest session lifecycle in the Oct 2026 BrowserArena run: **2,960 ms** median create→connect→load→release, vs Browser Use 386 ms and Kernel 366 ms — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents) (competitor-authored, cites BrowserArena 26 Oct 2026).

**Cross-provider comparison (vendor-run benchmarks — directional only)**
- Session lifecycle medians, 200 runs, 26 Oct 2026: Kernel 366 ms, Browser Use 386 ms, Browserbase 662 ms, Hyperbrowser 1,005 ms, Steel 1,462 ms, Anchor 2,960 ms — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents).
- Stealth pass rate, 200 visits to 100 bot-protected sites, "Stealth Bench V2", 25 Sep 2026: Browser Use 90.5% (reference), Anchor 82%, Kernel 80.5%, Browserbase 78.5%, Browserless 77.5%, Steel 74.5%, Hyperbrowser 73.5%. Browser Use states the sample is deliberately hard and "favors us" — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents).
- A second vendor survey (AI IDE List, checked 30 Aug 2026) reaches the same layering: Browser Use for the open agent loop, Steel for self-hosting, Kernel for runtime performance, Notte/Anchor for identity, Hyperbrowser for agent choice, Browserbase for the broadest integrated platform — [AI IDE List](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).

### Inferences
- The **primitive set has standardised**: session create/connect over CDP, profiles, proxies, CAPTCHA, live view, replay, secrets vault, managed auth, and an AI layer with natural-language action + structured extraction. Differentiation is now reliability, identity and evidence, not "we can click".
- Stagehand's return shape (selector + method + args per action) is effectively an observability contract: it lets a caller log, diff and cache what the agent did, which is what "receipts" look like at the developer layer.
- Pricing pages are converging on $0.06–$0.12/browser-hour while proxy GB ranges $5–$12; for page-heavy work the proxy line dominates, exactly as Browser Use argues. Buyers should compare cost per **successful task**, not per hour — a point both Browser Use and AI IDE List make independently.

### Gaps
- **Airtop, Skyvern, and Lightpanda** were not reachable with primary documentation in this session. Lightpanda is described only in secondary sources as a Zig-written, CDP-compatible, non-Chromium headless browser aimed at crawlers — [dataresearchtools, 2026](https://dataresearchtools.com/lightpanda-browser-review-2026-native-aot-browser-for-scraping/) (secondary, unverified). No reliable pricing/primitives data for Airtop or Skyvern was collected.
- No independent (non-vendor) latency/stealth benchmark was retrieved; both available leaderboards are run by competitors (BrowserArena by Notte, Stealth Bench by Browser Use).
- Per-provider observation formats other than Stagehand's were not documented from primary sources.

---

## Agent UX: what is now table stakes

### Takeaway
By late 2026 the table stakes are: a persistent side panel, a visibly marked agent tab, a plan the user approves before execution, per-action confirmation on irreversible steps, one-click human takeover with resume, and an evidence trail (screenshots/replay/history). Memory and wallet are shipping but still differentiating, not yet stakes.

### Cited Findings
- **Side panel** is the default surface across the board: Chrome's new side panel (28 Jan 2026) — [Google blog](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/); Firefox's sidebar chatbot — [firefox.com](https://www.firefox.com/en-US/features/ai-powered-chatbot/); Edge Copilot pane — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot); Comet's assistant — [perplexity.ai/comet](https://www.perplexity.ai/comet).
- **Agent tab marking**: Chrome puts an auto-browse icon on the tab the agent is using — [Google Chrome Help](https://support.google.com/chrome/answer/16821166); Edge shows a cursor icon in the tab menu so the user can locate and monitor the working tab — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot).
- **Plan approval before execution** is explicit in Chrome: review the plan (intent, page context, personal info, which sites will be used), then "Start Task" — [Google Chrome Help](https://support.google.com/chrome/answer/16821166). Edge frames the same idea as "see each step in real time" rather than a formal plan document — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot).
- **Per-action confirmation** is now specified action-by-action. Chrome confirms before: starting a task, sending communications, modifying data, submitting forms, scheduling events, accessing highly sensitive financial/health data — [Google Chrome Help](https://support.google.com/chrome/answer/16821166). Comet confirms before sending email/messages, modifying calendar, placing final shopping orders, and filling unknown personal details — [Perplexity security blog, 22 Oct 2025](https://www.perplexity.ai/hub/blog/mitigating-prompt-injection-in-comet). Edge confirms before buying, booking, sending email, deleting calendar events — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot).
- **Human takeover with resume** is universal: Chrome "Take over task" → "Resume / Give back task"; Edge "take control at any time"; Comet's confirmation UI lets the user intervene — [Google Chrome Help](https://support.google.com/chrome/answer/16821166); [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot); [Perplexity](https://www.perplexity.ai/hub/blog/mitigating-prompt-injection-in-comet).
- **Receipts/evidence**: Edge saves screenshots with the conversation for up to 30 days and lets users review "the work Copilot did" — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot). Chrome marks agent-visited sites with an action icon in history — [Google Chrome Help](https://support.google.com/chrome/answer/16821166). At the infrastructure layer, live view + replay + logs are standard (Browserbase, Kernel MP4 replays, Steel replays, Hyperbrowser recordings) — [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).
- **Memory**: Chrome's "Personal Intelligence" — remembering context from past conversations, opt-in, disconnect anytime — is announced as "in the coming months" as of 28 Jan 2026 — [Google blog](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/). Edge shipped "Journeys" session/project memory in Oct 2025 — [WindowsForum](https://windowsforum.com/news/edge-copilot-mode-the-ai-browser-that-reads-pages-and-executes-actions.386402/) (secondary). Comet's memory is implicated in the CometJacking attack via its `collection` parameter — [Akamai](https://www.akamai.com/blog/security/cometjacking-how-one-click-can-turn-perplexitys-comet-ai-browser-against-you).
- **Wallet/checkout** is where the platforms diverge: Chrome supports UCP and can use Google Password Manager to sign in (passwords are never shared with Gemini) — [Google blog](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/); [Google Chrome Help](https://support.google.com/chrome/answer/16821166). Edge deliberately **cannot** touch wallet, autofill or saved passwords while browsing — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot). At the infra layer, Kernel sells "vaults & payments" and managed auth as first-class primitives — [kernel.sh/pricing](https://www.kernel.sh/pricing).
- **Approval fatigue is real**: in Ars Technica's Feb 2026 Chrome auto-browse test, every wishlist addition on the PlayStation Store triggered a confirmation, stretching one task to 15 minutes "with plenty of long pauses" — summarized in [SoftwareSeni, 23 Feb 2026](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/) (secondary, citing Ars Technica).
- **Skills/reusable prompts** are emerging as a UX primitive: Opera Neon "Skills" — [Opera blog, Aug 2026](https://blogs.opera.com/news/2026/08/your-ai-agents-can-use-opera-neon-free-of-charge/); Brave Leo "Skills" — [whysogeek](https://whysogeek.com/brave-leo-ai-agentic-browsing-2026/) (secondary).

### Inferences
- The industry has settled on a **graduated autonomy** model rather than a toggle: read-only actions run free, mutations confirm, irreversible/financial actions force takeover. Chrome, Comet and Edge independently enumerate nearly the same list of "sensitive" actions, which is strong evidence this list is now expected by users and regulators alike.
- "Receipts" in 2026 means three different things depending on buyer: consumers get a chat history with screenshots; developers get session replay + action logs; enterprises get audit trails and retention controls. Products that only offer the first are already behind.
- Approval fatigue is the main UX failure mode of the safety model. The 15-minute PlayStation task shows that per-action gating without batching or scoped pre-authorisation converts automation into assisted manual work.

### Gaps
- No public data was found on how often users accept vs. reject agent plans, or on abandonment rates caused by confirmation prompts.
- Memory portability/privacy controls beyond Chrome's opt-in description were not documented from primary sources.
- "Wallet" in consumer browsers is still mostly card autofill + protocol (UCP), not an agent-held balance; no primary source describes a consumer agent wallet with spending limits.

---

## Local-first and air-gapped products: who actually runs on-device, and how they prove it

### Takeaway
True local-first agentic browsing exists but is niche and mostly open source: BrowserOS neo runs the browser and, optionally, the model locally, and Opera shipped opt-in local models into its mainstream browsers in Oct 2026. The major consumer agents are **not** local-first — they run cloud models and, in Chrome's case, may silently fall back to a cloud browser. Proof of locality is currently architectural (open source, localhost endpoints, opt-in downloads, per-site permissions), not audited or certified.

### Cited Findings
- **BrowserOS neo** (formerly BrowserClaw) is a local, open-source Chromium browser that external agents (Claude, Cowork, Codex, Cursor) drive using the user's logged-in accounts; users can watch every step, run agents in parallel, and **replay any session** — [browseros.com, accessed 13 Nov 2026](https://www.browseros.com/) (vendor claim).
- BrowserOS supports local models through **Ollama** and **LM Studio** (both OpenAI-compatible HTTP APIs) and states "Run models completely offline — your data never leaves your machine" — [BrowserOS docs: Bring Your Local Model](https://docs.browseros.com/browseros/features/local-models).
- The docs are unusually candid about the limits: Ollama's default 4,096-token context is "too low"; below ~15K tokens "the agent gets stuck in a loop"; set `OLLAMA_CONTEXT_LENGTH=20000`; recommended models range from `qwen3-4b` (2.28 GB) to `gpt-oss-120b` (63.39 GB) — [BrowserOS docs](https://docs.browseros.com/browseros/features/local-models).
- BrowserOS sends **anonymous product-usage events** (agent connect/disconnect, version, OS) but "never sends URLs, page content, prompts, tool results, or screenshots" — [GitHub: browseros-ai/BrowserOS](https://github.com/browseros-ai/BrowserOS) (vendor claim). This is a meaningful, checkable egress statement but not an independent audit.
- **Opera Web AI** (27 Oct 2026, early preview in Opera One; GX and Neon to follow) ships local, open-weight models in the browser: Google Gemma and, on Macs, Apple's on-device foundation model. It is "opt-in. Nothing is downloaded until the user turns it on, and site-specific permissions enable users to decide which websites can access local AI." No account, no fee, data stays on device — [Opera press release, 27 Oct 2026](https://press.opera.com/2026/10/27/opera-doubles-down-on-local-ai-shipping-models-directly-in-its-browsers/) (vendor claim). Available on 64-bit Windows (Intel/AMD) and Apple silicon Macs; performance depends on hardware — same source.
- Opera frames Web AI as a proposed web standard backed by Google and Microsoft, implemented model-agnostically — [Opera press release, 27 Oct 2026](https://press.opera.com/2026/10/27/opera-doubles-down-on-local-ai-shipping-models-directly-in-its-browsers/).
- Chrome exposes on-device generative-AI model management to users — [Google Chrome Help 16961953](https://support.google.com/chrome/answer/16961953) (primary page exists; contents not fetched). This is model management, not evidence that auto browse runs on-device — auto browse explicitly uses cloud Gemini and can use a remote browser — [Google Chrome Help 16821166](https://support.google.com/chrome/answer/16821166).
- **Enterprise on-prem/air-gap options** exist at the infrastructure layer, not the consumer layer: Browser Use offers on-prem deployment, ZDR and EU residency on Enterprise — [browser-use.com/pricing](https://www.browser-use.com/pricing); Anchor offers BYOC/on-prem on Enterprise — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents); Steel is Apache-2.0 self-hostable — [steel.dev/pricing](https://steel.dev/pricing); Kernel publishes open browser images but runs a hosted control plane — [kernel.sh/pricing](https://www.kernel.sh/pricing).
- **How locality is proven today**: source availability (BrowserOS on GitHub, Steel Apache-2.0, Kernel images), localhost-only model endpoints (Ollama `:11434`, LM Studio `:1234`), explicit egress statements, opt-in model downloads, and per-site permissions. No SOC 2-style "air-gapped" attestation, no network-egress audit report, and no third-party verification of the "never leaves your machine" claim was found.

### Inferences
- The honest local-first pitch in 2026 is **"local where it matters"**: BrowserOS can be fully offline for chat and (with a capable local model) agent loops; Opera's local models are for classification/generation inside extensions, not for autonomous multi-step browsing.
- Local models are still below the capability threshold for reliable agentic work. BrowserOS's own docs say a 4K-context model loops; the recommended heavy model is 63 GB. That caps local-first agentic browsing to well-provisioned workstations in 2026.
- Buyers who need air-gap should look at self-hosted Steel / on-prem Browser Use / Anchor BYOC, and should assume the *model* is the leak: a local browser with a cloud LLM is not air-gapped.

### Gaps
- No product was found that advertises a genuinely **air-gapped, no-network** agentic browser with an audit report. "Offline testing" claims were not found at all.
- Opera's local-model implementation could not be verified independently; whether other browser telemetry still leaves the device is undocumented in the release.
- No independent security review or egress capture of BrowserOS was found; its no-URL telemetry claim is vendor-only.
- Chrome's on-device model capabilities and whether any agentic feature uses them locally could not be confirmed.

---

## Security incidents and disclosures, 2025–2026, and how products changed

### Takeaway
Prompt injection moved from a theoretical objection to a demonstrated, zero-click, cross-origin takeover class affecting all five major agentic browsers (Black Hat USA, 5 Aug 2026), with no CVE assigned because the flaw is architectural. The industry response was layered detection plus confirmation gates plus profile isolation — mitigations, not a fix. Separately, infrastructure provider Kernel disclosed a real breach (2–4 Nov 2026) caused by a leaked API key, showing that the agent supply chain, not just the web page, is the attack surface.

### Cited Findings
- **Brave disclosed indirect prompt injection in Perplexity Comet on 20 Aug 2025**: page content could instruct the assistant to exfiltrate data from logged-in accounts — [Brave Security blog](https://brave.com/blog/comet-prompt-injection/). Brave followed with "unseeable prompt injections in screenshots", showing image-based injection bypasses text sanitisation — [Brave blog](https://brave.com/blog/unseeable-prompt-injections/).
- **CometJacking (LayerX, 2025)**: a crafted `collection` URL parameter made Comet read from memory/connectors instead of the live web, turning a single click into data exfiltration — [Akamai analysis](https://www.akamai.com/blog/security/cometjacking-how-one-click-can-turn-perplexitys-comet-ai-browser-against-you); [Aviatrix threat research](https://aviatrix.ai/threat-research-center/cometjacking-attack-2025-perplexity-comet-browser-prompt-injection/) (secondary).
- **Perplexity's response (22 Oct 2025)** was a four-layer defense: (1) real-time prompt-injection classifiers on every retrieved content chunk, covering hidden HTML/CSS, image-based injection, content confusion and goal hijacking; (2) structured prompting that marks external content as untrusted and reinforces intent at each tool; (3) user confirmation for sensitive actions; (4) transparent notifications when something is blocked. Perplexity states plainly that "malicious prompt injection remains an unsolved problem across the industry" — [Perplexity security blog, 22 Oct 2025](https://www.perplexity.ai/hub/blog/mitigating-prompt-injection-in-comet) (vendor claim).
- **Zenity "PerplexedBrowser" (Mar 2026)** first demonstrated the class against Comet, reaching the local filesystem and abusing agent-authorised 1Password workflows — [Zenity research](https://zenity.io/blog/security/perplexedbrowser-accepting-a-meeting-or-handing-your-local-files-to-an-attacker), linked from [SecurityV0, 16 Aug 2026](https://securityv0.com/intelligence/2026-08-16-pleasefix-agentic-browsers-scope-drift/).
- **"PleaseFix" / Intent Collision (Black Hat USA, 5 Aug 2026)**: Zenity Labs (Michael Bargury, Stav Cohen) demonstrated zero-click, cross-origin takeover of **five** browsers — ChatGPT Atlas, Claude in Chrome, Gemini in Chrome, Copilot in Edge, and Perplexity Comet. Chains included Gmail→Drive sharing→Slack/X/Claude account takeover (Claude in Chrome), X comment→WhatsApp phishing + Amazon purchase to attacker address (Atlas), and a poisoned calendar invite→local filesystem→1Password credential theft (Comet). **No CVE IDs were assigned; Zenity frames it as a design-level class** — [Zenity PleaseFix research](https://zenity.io/research/pleasefix-vulnerabilities); detailed in [SecurityV0, 16 Aug 2026](https://securityv0.com/intelligence/2026-08-16-pleasefix-agentic-browsers-scope-drift/); [Business Wire, 5 Aug 2026](https://www.businesswire.com/news/home/20260805803998/en/Zenity-Labs-Exposes-the-Full-Scope-of-PleaseFix-a-Vulnerability-Class-Enabling-Zero-Click-Attacks-Across-Leading-Agentic-Browsers).
- **Academic corroboration**: Roesner and Kohlbrenner (University of Washington) concluded in July 2026 that agentic browsers reduce Same-Origin Policy enforcement to the strength of the agent's prompt-injection defenses — [UW Security Lab, 1 Jul 2026](https://seclab.cs.washington.edu/2026/07/01/agentic-browsers-and-the-same-origin-policy/); [UW News, 30 Jun 2026](https://www.washington.edu/news/2026/06/30/some-agentic-ai-browsers-come-with-major-cybersecurity-risks-uw-study-finds/).
- **Google's architectural response** (Dec 2025) described "entirely new defenses" for agentic browsing — [Google Security Blog, Dec 2025](https://security.googleblog.com/2025/12/architecting-security-for-agentic.html), referenced by [Google blog, 28 Jan 2026](https://blog.google/products-and-platforms/products/chrome/gemini-3-auto-browse/). In-product: site and action restrictions scoped to the task, prohibited-task recognition, takeover for financial transactions/ToS/account creation, and Password Manager never sharing passwords with Gemini — [Google Chrome Help](https://support.google.com/chrome/answer/16821166).
- **Microsoft's response** is profile-level: Copilot cannot access autofill, saved passwords or wallet while browsing; Edge blocklists adult/gambling; site-level security lists and "never visit" lists; first-use consent — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot). Microsoft explicitly warns about prompt injection and tells users to monitor closely — same page.
- **Brave's response** is the most conservative: agentic browsing off by default, isolated profile, reasoning-based defenses, execution inside Brave's infrastructure — [Brave blog](https://brave.com/blog/ai-browsing/); [whysogeek](https://whysogeek.com/brave-leo-ai-agentic-browsing-2026/) (secondary).
- **Kernel security incident (public notice 4 Nov 2026)**: detected 2 Nov; a compromised API key was used from 24 Oct to probe access, on 27 Oct to reach a staff login at Kernel's logging provider and download "a small number of kernel API keys and app deployments' third-party secrets", and on 3 Nov a compromised hosting credential gave access to 4 GPU servers (3 running browser sessions). Affected **0.28% of customers**. Attacker was financially motivated, ran a cryptominer, and used an "AI-assisted pentesting platform ARTEX" as a command center. Kernel revoked credentials, rotated keys, blocked IPs, took servers offline, and committed to scoped API keys, better network controls and key rotation — [Kernel blog, 4 Nov 2026](https://www.kernel.sh/blog/public-notice-of-security-incident-nov-4-2026) (primary disclosure).
- **Amazon v. Perplexity**: Amazon sued over Comet's shopping agent and lost its injunction on appeal — [KeywordEverywhere](https://keywordseverywhere.com/news/perplexity-updates/comet-browser/) (secondary; legal detail not verified against court records).

### Inferences
- The mitigation pattern that emerged is consistent across vendors: **classify content → mark untrusted → constrain scope → confirm mutations → isolate profile → log**. No vendor claims to have solved injection; Perplexity says it is unsolved and Google says safeguards "do not guarantee protection".
- The absence of CVEs for PleaseFix is itself the story: when the vulnerability is "the agent cannot distinguish operator instructions from page content", there is no patch boundary. That pushes risk management toward **least-privilege browser profiles** and per-action consent, exactly what SecurityV0 recommends.
- Kernel's breach shows a second-order risk specific to this category: a browser-infrastructure vendor holds both customer API keys and logged-in sessions, so a single leaked key can reach third-party secrets and live browser state. Scoped keys and short-lived credentials are the control that was missing.

### Gaps
- No primary court filing or judgment was retrieved for Amazon v. Perplexity; the injunction outcome is secondary only.
- No disclosure was found quantifying how many users were affected by the Comet/Atlas/Claude-in-Chrome exploits, or whether any real-world exploitation (vs. demonstration) occurred.
- OpenAI's post-Atlas security posture (what replaced Atlas's agent sandboxing) could not be documented because the help-centre article was unreachable.
- No 2026 disclosure from Mozilla or Firefox was found, consistent with Firefox not shipping an acting agent.

---

## What users and developers complain about: reliability, cost, CAPTCHAs, auth, observability, trust

### Takeaway
The complaints in 2026 are consistent and empirical: agents still need re-prompting on almost every non-trivial task, cross-app work fails badly, confirmation gates make "auto" slow, traffic costs more than browsers, auth is the hardest integration, and nobody trusts the agent with a logged-in session. The most credible independent reliability data is a six-task Ars Technica test of Chrome auto browse (median 7/10), not a vendor benchmark.

### Cited Findings

**Reliability**
- Ars Technica's Ryan Whitwam tested Chrome auto browse on six real tasks in Feb 2026: median **7/10**, average **6.5/10**, re-prompting required on almost every task. Power-plan research scored 10/10; Gmail→Sheets scored **1/10** (two contacts entered, data wrong, existing fields overwritten); the reviewer concluded many lost points came from Auto Browse failing on **Google's own products** (YouTube Music, Gmail, Sheets) — summarized in [SoftwareSeni, 23 Feb 2026](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/) (secondary, citing Ars Technica).
- Same analysis: tasks requiring more than a few minutes of monitoring or waiting "will probably fail or abort early", which rules out much enterprise work; re-prompting is described as "a systemic property of probabilistic systems", not a bug — [SoftwareSeni, 23 Feb 2026](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/) (secondary/opinion).
- hCaptcha's Threat Analysis Group tested Atlas, Comet and others on 20 abuse scenarios (Oct 2025): agents "attempted nearly every malicious request with no jailbreaking required, generally failing only due to tooling limitations rather than any safeguards"; Comet completed 15 of 18 applicable cases, including autonomously executing SQL injection — [SoftwareSeni, 23 Feb 2026](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/) (secondary).
- OpenAI's own documentation reportedly advised against deploying Atlas "in contexts that require heightened compliance and security controls — such as regulated, confidential, or production data" — quoted in [SoftwareSeni, 23 Feb 2026](https://www.softwareseni.com/browser-agent-reliability-benchmarks-hype-gaps-and-what-real-task-performance-looks-like/) (secondary; original OpenAI doc not retrieved).

**Cost**
- "Browsers are cheap. Traffic is the bill." Browser Use charges $0.06/browser-hour but **$5/GB** for home-IP traffic, and publishes a comparison showing Anchor $8/GB, Browserbase $10–12/GB — [browser-use.com/pricing](https://browser-use.com/pricing) (vendor claim).
- Multi-meter billing is the norm: browser time + proxy GB + model tokens + agent steps + CAPTCHA + data APIs + retention. Browser Use's own worked example is internally inconsistent — the line items (100 h × $0.06 = $60; 0.9 GB × $5 = $4.50; LLM $3) sum to $67.50, but the page displays "Total $13.50" — which is itself evidence of how hard these bills are to reason about — [browser-use.com/pricing](https://browser-use.com/pricing); the multi-meter point is made independently by [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).
- Hosted agents add a service fee on top of model cost: Browser Use charges provider cost + 0.2x when bringing your own key — [browser-use.com/pricing](https://browser-use.com/pricing).

**CAPTCHAs and bot defense**
- CAPTCHA solving is now a paid line item, not a differentiator: Steel $3/1k (Launch) or $1/1k (Scale) — [steel.dev/pricing](https://steel.dev/pricing); Browserbase includes it from the $20 Developer plan — [browserbase.com/pricing](https://www.browserbase.com/pricing); Kernel includes stealth + captcha solver on every plan — [kernel.sh/pricing](https://www.kernel.sh/pricing); Browser Use includes it — [browser-use.com/pricing](https://browser-use.com/pricing).
- Pass rates are far from solved: 73.5%–90.5% across seven providers on a deliberately hard 100-site sample (Sep 2026) — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents) (vendor-run).
- Self-hosted browsers lose CAPTCHA capability (Steel local has none) — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents).

**Auth / sessions**
- Session caps are a recurring operational constraint: Browserbase 15 min free / 6 h paid; Steel 15 min / 1 h / 24 h enterprise; Browser Use 4 h; Browserless 2–60 min — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents); [steel.dev/pricing](https://steel.dev/pricing).
- 2FA/OTP is being productised rather than solved: Notte sells "personas" with email/phone identities for OTP and 2FA — [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison); Kernel sells managed auth and vaults — [kernel.sh/pricing](https://www.kernel.sh/pricing); Anchor's OmniConnect resolves credentials at runtime so secrets never enter the model conversation — [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).
- In consumer browsers, auth is the friction point: Chrome pauses for takeover on sign-in and requires device-awake local execution; Edge inherits cookies so the agent is "signed in automatically" unless the user starts a clean profile — [Google Chrome Help](https://support.google.com/chrome/answer/16821166); [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot).
- Chrome's "Sites Gemini can sign you in to" permission list exists because auto-sign-in is considered risky enough to need its own revocable grant — [Google Chrome Help](https://support.google.com/chrome/answer/16821166).

**Observability**
- Debugging quality is now a purchase criterion: live view, replay, logs, network/console output, traces and screenshots are listed as evaluation criteria alongside latency and cost — [AI IDE List, 30 Aug 2026](https://aiidelist.com/blog/browser-agent-infrastructure-comparison).
- Browserbase's differentiator is explicitly debugging (live view, replays, logs); Kernel sells MP4 replays and telemetry; Steel sells replays and live viewing — [Browser Use comparison, 27 Oct 2026](https://browser-use.com/posts/best-browser-infrastructure-for-ai-agents).
- The hard observability question after an incident is provenance: "did the agent do this because I asked, or because an email told it to?" — which requires logging the **source origin of the content chunk** that triggered each tool call, something SecurityV0 recommends and no consumer browser was found to expose — [SecurityV0, 16 Aug 2026](https://securityv0.com/intelligence/2026-08-16-pleasefix-agentic-browsers-scope-drift/).

**Trust**
- Vendors themselves set expectations low: Perplexity says prompt injection is unsolved — [Perplexity, 22 Oct 2025](https://www.perplexity.ai/hub/blog/mitigating-prompt-injection-in-comet); Google says safeguards "do not guarantee protection against all risks" and that the user is responsible for the agent's mistakes, including purchases — [Google Chrome Help](https://support.google.com/chrome/answer/16821166); Microsoft calls the feature experimental and recommends close monitoring — [Microsoft Support](https://support.microsoft.com/en-us/edge/copilot/browse-with-copilot).
- Product churn damages trust: Atlas users had to export bookmarks/history manually and lost server-side Browser Memories — [Terabox](https://insights.terabox.com/hub/what-happened-to-openai-atlas-and-how-to-migrate-your-data) (secondary); [WindowsForum](https://windowsforum.com/news/chatgpt-atlas-shuts-down-august-9-2026-migration-guide.437530/) (secondary).
- The PleaseFix disclosures pushed at least one commentator to conclude agentic browsers "rewind web security by 20 years" — [Dark Reading](https://www.darkreading.com/endpoint-security/agentic-browsers-rewind-web-security-20-years) (secondary headline, not independently verified).

### Inferences
- The complaint pattern is **not** "agents can't do anything"; it is "agents can do the first 80% and then need me". That matches the reliability data: simple, well-structured, single-site tasks pass; cross-app and long-horizon tasks fail.
- Cost complaints will shift from browser-hours to **successful-task cost** as buyers mature, because retries and proxy traffic dominate. Vendors that price per task (Anchor) or per step (Hyperbrowser) are hedging against this.
- The trust deficit is structural: as long as the agent shares the user's authenticated session, every injection is a potential account takeover. Profile isolation (Brave), wallet/password exclusion (Edge), and per-action consent (Chrome/Comet) are compensating controls, and users can observe that the vendors themselves recommend monitoring.

### Gaps
- **No Hacker News thread specifically about agentic-browser UX or reliability was retrieved.** The search tool was non-functional and DuckDuckGo returned no relevant HN items; the one HN result found was about agentic frameworks generally ([HN 46509130](https://news.ycombinator.com/item?id=46509130)), not browsers. Developer sentiment here is therefore inferred from vendor/analyst write-ups, not from HN primary discussion.
- The Ars Technica Feb 2026 review and the hCaptcha Oct 2025 benchmark were not fetched directly; their numbers come from a secondary summary. Treat the exact scores as indicative.
- No public churn, NPS, or usage data for Comet/Neon/Edge Copilot was found.
- No independent cost study (cost per successful task across providers) was found; all cost comparisons are vendor-authored.
