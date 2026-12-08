# hubspot-funnel-mcp

An MCP server that lets Claude (or any MCP client) answer sales-funnel questions about a HubSpot deal pipeline. It doesn't hand the model raw CRM access. It exposes **five closed, read-only analytical tools** with fixed definitions:

> *"Which deals are stalling?" · "Did conversion drop, and at which step?" · "Why are we losing deals this month?" · "Is anyone on the team clearly off?"*

The model chooses which question to ask and how to explain the answer. The code decides what a "conversion" or a "loss" means, and it decides the same way every time.

It runs **in demo mode with synthetic data in two minutes**, no HubSpot account needed.

---

## Quick start (demo)

```bash
git clone https://github.com/diego-thebridge/hubspot-funnel-mcp
cd hubspot-funnel-mcp
uv sync            # or: pip install -e .

# Add it to Claude Code
claude mcp add funnel -- uv run hubspot-funnel-mcp
```

Then ask Claude: *"Why are we losing more deals lately?"* or *"Which step of the funnel got worse?"*

The demo data is fictional but has two stories planted in it, and the tools should find both:
- **price-related losses** have been climbing for the last ~6 weeks (`loss_reasons` raises an alert for that family and for no other);
- **one rep converts clearly below the team** (`owner_performance` flags them, and declines to judge a newcomer with too few deals).

Every answer in demo mode says so in `data_source`, so nobody can mistake it for real data.

## The tools

| Tool | Business question | Notes |
|---|---|---|
| `stalled_deals` | Which open deals have gone quiet? | Separates recoverable deals from zombies. Also catches deals **nobody ever touched**, which a plain date filter misses. |
| `weekly_summary` | What came in this week vs last? | A raw snapshot in the team's time zone, Monday to Sunday. |
| `funnel_snapshot` | Which step of the funnel moved? | Stage-to-stage conversion for a mature cohort vs the previous one. |
| `loss_reasons` | Why are we losing deals? | Reasons grouped into families, against a baseline of 8 weekly cohorts. |
| `owner_performance` | Is anyone clearly above or below the team? | Wilson intervals; *restricted* (it names people). |

## Design decisions

These choices are what make the numbers trustworthy. Most of them came from a number that **silently** disagreed with the sales team's own reports.

**1. Closed tools, not query access.** Each tool answers one business question end to end. If you let a model write CRM queries, each conversation ends up with its own definition of "conversion", and two people asking the same question get different numbers. The tool docstrings are written for the model: they say what each number means and how *not* to misread it.

**2. Mature cohorts.** Rates are measured on deals created in a window that **ends `maturity_days` ago** (14 by default), and only outcomes within that horizon count. A window that reaches today holds deals created yesterday that haven't had time to win or lose, which inflates "open" and deflates both conversion and loss. With every cohort measured at the same age, comparisons are fair. The price is a deliberate lag, and the tools say so.

**3. Immutable timestamps, not current stage.** Funnel reach uses *date entered stage* properties. `dealstage` gets overwritten: a won deal that is later cancelled would vanish from last month's numbers, and a past week's count would shrink every time you re-ran it. A deal that skipped a stage still counts as having passed through it.

**4. Time zones and date-only properties.** Weeks cut at **local** midnight, because that's where the team cuts, and numbers that are off by three deals every week never earn trust. HubSpot `date` properties are calendar days stored at midnight UTC. Converting them to local time shifts whole cohorts by a day without raising any error, so they're handled separately. Same-day events with an "earlier" hour are legitimate. An outcome on an earlier *day* is data-entry noise and is discarded.

**5. Losses as a share of deals created, plus share of losses.** If you measure each loss family as a share of *losses*, the families always add up to 100%, so they drag each other around: when ghosting is half of all losses, any move in ghosting fakes a move in everything else. `loss_reasons` gives each family as a % of deals **created**, and also its **share of losses** against baseline. That second number tells you whether a family gained weight or just rose with an overall increase in losses.

**6. Statistical humility about people.** `owner_performance` compares each person with the *rest of the team* using a Wilson interval, and returns a `verdict` that is the only thing meant to be repeated as a conclusion. Three wins out of three deals is "not enough data", not "100%". Wilson rather than a normal approximation because sales reps often have a handful of deals, and at small n the normal interval goes out of bounds and claims more certainty than the data has.

**7. Every answer says how old it is and where it came from.** `data_as_of`, `age_minutes` and `data_source` travel with every response, cached or not.

**8. Read-only, and people's data stays out of storage.** The client only reads. Owner names are resolved live and exist only for the duration of a response. The response cache is in-process memory: names of people and deals never land in a cache table.

**9. Fail closed on the remote server.**
- Google OAuth gives a verified identity.
- The email domain must match **exactly** (`x@evil-example.com` is not `example.com`).
- An optional pilot allowlist limits who gets in.
- Restricted tools are **hidden** from people without access, not just refused, so the model doesn't keep offering them.
- If an access list variable is missing, the server refuses to start rather than opening up to the whole domain.
- In remote mode the server refuses to run without a real token: a public endpoint serving synthetic numbers to real users would be worse than no endpoint at all.

**10. Configuration, not code.** Pipeline, stages, properties, exclusions and loss-reason families all live in one YAML file, which is validated at startup. Things like a loss reason mapped to two families, or a funnel that doesn't end with the won stage, fail loudly at boot, not halfway through a conversation.

## Architecture

```mermaid
flowchart LR
    C[Claude / MCP client] -- stdio or HTTPS --> S[FastMCP server]
    S --> A{AccessControl<br/>remote only}
    A --> F[freshness + cache]
    F --> T[5 analytical tools]
    T --> K{client}
    K -- HUBSPOT_TOKEN --> H[(HubSpot Search API<br/>read-only)]
    K -- no token --> D[(synthetic demo data)]
    Y[config.yaml] -.-> T
```

```
src/funnel_mcp/
  tools.py      the five tools: business definitions live here
  timeutil.py   cohorts, horizons, time zones, date-only handling
  hubspot.py    read-only client (pagination, 429 retry, 10k guard) + demo client
  stats.py      Wilson interval
  cache.py      freshness stamps, in-memory TTL cache
  access.py     domain / pilot / restricted-tool access control
  server.py     local (stdio) and remote (HTTP + Google OAuth) servers
  demo_data.py  deterministic synthetic portal
```

## Use it with your HubSpot

1. Create a private app with `crm.objects.deals.read` (and `crm.objects.owners.read` if you want names).
2. `cp config/config.example.yaml config/config.yaml` and fill in your pipeline, stage ids and properties. **Check each property on real deals.** The usual failure isn't an error, it's an empty table: a field that looks right but is 2% populated, or an enum *label* used where the API returns an *internal value*.
3. `cp .env.example .env`, then set `HUBSPOT_TOKEN` and `FUNNEL_CONFIG=config/config.yaml`.

## Deploy as a remote connector (Cloud Run)

```bash
# config.yaml goes in Secret Manager too, mounted as a file
gcloud run deploy hubspot-funnel --source . --region europe-southwest1 \
  --set-env-vars FUNNEL_CONFIG=/app/config/config.yaml,BASE_URL=https://... \
  --set-secrets /app/config/config.yaml=funnel-config:latest,HUBSPOT_TOKEN=hubspot-token:latest,...
```

The server runs in stateless HTTP mode because Cloud Run spreads requests across instances and stops them when idle. For the same reason, set `FIRESTORE_PROJECT` so OAuth sessions survive across instances (they're stored encrypted with `OAUTH_STORAGE_KEY`). Then add the `/mcp` URL as a custom connector in Claude.

## Keeping your company's deployment private

This repo is meant to be used as a **core** package. A private repo for a specific company only needs to contain its `config.yaml`, its secrets and its deploy script, and install the core:

```bash
pip install "hubspot-funnel-mcp[remote] @ git+https://github.com/diego-thebridge/hubspot-funnel-mcp"
```

Anything specific to that company stays in the private repo. Improvements to the generic logic come back here.

## Tests

```bash
uv run pytest      # 46 tests, no network, frozen clock
./scripts/check_secrets.sh
```

## Origin

This started as a working tool for a real B2C sales funnel: the numbers had to match, deal for deal, the ones the sales and admissions teams reported. This repo is the generic version, rewritten from scratch with no company data, ids or history.

MIT licensed.
