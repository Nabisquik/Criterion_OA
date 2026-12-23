# Setup

How to run this project from a fresh clone. Do the steps in order. Parts 1, 2 and 4 run
entirely on your machine; only Part 3 needs a Snowflake account.

- [What you need](#what-you-need)
- [1. Install](#1-install)
- [2. Configure `.env`](#2-configure-env)
- [3. Start the database and run the tests](#3-start-the-database-and-run-the-tests)
- [4. Part 1: scrape the pipelines](#4-part-1-scrape-the-pipelines)
- [5. Part 2: data-quality SQL](#5-part-2-data-quality-sql)
- [6. Part 3: sync to Snowflake](#6-part-3-sync-to-snowflake)
- [7. Part 4: MCP server](#7-part-4-mcp-server)
- [Stop or start over](#stop-or-start-over)
- [Troubleshooting](#troubleshooting)

How each part works, and why, is in the [README](README.md).

## What you need

| Tool | Used for | Notes |
|---|---|---|
| Git | Cloning | On Windows, [Git for Windows](https://git-scm.com/download/win) also gives you Git Bash |
| [Docker](https://docs.docker.com/get-docker/) | Postgres 16 | Must be running before `make up` |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Python 3.12 and the packages | Downloads Python itself if you don't have it |
| `make` | All commands below | Windows: `winget install ezwinports.make` |
| Snowflake account | Part 3 only | You need the `ACCOUNTADMIN` role once. A trial account is enough |
| Claude Desktop or Claude Code | Part 4 only | Any other MCP client also works |

**Windows:** run every command in **Git Bash**, not PowerShell or cmd.

## 1. Install

```sh
git clone https://github.com/Nabisquik/Criterion_OA.git
cd Criterion_OA
make setup        # Python packages, and Chromium for the Tallgrass scraper
```

On Linux, Chromium may also need system libraries:
`uv run playwright install --with-deps chromium`.

## 2. Configure `.env`

```sh
cp .env.example .env
```

Open `.env` and set a password. Use only letters and digits, because the file is also read
by the shell.


## 3. Start the database and run the tests

```sh
make up           # starts Postgres and creates the pipeline.flow_raw table
make test         # all tests; no network or Snowflake needed
make lint
```

`make migrate` is not needed on a fresh clone. It is only for a database that was created
before the later scripts in `db/init/` existed.

## 4. Part 1: scrape the pipelines

```sh
make run          # AlaTenn and Tallgrass, last 3 gas days, about two minutes
```

The last line should say `run finished exit_code=0`. A cycle the site has not posted yet
is counted as `not_available`, which is normal. Raw files, rejects and logs are saved in
`data/runs/<run_id>/`.

Look at the data:

```sh
make psql
```

**If a site is down,** load a run saved in this repository instead. It needs no network:

```sh
make replay RUN=20261223T043222Z-6a53
```

## 5. Part 2: data-quality SQL

```sh
make part2        # loads the Blue Lake sample and runs the queries in sql/part2/
```

It uses its own database, `criterion_sample`, so it does not touch the Part 1 data.

## 6. Part 3: sync to Snowflake

Skip this step if you have no Snowflake account. `make test` covers the Python side, and the
results of a real run are in the
[README](README.md#verification-on-a-real-snowflake-account-2026-12-22).

**a. Create a key pair.** This saves the private key outside the repository and adds it to
`.env`:

```sh
mkdir -p ~/.snowflake
openssl genrsa 2048 | openssl pkcs8 -topk8 -nocrypt -out ~/.snowflake/criterion_key.pem
printf '\nSNOWFLAKE_PRIVATE_KEY=%s\n' "$(openssl pkcs8 -topk8 -nocrypt -in ~/.snowflake/criterion_key.pem -outform DER | base64 | tr -d '\n')" >> .env
```

The empty `SNOWFLAKE_PRIVATE_KEY=` line already in `.env` can stay: the last one counts.

**b. Set your account.** In `.env`, set `SNOWFLAKE_ACCOUNT` to your account identifier, in the
form `<orgname>-<accountname>`. You do not need to set a user or role: the project uses
its own service user, `CRITERION_SYNC_SVC`, which the next step creates.

**c. Run the one-time Snowflake script.** Print the public key:

```sh
openssl rsa -in ~/.snowflake/criterion_key.pem -pubout -outform DER | base64 | tr -d '\n'
```

1. In Snowflake, open a new SQL worksheet and paste in the contents of
   [`sql/part3/00_setup.sql`](sql/part3/00_setup.sql).
2. Replace `<PASTE_PUBLIC_KEY>` with the key you just printed. Do this in the worksheet
   only, not in the file.
3. Select everything and run it as `ACCOUNTADMIN`. The result should show a value for
   `RSA_PUBLIC_KEY_FP`.

**d. Create the tables and sync:**

```sh
make snowflake-setup    # tables, customer view and merge procedure
make sync               # sends new and changed rows, then compares both sides
```

The last line should say `reconcile finished result=match`. Run `make sync` again and it
sends 0 rows, unless the data changed in between.

Optional: `make verify-sync` tests updates, deletes and crashes on your account, in
throwaway databases and schemas.

To see the data, run this in a Snowflake worksheet:

```sql
USE ROLE CRITERION_SYNC;
USE WAREHOUSE CRITERION_WH;
SELECT * FROM CRITERION.PIPELINE.FLOW_RAW_CURRENT LIMIT 100;
```

## 7. Part 4: MCP server

Needs Postgres running with the Part 1 data.

```sh
make mcp-setup    # creates a read-only login and saves it in .env.mcp
```

There is nothing to fill in: the password is generated. `.env.mcp` is git-ignored. Running
the command again changes the password, so restart your MCP client afterwards.

**Claude Code:** open this folder in Claude Code and approve the `criterion-flow` server.

**Claude Desktop:** go to Settings, Developer, Edit Config, and add this with the path to
your clone. On Windows, write each `\` as `\\`. Then quit the app completely and reopen it.

```json
{
  "mcpServers": {
    "criterion-flow": {
      "command": "uv",
      "args": ["--directory", "C:\\path\\to\\Criterion_OA", "run", "--no-sync",
               "--env-file", ".env.mcp", "python", "-m", "mcp_server"]
    }
  }
}
```

Then ask, for example: *Which Tallgrass delivery points were most constrained yesterday?*

**From the terminal** (needs the `claude` command, signed in). The transcript is saved in
`docs/part4/`:

```sh
make ask Q="Which Tallgrass delivery points were most constrained yesterday?"
```

## Stop or start over

```sh
make down         # stops Postgres and keeps the data
make reset        # DELETES all local data and starts with an empty database (asks first)
```

After `make reset`, run `make run` and `make mcp-setup` again. If you use Snowflake, also
run `make sync ARGS=--full` once, so it matches the new database.

`make help` lists every command.

## Troubleshooting

| Problem | Fix |
|---|---|
| `.env not found` | `cp .env.example .env`, then set a password |
| `make up` cannot connect to Docker | Start Docker Desktop and wait until it is running |
| Port 5432 is already in use | Set another `POSTGRES_PORT` in `.env`, then run `make up`, and `make mcp-setup` again if you use Part 4 |
| `password authentication failed` after editing `.env` | The password is set when the database is first created. Put the old one back, or run `make reset` (deletes local data) |
| Strange syntax errors from `make` on Windows | Use Git Bash |
| Tallgrass fails but AlaTenn works | Run `make setup` again to install Chromium. On Linux, see [step 1](#1-install) |
| `SNOWFLAKE_PRIVATE_KEY is not a base64 DER private key` | Run the last command of step 6a again, and check that the key is on one line |
| Snowflake login fails or the user does not exist | Run all of `00_setup.sql` as `ACCOUNTADMIN` with your public key pasted in, and check `SNOWFLAKE_ACCOUNT` |
| Claude Desktop does not show the server | Check the path, use the full path to `uv`, and quit and reopen the app |
