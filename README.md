# seerr-scout

[![CI](https://github.com/26zl/seerr-scout/actions/workflows/ci.yml/badge.svg)](https://github.com/26zl/seerr-scout/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An [MCP](https://modelcontextprotocol.io) server for [Seerr](https://github.com/seerr-team/seerr). Ask an AI model for
films and series in plain words, and it finds them and requests them.

```text
You:    Add the ten best Christmas films.
Model:  Requested nine of them. Klaus was already in the library.

You:    What's the film where a weatherman keeps living the same day?
Model:  Groundhog Day (1993). It's not in the library. Should I request it?
```

It can:

- list the best, newest or most popular titles for a theme, genre, decade, person, studio, network or language
- find a title from a description when you've forgotten the name
- show ratings from TMDB, IMDb and Rotten Tomatoes (for series, Seerr has none from IMDb)
- request films and seasons, and show what's been requested

It can't approve or delete requests, change settings in Seerr, or request 4K versions.

The server does the searching, so the model only has to say what to look for. That's enough for a small local model: it's
tested with Qwen3.5 9B in Ollama as well as with Claude.

## Install

You need Seerr (tested with 3.5.2) and [uv](https://docs.astral.sh/uv/getting-started/installation/). It also works with
the last versions of Jellyseerr (2.7.3) and Overseerr (1.35.0).

In Seerr, make a user for it under *Users → Create Local User*. Give it *Request*, plus *Auto-Approve* if downloads
should start without you. Set a quota too, because models get things wrong. The number at the end of the user's address
(`/users/5`) is `SEERR_USER_ID`, and the API key is under *Settings → General*.

Then add it to your client.

Claude Code:

```sh
claude mcp add seerr -s user -e SEERR_URL=http://localhost:5055 -e SEERR_API_KEY=your-key -e SEERR_USER_ID=5 -- uvx --from git+https://github.com/26zl/seerr-scout seerr-scout
```

Codex:

```sh
codex mcp add seerr --env SEERR_URL=http://localhost:5055 --env SEERR_API_KEY=your-key --env SEERR_USER_ID=5 -- uvx --from git+https://github.com/26zl/seerr-scout seerr-scout
```

Most other clients take JSON:

```json
{
  "mcpServers": {
    "seerr": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/26zl/seerr-scout", "seerr-scout"],
      "env": {
        "SEERR_URL": "http://localhost:5055",
        "SEERR_API_KEY": "your-key",
        "SEERR_USER_ID": "5"
      }
    }
  }
}
```

To check the settings without a client:

```sh
SEERR_URL=http://localhost:5055 SEERR_API_KEY=your-key SEERR_USER_ID=5 uvx --from git+https://github.com/26zl/seerr-scout seerr-scout --check
```

`uvx` looks for new code every time the client starts. If you'd rather decide when to update, run
`uv tool install git+https://github.com/26zl/seerr-scout`, use `seerr-scout` as the command, and update with
`uv tool upgrade seerr-scout`.

## Docker

For clients that want a URL, like Open WebUI:

```sh
git clone https://github.com/26zl/seerr-scout && cd seerr-scout && install -m 600 .env.example .env && ${EDITOR:-nano} .env && docker compose up -d
```

The server is then at `http://127.0.0.1:5056/mcp`, and clients send `SCOUT_TOKEN` as a bearer token. In Open WebUI, add
it under *Admin Panel → Settings → Integrations* with type *MCP* and *Bearer* authentication.

If Open WebUI runs in Docker on the same machine, put it on the same network with
`docker network connect seerr-scout_default open-webui`, and use `http://seerr-scout:5056/mcp`. Do it again whenever
Open WebUI's container has been recreated, for example after an update.

Update with `git pull && docker compose up -d --build`.

## Tools

| Tool | What it does |
| --- | --- |
| `search_titles` | Looks up titles by name |
| `top_titles` | Lists the best, newest or most popular titles for a theme, person, decade and so on |
| `identify_title` | Finds a title from a description |
| `similar_titles` | Lists what people who liked a title also liked |
| `title_details` | Shows plot, cast, length, seasons and ratings |
| `list_requests` | Shows the latest requests and their status |
| `request_titles` | Requests films and seasons |

Seerr only knows how far a download has come if *Enable Scan* is on for its Radarr and Sonarr servers.

## Settings

| Name | Default | Meaning |
| --- | --- | --- |
| `SEERR_URL` | | Seerr's own address, not one behind Authelia, Authentik or similar |
| `SEERR_API_KEY` | | Seerr's API key |
| `SEERR_USER_ID` | | The Seerr user that requests are made as |
| `SCOUT_REQUESTS` | `ask` | When it may request something, see below |
| `SCOUT_MAX_PER_CALL` | `10` | Most films and seasons in one go |
| `SCOUT_MAX_PER_DAY` | `30` | Most films and seasons in 24 hours |
| `SCOUT_TOKEN` | | Bearer token for HTTP clients, at least 32 characters |
| `SCOUT_HOST` | `127.0.0.1` | Address to listen on (`0.0.0.0` in the container) |
| `SCOUT_PORT` | `5056` | Port to listen on |
| `SCOUT_ALLOWED_HOSTS` | | Host names clients may use, separated by commas. Empty allows any |
| `SCOUT_ALLOWED_ORIGINS` | | `Origin` headers to accept, separated by commas |
| `SCOUT_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |

The API key gives full access to Seerr. To keep it out of the client's settings, put it in a file and set
`SEERR_API_KEY_FILE` instead. `SCOUT_TOKEN_FILE` works the same way.

`SCOUT_REQUESTS` can be:

- `ask`: requests a title when you ask for it. Lists are only shown.
- `auto`: asking for a list also requests it, five titles if you don't say how many, and only the first season of a
  series. If your message has a question mark, or it doesn't recognise the theme, the list is only shown.
- `dry-run`: says what it would have requested.
- `off`: never requests anything.

To undo a request, delete it in Seerr.

## Small local models

- The model has to support tools. `ollama show MODEL` tells you if it does.
- Give it a context of at least 8,000 tokens. If it answers without using a tool, turn thinking on or try another model.
- In Open WebUI, set *Function Calling* to *Native* and turn off *Builtin Tools* for the model. Those tools take about
  7,000 tokens of every message.
- Start with `SCOUT_REQUESTS=dry-run`.

Descriptions work best with concrete things, like a job, a place or an animal. In a test with 48 descriptions in
Norwegian, Qwen3.5 9B had the right title among its suggestions 38 times. Bigger models often know the title already.

## Good to know

- Codex asks before it requests something, even with `auto`. Start Codex first and then ask: a question on its command
  line can be sent before the server is ready.
- Everyone who has the token is the same Seerr user.
- Lists follow that user's *Discover Language* in Seerr, or else the server's. To get another language, ask for it.
  Titles you name or describe are found in any language. So are themes that mostly belong to other languages, like
  anime when only English is chosen.
- The limit per day is counted in Seerr's list of that user's requests, so every copy of the server that runs as the
  same user shares it. Copies that request at the very same moment can each get one title past it; Seerr's own
  quota is the firm limit.
- HTTP isn't encrypted, so put a reverse proxy with TLS in front if it leaves your own network.
- It only talks to your Seerr.

If you want all of Seerr's API instead, there's [rollecode/seerr-mcp](https://github.com/rollecode/seerr-mcp).

## Development

`make setup && make check` runs the same checks as CI. See [CONTRIBUTING.md](CONTRIBUTING.md), and
[SECURITY.md](SECURITY.md) for security problems.

## License

[MIT](LICENSE). Not affiliated with Seerr, IMDb or Rotten Tomatoes. This product uses the TMDB API but is not endorsed
or certified by [TMDB](https://www.themoviedb.org).
