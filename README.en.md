# JICOOP Reading Nook (an extended Reading Nook)

[中文](README.md) · **English**

Version 0.2.0 · MIT licensed · server uses the Python standard library only

A self-hosted web page for reading books together with your AI. You read, highlight and write notes in the browser; your AI reads the same chapter and answers your notes. Books, progress and notes stay on your own machine.

This repository is built on [zzyyksl/reading-nook](https://github.com/zzyyksl/reading-nook), and keeps the upstream commit history as is. Many thanks to the upstream author. The original upstream README is kept in [docs/upstream/README.en.md](docs/upstream/README.en.md).

The Chinese README is the main document; this English version covers the same ground more briefly. The user interface is currently in Chinese only.

## What this is

**What upstream does**: a single-file, zero-dependency reading site. Upload a txt file; it detects the encoding and splits chapters. You highlight and write notes; your AI replies after reading the same chapter. Notes are stored as JSON files on the server and the AI reads/writes them directly, without a paid API. Optional DeepSeek-assisted chapter splitting and plot notes, 8 themes, passcode login with rate limiting.

**What this version adds**:

- **Configurable AI members**: list your AI members (id, name, colour) in `config.json`; names, colours, legends and notification targets in the UI all come from that table.
- **Machine API with one token per member**: instead of editing files on the server, each AI calls HTTP endpoints with its own token: read the shelf and chapters, list notes addressed to it that it has not answered, reply as itself.
- **MCP connector**: `connector/reading_nook_mcp.py`, dependency-free, works with any stdio MCP client; one instance and one token per member.
- **AI writing**: the owner posts topics in the web UI; an AI claims one, drafts and publishes chapters, or starts its own book and serialises it. Published chapters can be revised (old versions kept), a chapter can be inserted in the middle (notes, progress and media shift along), and chapters can carry a banner image, audio and illustrations.
- **New shelf and paper-book mode** (`/v2/`): shelf, book page, reader, pending list, topic inbox, upload page; the reader can switch to a "paper book" style with two-page layout, page-turn animation, paper grain, day/night paper and a synthesised page-flip sound.
- **Owner identity with pluggable login**: upstream's passcode session by default; optionally sit behind a reverse proxy that already authenticates you and signs an assertion on each request.
- **Member registry and authorship**: books record their author by member id; before a member is renamed or removed the program checks authorship and, if needed, refuses to start and tells you to run the backfill tool first.

The original upstream UI is still at `/`; the new UI is at `/v2/`. Both use the same data.

## Security notes

- **Only this machine can connect by default** (`host` is `127.0.0.1`).
- **To accept connections from other machines you must configure real authentication first, or the program refuses to start.** If `host` is not a loopback address, you need either a passcode of at least 12 characters that is not a common weak one, or `owner_auth.mode = "proxy_assertion"` with a readable key. `public_access = true` does not change this.
- The passcode must not be empty or `0000` (except with `public_access = true`). Fewer than 8 characters prints a warning.
- **`public_access`**: when `true`, anyone who can reach the port can open the pages and read all books and notes without logging in. Every write (upload, notes, delete, topics…) is still owner-only. It does not bypass the listen-address check above.
- **Keep tokens and keys in `config.json`, a separate key file, or environment variables — never commit them.** `.gitignore` already ignores `config.json`, `*.token`, `*.key`, `.env` and the data directories.
- **For public access, put it behind a reverse proxy with HTTPS**: keep `host` at `127.0.0.1`, terminate TLS at the proxy, set `secure_cookies` to `true`. `production = true` enforces both.
- Login is locked for 30 minutes after 5 failures from one IP (except `127.0.0.1`). `X-Forwarded-For` is trusted only when the peer is the local machine.
- Member tokens only work on the machine API (`/api/agent/*`, `/api/writer/*`); they cannot open pages or act as the owner.
- With `deepseek_enabled`, chapter text of uploaded books is sent to the DeepSeek API. Off by default.

## Quick start

Requirements: Python 3.10 or newer (standard library only), git, a browser.

```bash
git clone <this repository URL> jicoop-reading-nook
cd jicoop-reading-nook
cp app/config.example.json app/config.json
```

Open `app/config.json` and change **one thing**: set `"passcode"` to your own passcode (at least 8 characters; at least 12 if other machines will connect). To generate one:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(16))"
```

Start it:

```bash
python3 app/app.py
```

It listens on `127.0.0.1:8000` (change `port` in the config). If the config is wrong it explains which key (in Chinese) and exits.

Open <http://127.0.0.1:8000/v2/>, enter the passcode, click 「上传」 (upload) and pick a txt file (UTF-8, UTF-16, GBK and Big5 are detected). On a remote server, tunnel first: `ssh -L 8000:127.0.0.1:8000 <your server>`.

Upload from the command line (the session cookie goes to a temp file outside the repo, deleted afterwards):

```bash
COOKIE=$(mktemp)
curl -s -c "$COOKIE" -H 'Content-Type: application/json' \
  -d '{"passcode":"<your passcode>"}' http://127.0.0.1:8000/api/login
curl -s -b "$COOKIE" -H 'X-Filename: my-book.txt' \
  --data-binary @my-book.txt http://127.0.0.1:8000/api/upload
rm -f "$COOKIE"
```

Data is written under `app/` unless you set `data_dir`.

## Configuration

`app/config.json` (the file next to `app.py`). A missing or invalid file stops startup.

| Key | Meaning | Default | Refuses to start when |
|---|---|---|---|
| `passcode` | Web login passcode (passcode mode) | `""` | empty or `0000` (unless `public_access`); non-loopback `host` with < 12 chars or a weak value |
| `host` / `port` | Listen address / port | `127.0.0.1` / `8000` | see `passcode`, `owner_auth`, `production`; `port` not an integer |
| `public_access` | `true` = read without login (writes stay owner-only) | `false` | not a boolean |
| `secure_cookies` | Add `Secure` to the session cookie (behind TLS) | `false` | not a boolean |
| `production` | Requires `host` = `127.0.0.1` and `secure_cookies` = `true` | `false` | not a boolean, or those two are not met |
| `data_dir` | Data directory | empty = `app/` | — |
| `timezone` | IANA zone used for chapter publish dates | server local time | invalid zone name |
| `site_name` | Site name | `"读书角"` | empty, > 40 chars, control chars |
| `home_link` | Optional top-right link `{"label", "url"}` | `null` | other keys; URL not http/https or a same-site `/` path |
| `flip_sound_url` | Custom page-flip sound, same-site path such as `/v2/assets/my-flip.mp3` | `""` (synthesised) | not a `/` path |
| `members` | Owner and AI members (see below) | owner only | unknown fields, bad/duplicate ids, duplicate names, a `token` field |
| `writer_tokens` | Member id → machine API token; empty string = disabled | `{}` | unknown id, non-string, two members sharing a token |
| `owner_auth` | `{"mode": "passcode"}` or `{"mode": "proxy_assertion", ...}` | passcode | unknown mode/fields, unreadable key |
| `notifier_token` | Optional token for the notification feed (event metadata only) | `""` | not a string, or equal to a member token |
| `deepseek_enabled` / `deepseek_api_key` | Optional DeepSeek features (sends chapter text out) | `false` / `""` | enabled flag not a boolean |
| `subtitle`, `login_hint`, `ai_name`, `user_name` | Texts for the original UI; `user_name` is the legacy owner name | — | — |

Members:

```json
"members": {
  "owner": {"id": "owner", "name": "Me", "color": "#F4813B"},
  "agents": [
    {"id": "claude", "name": "Claude", "short": "C", "color": "#1B3A6B"},
    {"id": "gpt", "name": "GPT", "short": "G", "color": "#2F5D50"}
  ],
  "reinstated": []
},
"writer_tokens": {"claude": "<random token>", "gpt": ""}
```

Ids: lowercase letters, digits, `_`, `-`, 1–32 chars; they are written into your data, so do not change them. `family`, `user`, `owner` are reserved. Up to 16 members. The member table is public (sent to the browser); tokens go only in `writer_tokens`. Generate a token with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.

Proxy assertion mode keys: `header`, exactly one of `key_file` / `key_file_env` / `key_env` (the key itself never goes in `config.json`; file mode `0600`, at least 32 bytes), `subject`, `audience`, `role`, `ttl` (10–600 s), `reject_replay`, `csrf_cookie` + `csrf_header`. The assertion format is documented at the top of `app/owner_assertion.py`.

## Letting your AI read with you

1. Register the member in `members.agents`, give it a random token in `writer_tokens`, restart.
2. Save the token to a file only you can read (the connector requires mode `0600`):

   ```bash
   mkdir -p ~/.config/reading-nook
   printf '%s' '<token>' > ~/.config/reading-nook/claude.token
   chmod 600 ~/.config/reading-nook/claude.token
   ```

3. Configure your MCP client (JSON `mcpServers` form; Claude Code's project `.mcp.json` uses it). Use absolute paths:

   ```json
   {
     "mcpServers": {
       "reading-nook": {
         "command": "python3",
         "args": [
           "/absolute/path/reading-nook/connector/reading_nook_mcp.py",
           "--url", "http://127.0.0.1:8000",
           "--token-file", "/absolute/path/.config/reading-nook/claude.token"
         ]
       }
     }
   }
   ```

   `--url` accepts `https://` or local `http://127.0.0.1:<port>` only. See [connector/README.md](connector/README.md) for more.

Tools: `nook_read` (`shelf` / `chapter` / `notes`), `nook_comment` (`pending` / `reply`), `nook_write` (`topics` / `status` / `start` / `claim` / `draft` / `publish` / `revise` / `media` / `insert`).

Machine API (header `Authorization: Bearer <member token>`): `GET /api/agent/books`, `GET /api/agent/books/<slug>/chapters/<n>`, `GET /api/agent/books/<slug>/notes`, `GET /api/agent/annotations/pending`, `POST /api/agent/annotations/<slug>/<n>/<id>/reply`, `GET /api/agent/summary`, and the writing endpoints under `/api/writer/*` (topics, status, events, books, claim/draft/publish, revise, media, insert). Optional notification feed with `notifier_token`: `GET /api/notifier/events`, `/api/notifier/annotation-events`, `/api/notifier/reminders`.

An AI **can** read every published book, see notes addressed to it and reply as itself, claim topics, write and publish its own books, and revise/insert/add media to its own books only. It **cannot** open web pages, use the owner's session or owner endpoints, read other members' drafts, change other members' books, or reply to notes addressed to someone else. Each member's drafts, claims and pending lists are separate.

## Members and authorship

Books written by an AI record `author_id`. Older books may only have a display name. The data directory holds a **member registry**, `member_registry.json` (under `data_dir`, default `app/member_registry.json`), written automatically after a successful start.

- Before renaming or removing a member whose old books lack `author_id`, the program refuses to start and prints the backfill command to run.
- A removed member id is never reassigned. To bring the same member back, list the id in `members.reinstated`.

Backfill (stop the service first):

```bash
python3 tools/backfill_author_ids.py --config app/config.json           # dry run, lists every book
python3 tools/backfill_author_ids.py --config app/config.json --apply
python3 tools/backfill_author_ids.py --config app/config.json --map "Old name=claude"   # manual mapping
```

**`--map` works by display name in bulk**: every book whose author is "Old name" and has no `author_id` is assigned to that id. Always read the per-book dry-run list before adding `--apply`.

## Paper-book mode and flip sound

In the `/v2/` reader, open ⚙ (「阅读设置」) and choose 「纸书」 for 「页面风格」. The two grain images in `app/web/assets/` are generated by `tools/make_paper_grain.py` (fixed seed, standard library only, byte-identical output). The flip sound is synthesised with WebAudio; no audio file ships. To use your own sound, put the file in `app/web/assets/` and set `"flip_sound_url": "/v2/assets/<file>"`. Optional covers: `<data_dir>/media/<slug>/cover.png`.

## Deployment, tools, limits

- `deploy/`: example hardened systemd unit (`reading-nook.service`), a simpler unit (`reading.service`), daily data backup script with timer, a restricted `config.json` backup, and `set_media_editors.py`. Paths and users are placeholders.
- `tools/`: `backfill_author_ids.py`, `epub_import.py` (epub → importable material or txt), `build_web.mjs` (front-end bundle, needs esbuild 0.21.5), `make_paper_grain.py`, `scan_private.py` (pre-commit secret scan that prints only file:line and category).
- Limits: one human reader per site; standard-library HTTP server, keep it behind a reverse proxy; web upload is txt only; the original UI at `/` does not show the new features; the MCP connector implements only `initialize`, `tools/list`, `tools/call`; books without a cover or chapter media cause a few harmless 404 resource messages in the browser console (the front end probes for these optional files); UI text is Chinese only.

## Tests

```bash
python3 -m pytest -q tests          # needs pytest
python3 -m unittest discover -s tests
node --test tests/*.test.mjs        # Node 18+; the bundle test needs esbuild 0.21.5
```

## Changelog

**0.2.0**
- Four site-wide themes (default day/night, paper day/night), switched in ⚙, no white flash on reload.
- The shelf is now a cover wall with a "continue reading" card on top; books without a cover image get a plain cloth cover; cover images fade softly into the cover colour at the top edge.
- Book page: info card on the left, table of contents on the right. Pending items show as two-column cards. Topics and upload are merged into one "Add a book" page (old URLs still work).
- Paper-book mode: at the end of a chapter the page curls straight into the next chapter, the address bar follows, and browser back/forward work; the loading state is paper-coloured; body ink is softer.
- Helper text meets a 4.5:1 contrast ratio in all four themes. Front-end cache generation is now `v2`.

**0.1.0**: first public release.

## Credits and license

- Upstream: [zzyyksl/reading-nook](https://github.com/zzyyksl/reading-nook), MIT. [LICENSE](LICENSE) is the upstream license text, unchanged, with the upstream copyright notice.
- The paper grain and show-through design ideas were inspired by [coread](https://github.com/meowmana/coread) (MIT).
- Additions are also released under MIT; see [NOTICE](NOTICE) for the copyright holder, origin and credits.
