# Member ingest-and-merge service

Takes member exports that contain duplicates and late records, builds one trusted record per person, and tells care managers and agents who may be called and in what order.

- **Live status page:** https://takehome-api.livelystone-2d66bcaa.uaenorth.azurecontainerapps.io (counts only, no sign-in)
- **API docs:** [`/docs`](https://takehome-api.livelystone-2d66bcaa.uaenorth.azurecontainerapps.io/docs). A read-only key for reviewers is in the test submission.

With the supplied export: 115 source records become **112 people**. 12 have opted out, and 81 can be called.

## Run it

```bash
docker compose up --build
```

Then load the export files, which are not in this repo (see *Privacy*):

```bash
pip install -r requirements-dev.txt
API_KEY=local-write python scripts/load.py <folder with the JSON files>
```

Run the load twice: the second run reports `new_versions: 0`. The status page is at http://localhost:8000.

```bash
curl -s -X POST localhost:8000/v1/members/lookup -H "Authorization: Bearer local-read" \
  -H "Content-Type: application/json" -d '{"member_id": "<any source ID>"}'
curl -s -G localhost:8000/v1/worklist -H "Authorization: Bearer local-read" \
  --data-urlencode "care_manager=<name>"
```

**Tests** need a Postgres server they can create a database on:

```bash
docker run -d --name takehome-pg -p 5433:5432 -e POSTGRES_PASSWORD=local -e POSTGRES_DB=takehome postgres:17
python -m pytest -q
```

## How it works

1. **Ingest** (`ingest.py`). Every distinct version of every source record is stored once, under a hash of its content. Each file is one transaction.
2. **Match** (`matching.py`). Records are one person only if last name, birth year, sex and a usable phone are equal, and the first name is equal or a known nickname.
3. **Merge** (`merge.py`). People are recalculated from all stored versions, so replays and arrival order cannot change the result.
4. **Serve** (`outreach.py`, `routes.py`). Outreach rules are applied in the service, so no agent can skip them.

**Which value wins:** the newest `last_contact_at`, then the newest export, then the lowest `member_id`. Each field takes its newest usable value, so a blank never erases a good phone number. Two rules beat "newest wins": any opt-out, and any `deceased` status.

**Tenants:** the API key decides the tenant. `tenant_id` leads every primary key except the audit log's, and every query filters on it.

| Endpoint | Purpose |
|---|---|
| `POST /v1/ingest/members`, `/v1/ingest/claims` | Send one export file (write key) |
| `POST /v1/members/lookup` | One person, by any of their source IDs |
| `GET /v1/members?care_manager=` | Everyone assigned, with reasons they cannot be called |
| `GET /v1/worklist?care_manager=` | Callable people, most urgent first |
| `GET /v1/today-20` | Up to 20 people to call today per care manager, with the deadline boost. Optional `care_manager` and `as_of` |
| `GET /v1/status`, `/v1/metrics`, `/v1/audit/merges`, `/v1/dead-letters` | Operations |
| `GET /`, `/health`, `/ready` | Status page and probes |

## Today's 20 and the deadline boost

`GET /v1/today-20` returns up to 20 callable people for each care manager, or for one with `care_manager`.

- **Score:** open gaps x 10 + risk score. This gives exactly the same order as the worklist.
- **Boost:** the score is multiplied by 1.5 when fewer than 30 days remain in the measure year. Exactly 30 days left is not boosted.
- **The boost does not change the order.** The year ends on the same day for everyone, so every score rises equally. Maya confirmed the flat boost and is asking the quality team about one that varies by gap.
- **Nothing needed recalculating.** Scores are worked out on each request and never stored, so people loaded earlier were right as soon as this was deployed.
- **`as_of`** ranks today's records as if it were another date. It does not bring back past records.
- **Spanish speakers** stay with their own care manager and are marked `needs_spanish_caller`, because the export does not say who is bilingual. Once the names are known, set `SPANISH_SPEAKERS` (for example `pinecrest:Name A.;Name B.`). These people then go to the shortest list of someone who speaks Spanish, for the day only.
- With the supplied export every list has fewer than 20 people (8 to 17), because no care manager has 20 who may be called.
- `/v1/worklist` and the lookups are unchanged.

## Assumptions

| Decision | Why | Confirm with |
|---|---|---|
| **Priority: most open gaps, then highest risk, then longest since contact** | My own rule. I did not ask for one at kickoff; Maya later said there is no formal formula and this is a reasonable start. It is one function: `outreach.priority` | Care managers |
| Ranking is in version one | I had deferred it at kickoff; the build brief requires it | Maya |
| Match on birth year, sex and phone | My kickoff plan used full birth date or address. The export has neither | Maya |
| Any opt-out wins, even over a newer opt-in | A wrong call is worse than a missed one | Rahul |
| Blank opt-out means contactable, but flagged | Counting only explicit values gives 12, the number Maya quoted | Rahul |
| `deceased` also beats newer data | A merge must never put someone who died back on a call list | Rahul |
| Pending members, unusable phones and a last outcome of `wrong_number` are not called | Not yet enrolled, or the number is known to be bad | Maya |
| The business date is 17 Dec 2026 (`AS_OF_DATE`) | Given in the brief and agreed at kickoff, although the files say 11 Dec | Maya |

## Data issues found

| Issue | Handling |
|---|---|
| 3 people appear twice under nicknames, one pair with two different care managers | Merged and audited |
| 78 records share a phone number with another record | Phone alone never matches |
| 5 unusable phones (`N/A`, zeros, too short, blank) | Treated as missing |
| 8 spellings of opt-out, 27 of them blank | Normalised; unknown wording counts as opted out |
| Mixed UTC, -05:00 and -06:00 times | Compared in UTC |
| One contact dated after the business date | Kept and flagged; never wins a merge |
| One contact dated after its own export (15 Dec) | Kept and flagged |
| Files say snapshot 11 Dec, the brief says 17 Dec | See *Assumptions* |
| Claims are described as received since the snapshot, but all were received before it | Loaded as they are |
| One A1C lab claim for a member with an open GSD gap | Shown in `gaps_to_verify`. The gap stays open, because GSD also depends on the result |
| 26 records marked male have an open breast screening gap | Reported here, not changed |

## Privacy

- Logs contain only an allow-list of fields. Requests are logged by route template, and errors by type, because database errors can quote values.
- Lookup is a POST, so member IDs stay out of URLs.
- Phone numbers are withheld for anyone who must not be called.
- The export files are not committed, even though they are synthetic. Tests use made-up records.

## Scaling to 5M records per tenant

**Today,** each file recalculates the whole tenant under a tenant lock. That is simple and correct for thousands of records, not millions.

**Queue.** The API would save each file to object storage, queue one message per page and return `202`. Workers store versions with `COPY`, then queue the affected match blocks (last name and birth year). Only those blocks are recalculated. Partitioning by tenant and block means one worker handles a block at a time, which replaces the tenant lock.

**Retries.** Ingest is idempotent, so at-least-once delivery is safe. Transient failures retry with exponential backoff and jitter; after five attempts the message goes to a dead-letter queue with an alert. Bad records are set aside individually, so one cannot block a page.

**Backpressure.** Worker concurrency is capped below the database's connection limit, and each tenant has a quota so a large one cannot starve the rest. When the queue is too deep, the API returns `429` with `Retry-After`. The source is the real bottleneck: at 100 records per page and 3 requests per second, 5M records take over four hours. I would ask for a bulk export for first loads and use the API for changes.

**What Postgres gives up.** Writes go through one primary, so I would partition tables by tenant and move a very large tenant to its own database. Replicas help reads but lag, so opt-out checks must read the primary. Fuzzy matching and heavy analytics belong elsewhere. Keeping every version also grows without limit, so old versions would move to object storage.

## Cut from version one

In the order I would add them:

1. Before real use: a business date that follows the clock. `AS_OF_DATE` is fixed to match the synthetic data, so the boost will not switch off by itself on 1 January.
2. A review queue for possible duplicates, and a way for compliance to reverse an opt-out.
3. Recording call outcomes. The source API lists `POST /v1/outcomes` but does not implement it.
4. Pulling pages from the source API directly. Files are sent to the service today.
5. Row-level security in Postgres, as a second barrier between tenants.
6. Key rotation, rate limiting and an access log of who looked up which member.
7. Kubernetes manifest. The container already has the health and readiness endpoints it would need.
